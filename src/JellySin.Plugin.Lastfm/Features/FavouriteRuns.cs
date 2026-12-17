using System.Runtime.ExceptionServices;
using JellySin.Plugin.Lastfm.Api;
using JellySin.Plugin.Lastfm.Configuration;
using Microsoft.Extensions.Logging;

namespace JellySin.Plugin.Lastfm.Features;

/// <summary>
/// Runs favourite reconciliation outside the web request: two active runs overall, one active and one waiting per user.
/// A request waits a short time for the result and leaves the run alone when it gives up.
/// </summary>
public sealed class FavouriteRuns(FavouritesService favourites, TimeProvider clock, ILogger<FavouriteRuns> logger) : IDisposable
{
    private const int MaximumRuns = 256;
    private readonly object gate = new();
    private readonly Dictionary<Guid, Run> runs = [];
    private readonly SemaphoreSlim slots = new(2, 2);
    private bool disposed;

    public TimeSpan RequestWait { get; init; } = TimeSpan.FromSeconds(10);

    public bool IsRunning(Guid userId)
    {
        lock (gate) return runs.ContainsKey(userId);
    }

    /// <summary>Waits for the selected run within the request budget and falls back to the stored state on timeout.</summary>
    public async Task<FavouriteReview> SyncAsync(Guid userId, CancellationToken request)
    {
        var run = StartOrJoin(userId);
        RunResult result = default;
        try { result = await run.Completion.WaitAsync(RequestWait, clock, request).ConfigureAwait(false); }
        catch (TimeoutException) { }
        if (result.Failure is { } failure) ExceptionDispatchInfo.Capture(failure).Throw();
        if (result.Review is { } review) return review;
        return await favourites.GetReviewAsync(userId, request).ConfigureAwait(false);
    }

    public async Task<FavouriteReview> SetEnabledAsync(Guid userId, bool enabled, CancellationToken request)
    {
        var review = await favourites.GetReviewAsync(userId, request).ConfigureAwait(false);
        if (review.Enabled != enabled)
        {
            await StopAsync(userId, request).ConfigureAwait(false);
            review = await favourites.SetEnabledAsync(userId, enabled, request).ConfigureAwait(false);
        }
        return enabled ? await SyncAsync(userId, request).ConfigureAwait(false) : review;
    }

    /// <summary>Waits for the selected run; the token ends the waiting, not the run.</summary>
    public async Task RunToEndAsync(Guid userId, CancellationToken ct) =>
        await StartOrJoin(userId).Completion.WaitAsync(ct).ConfigureAwait(false);

    /// <summary>Selects a run without waiting; false when the user limit is reached or the server stops.</summary>
    public bool TryStart(Guid userId)
    {
        lock (gate) return !disposed && TryStartOrJoin(userId) is not null;
    }

    public void Dispose()
    {
        Run[] active;
        lock (gate)
        {
            if (disposed) return;
            disposed = true;
            active = runs.Values.ToArray();
            if (active.Length == 0) slots.Dispose();
        }
        foreach (var run in active) run.Cancel();
    }

    private async Task StopAsync(Guid userId, CancellationToken request)
    {
        Run run;
        Task completion;
        lock (gate)
        {
            if (!runs.TryGetValue(userId, out var current)) return;
            run = current;
            run.StopRequested = true;
            completion = (run.FollowUp ?? run).Completion;
        }
        run.Cancel();
        await completion.WaitAsync(request).ConfigureAwait(false);
    }

    private Run StartOrJoin(Guid userId)
    {
        lock (gate)
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            return TryStartOrJoin(userId) ?? throw new InvalidOperationException("Too many favourite synchronizations are waiting.");
        }
    }

    // Called under the gate.
    private Run? TryStartOrJoin(Guid userId)
    {
        if (runs.TryGetValue(userId, out var existing))
        {
            if (!existing.LocalReadStarted || existing.StopRequested) return existing;
            return existing.FollowUp ??= Schedule(userId, existing.Completion);
        }
        if (runs.Count >= MaximumRuns) return null;
        var run = Schedule(userId, previous: null);
        runs.Add(userId, run);
        return run;
    }

    private Run Schedule(Guid userId, Task? previous)
    {
        var run = new Run();
        // The reconciliation matches the library synchronously; it must not run on the caller's thread.
        _ = Task.Run(() => ExecuteAsync(userId, run, previous), CancellationToken.None);
        return run;
    }

    private async Task ExecuteAsync(Guid userId, Run run, Task? previous)
    {
        RunResult result = default;
        try
        {
            if (previous is not null) await previous.ConfigureAwait(false);
            lock (gate)
                if (disposed || run.StopRequested) return;

            result = await ReconcileAsync(userId, run).ConfigureAwait(false);
            if (result.Failure is { } failure and not NotConnectedException)
                await NoteFailureAsync(userId, failure, run.Token).ConfigureAwait(false);
        }
        catch (Exception exception)
        {
            // A reporting failure must not replace the error from reconciliation or strand the next run.
            if (result.Failure is null) result = new(null, exception);
        }
        finally { Finish(userId, run, result); }
    }

    private async Task<RunResult> ReconcileAsync(Guid userId, Run run)
    {
        try
        {
            await slots.WaitAsync(run.Token).ConfigureAwait(false);
            try
            {
                var review = await favourites.SyncWithLocalReadAsync(userId, run.Token, () => BeginLocalRead(run)).ConfigureAwait(false);
                return new(review, null);
            }
            finally { slots.Release(); }
        }
        catch (Exception failure)
        {
            return failure is OperationCanceledException || run.Token.IsCancellationRequested ? default : new(null, failure);
        }
    }

    private void BeginLocalRead(Run run)
    {
        lock (gate) run.LocalReadStarted = true;
    }

    private void Finish(Guid userId, Run run, RunResult result)
    {
        run.CloseCancellation();
        lock (gate)
        {
            if (run.FollowUp is { } next)
            {
                next.StopRequested = run.StopRequested;
                runs[userId] = next;
            }
            else
            {
                runs.Remove(userId);
                if (disposed && runs.Count == 0) slots.Dispose();
            }
            run.End(result);
        }
    }

    private async Task NoteFailureAsync(Guid userId, Exception failure, CancellationToken ct)
    {
        logger.LogWarning("Favourite synchronization for user {User} failed with {ErrorType}.", LogName.Of(userId), failure.GetType().Name);
        try { await favourites.NoteUnfinishedAsync(userId, ct).ConfigureAwait(false); }
        catch (Exception exception)
        {
            logger.LogWarning("Storing the state of the favourite synchronization for user {User} failed with {ErrorType}.",
                LogName.Of(userId), exception.GetType().Name);
        }
    }

    private readonly record struct RunResult(FavouriteReview? Review, Exception? Failure);

    private sealed class Run
    {
        private readonly object sync = new();
        private readonly CancellationTokenSource source = new();
        private readonly TaskCompletionSource<RunResult> completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private bool ended;

        public Run() => Token = source.Token;

        public CancellationToken Token { get; }

        // These three members are accessed only under the coordinator's gate.
        public bool LocalReadStarted { get; set; }
        public bool StopRequested { get; set; }
        public Run? FollowUp { get; set; }

        /// <summary>Always completes successfully with the outcome, including any reconciliation error.</summary>
        public Task<RunResult> Completion => completion.Task;

        public void Cancel()
        {
            lock (sync)
            {
                if (!ended) source.Cancel();
            }
        }

        public void CloseCancellation()
        {
            lock (sync) ended = true;
            source.Dispose();
        }

        public void End(RunResult result) => completion.SetResult(result);
    }
}
