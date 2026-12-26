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
    private const int AccountRereads = 3;
    private readonly object gate = new();
    private readonly Dictionary<Guid, Run> runs = [];
    private readonly SemaphoreSlim slots = new(2, 2);
    private bool disposed;

    public TimeSpan RequestWait { get; init; } = TimeSpan.FromSeconds(10);

    public bool IsRunning(Guid userId)
    {
        lock (gate) return runs.ContainsKey(userId);
    }

    /// <summary>
    /// Reads the stored review and whether a run was seen active before or after the read.
    /// A run that starts and ends inside one read is not seen.
    /// </summary>
    public async Task<FavouriteReview> GetReviewAsync(Guid userId, CancellationToken request)
    {
        // Both sides of the read: a run that ends during it may have written after it, a run that starts during it is about to write.
        var running = IsRunning(userId);
        var review = await favourites.GetReviewAsync(userId, request).ConfigureAwait(false);
        return review with { Running = running || IsRunning(userId) };
    }

    /// <summary>Handles one removal. The answer is the stored decision itself: no later read can fail after it.</summary>
    public async Task<FavouriteReview> ReviewRemovalAsync(Guid userId, Guid reviewId, bool apply, CancellationToken request)
    {
        // Sampled while the user's lock is held: a run seen here may still change the review or may just be finishing;
        // one no longer listed is part of the review.
        var running = false;
        var review = await favourites.ReviewRemovalWithStoredAsync(userId, reviewId, apply, () => running = IsRunning(userId), request).ConfigureAwait(false);
        return review with { Running = running || IsRunning(userId) };
    }

    /// <summary>Waits for the selected run within the request budget and falls back to the stored state on timeout.</summary>
    public async Task<FavouriteReview> SyncAsync(Guid userId, CancellationToken request) =>
        await SyncForAccountAsync(userId, favourites.GetAccountOperationToken(userId), request).ConfigureAwait(false);

    internal async Task<FavouriteReview> SyncForAccountAsync(Guid userId, CancellationToken account, CancellationToken request)
    {
        // A disconnected account has no run to wait for; the stored review is the answer.
        if (Select(userId, account) is not { } run) return await GetReviewAsync(userId, request).ConfigureAwait(false);
        RunResult result = default;
        try { result = await run.Completion.WaitAsync(RequestWait, clock, request).ConfigureAwait(false); }
        catch (TimeoutException) { }
        if (!run.AccountToken.IsCancellationRequested && result.Failure is { } failure) ExceptionDispatchInfo.Capture(failure).Throw();
        // Storage, not the run's snapshot: a review handled after the run wrote it must not come back.
        return await GetReviewAsync(userId, request).ConfigureAwait(false);
    }

    public async Task<FavouriteReview> SetEnabledAsync(Guid userId, bool enabled, CancellationToken request)
    {
        var review = await GetReviewAsync(userId, request).ConfigureAwait(false);
        if (review.Enabled != enabled)
        {
            await StopAsync(userId, request).ConfigureAwait(false);
            review = await favourites.SetEnabledAsync(userId, enabled, request).ConfigureAwait(false);
        }
        return enabled ? await SyncAsync(userId, request).ConfigureAwait(false) : review with { Running = review.Running || IsRunning(userId) };
    }

    /// <summary>Waits for the selected run; the token ends the waiting, not the run.</summary>
    public async Task RunToEndAsync(Guid userId, CancellationToken ct)
    {
        if (Select(userId, favourites.GetAccountOperationToken(userId)) is { } run)
            await run.Completion.WaitAsync(ct).ConfigureAwait(false);
    }

    /// <summary>Selects a run without waiting. Refused when the user limit is reached or the server stops.</summary>
    public FavouriteStart TryStart(Guid userId)
    {
        TrySelect(userId, favourites.GetAccountOperationToken(userId), out var start);
        return start;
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
        lock (gate)
        {
            if (!runs.TryGetValue(userId, out var current)) return;
            run = current;
            run.StopRequested = true;
        }
        run.Cancel();
        await run.Completion.WaitAsync(request).ConfigureAwait(false);
    }

    // Called outside the gate: account cancellation can call Finish inline, so tokens are read here.
    // A reconnect after a read renews the account; read again and use the renewed token.
    // Disconnected when the account stays cancelled: no work is accepted for it.
    private Run? TrySelect(Guid userId, CancellationToken read, out FavouriteStart start)
    {
        start = FavouriteStart.Disconnected;
        for (var attempt = 0; attempt <= AccountRereads; attempt++)
        {
            var account = attempt == 0 ? read : favourites.GetAccountOperationToken(userId);
            if (account.IsCancellationRequested) continue;
            lock (gate)
            {
                // Cancelled after the read: leave the gate and read the renewed token.
                if (account.IsCancellationRequested) continue;
                var run = disposed ? null : TryStartOrJoin(userId, account);
                start = run is not null ? FavouriteStart.Accepted : disposed ? FavouriteStart.Stopped : FavouriteStart.Full;
                return run;
            }
        }
        // A stopping server outranks a disconnected account.
        lock (gate) if (disposed) start = FavouriteStart.Stopped;
        return null;
    }

    // Null only for a disconnected account; a full queue or a stopped server throws.
    private Run? Select(Guid userId, CancellationToken account)
    {
        var run = TrySelect(userId, account, out var start);
        ObjectDisposedException.ThrowIf(start == FavouriteStart.Stopped, this);
        return start == FavouriteStart.Full ? throw new InvalidOperationException("Too many favourite synchronizations are waiting.") : run;
    }

    // Called under the gate with a token read before it: account cancellation can call Finish inline.
    private Run? TryStartOrJoin(Guid userId, CancellationToken account)
    {
        if (!runs.TryGetValue(userId, out var active) && runs.Count >= MaximumRuns) return null;
        if (active is not null) return SelectRun(active, account);

        var run = new Run(account);
        runs.Add(userId, run);
        Start(userId, run);
        return run;
    }

    // Called under the gate. A waiting run starts only when promoted by Finish.
    private static Run SelectRun(Run active, CancellationToken account)
    {
        var waiting = active.FollowUp;
        // A reconnect may have selected newer work since this caller read the account token.
        if (account.IsCancellationRequested)
        {
            if (waiting?.AccountToken is { IsCancellationRequested: false } waitingAccount) account = waitingAccount;
            else if (!active.AccountToken.IsCancellationRequested) account = active.AccountToken;
        }

        if (active.AccountToken == account &&
            (!active.LocalReadStarted || active.StopRequested || account.IsCancellationRequested))
            return active;

        if (waiting is not null && waiting.AccountToken == account) return waiting;

        var followUp = new Run(account) { IsFollowUp = true };
        waiting?.EndWithoutStarting();
        active.FollowUp = followUp;
        return followUp;
    }

    private void Start(Guid userId, Run run)
    {
        // The reconciliation matches the library synchronously; it must not run on the caller's thread.
        _ = Task.Run(() => ExecuteAsync(userId, run), CancellationToken.None);
    }

    private async Task ExecuteAsync(Guid userId, Run run)
    {
        RunResult result = default;
        try
        {
            lock (gate)
                if (disposed || run.StopRequested || run.AccountToken.IsCancellationRequested) return;

            result = await ReconcileAsync(userId, run).ConfigureAwait(false);
            if (!run.Token.IsCancellationRequested && result.Failure is { } failure and not NotConnectedException)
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
                // Last.fm can reject the session during the earlier run, or while this run waits for a slot,
                // without cancelling the token; check once the slot is held, right before the work.
                if (run.IsFollowUp && await favourites.NeedsReconnectAsync(userId, run.Token).ConfigureAwait(false)) return default;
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
            var next = run.FollowUp;
            var stopped = disposed || run.StopRequested;
            if (next is not null && !stopped && !next.AccountToken.IsCancellationRequested)
            {
                runs[userId] = next;
                Start(userId, next);
            }
            else
            {
                next?.EndWithoutStarting();
                runs.Remove(userId);
                if (disposed && runs.Count == 0) slots.Dispose();
            }
            run.End(stopped ? default : result);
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
        private readonly CancellationTokenSource source;
        private readonly TaskCompletionSource<RunResult> completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private bool ended;

        public Run(CancellationToken account)
        {
            AccountToken = account;
            source = CancellationTokenSource.CreateLinkedTokenSource(account);
            Token = source.Token;
        }

        public CancellationToken AccountToken { get; }
        public CancellationToken Token { get; }
        public bool IsFollowUp { get; init; }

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

        public void EndWithoutStarting()
        {
            CloseCancellation();
            End(default);
        }
    }
}

/// <summary>What <see cref="FavouriteRuns.TryStart"/> did with the request.</summary>
public enum FavouriteStart
{
    /// <summary>A run was started or joined.</summary>
    Accepted,
    /// <summary>The account is disconnected; nothing was started.</summary>
    Disconnected,
    /// <summary>Too many runs wait; nothing was started.</summary>
    Full,
    /// <summary>The server is stopping; nothing was started.</summary>
    Stopped,
}
