using System.Text.Json;
using JellySin.Plugin.Lastfm.Features;
using JellySin.Plugin.Lastfm.Storage;
using JellySin.Plugin.Lastfm.Tests.Core;

namespace JellySin.Plugin.Lastfm.Tests.Features;

public sealed class FavouritesFollowUpTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;
    private static readonly TimeSpan Limit = TimeSpan.FromSeconds(10);

    [Fact]
    public async Task IsRunningCanAnswerWhileTryStartWaitsForAccountCancellation()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        var ct = Ct;
        var cancelling = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var starting = new TaskCompletionSource<Thread>(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        using var registration = f.Core.Accounts.GetOperationToken(user).Register(() =>
        {
            cancelling.SetResult();
            Assert.True(release.Wait(Limit, ct), "The cancellation callback was never released.");
        });

        var disconnect = Task.Run(() => f.Core.Accounts.DisconnectAsync(user, ct), ct);
        Task? start = null;
        Task<bool>? status = null;
        try
        {
            await cancelling.Task.WaitAsync(Limit, ct);
            start = Task.Factory.StartNew(() =>
            {
                starting.SetResult(Thread.CurrentThread);
                f.Runs.TryStart(user);
            }, ct, TaskCreationOptions.LongRunning, TaskScheduler.Default);

            var thread = await starting.Task.WaitAsync(Limit, ct);
            var checkBound = TimeSpan.FromSeconds(2);
            // This thread has no other waits between signalling and trying to start.
            Assert.True(SpinWait.SpinUntil(() => thread.ThreadState.HasFlag(ThreadState.WaitSleepJoin), checkBound),
                "TryStart did not reach the account lock.");
            status = Task.Run(() => f.Runs.IsRunning(user), ct);
            Assert.True(await Task.WhenAny(status, Task.Delay(checkBound, ct)) == status,
                "IsRunning waited for the account cancellation callback.");
            Assert.False(await status.WaitAsync(checkBound, ct));
        }
        finally
        {
            release.Set();
            await Task.WhenAll(disconnect, start ?? Task.CompletedTask, status ?? Task.CompletedTask).WaitAsync(Limit, ct);
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task StaleRequestJoinsTheRenewedRun(bool waitForPromotion)
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        var staleAccount = f.Core.Accounts.GetOperationToken(user);
        // The stale token differs from both the held run's token and the renewed run's token.
        await ReconnectAsync(f).WaitAsync(Limit, Ct);
        await f.Favourites.SetEnabledAsync(user, true, Ct).WaitAsync(Limit, Ct);
        var track = f.AddLocal("Liked across reconnects", favourite: true);
        var oldRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var newRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var newRelease = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var oldRelease = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = _ =>
        {
            if (oldRead.TrySetResult()) Assert.True(oldRelease.Wait(Limit, Ct));
        };

        var old = f.Runs.SyncAsync(user, Ct);
        try
        {
            await oldRead.Task.WaitAsync(Limit, Ct);
            await ReconnectAsync(f).WaitAsync(Limit, Ct);
            f.Core.Client.AsyncHandler = async (method, _, ct) =>
            {
                if (method != "user.getLovedTracks") return JsonDocument.Parse("{}");
                newRead.TrySetResult();
                await newRelease.Task.WaitAsync(Limit, ct);
                return FeatureFixture.Page("lovedtracks", []);
            };

            var live = f.Runs.SyncAsync(user, Ct);
            if (waitForPromotion)
            {
                oldRelease.Set();
                await newRead.Task.WaitAsync(Limit, Ct);
            }

            var stale = f.Runs.SyncForAccountAsync(user, staleAccount, Ct);
            oldRelease.Set();
            newRelease.TrySetResult();
            await old.WaitAsync(Limit, Ct);
            var review = await live.WaitAsync(Limit, Ct);
            Assert.NotNull(review.LastSync);
            Assert.Equal(review.LastSync, (await stale.WaitAsync(Limit, Ct)).LastSync);
            Assert.Single(f.FavouriteLog.Lines);
            var love = Assert.Single(f.Core.Client.Calls, call => call.Method == "track.love" && call.Values["track"] == track.Track.Title);
            Assert.Equal("renewed-test-session", love.Session);
        }
        finally
        {
            oldRelease.Set();
            newRelease.TrySetResult();
        }
    }

    [Fact]
    public async Task ReconnectCancelsTheHeldRunAndItsWaitingFollowUp()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        var stored = await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Liked before reconnecting", favourite: true);
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = _ =>
        {
            if (read.TrySetResult()) Assert.True(release.Wait(Limit, Ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        var waiting = f.Runs.SyncAsync(user, Ct);
        int callsAfterReconnect;
        try
        {
            await ReconnectAsync(f);
            callsAfterReconnect = f.Core.Client.Calls.Count;
        }
        finally { release.Set(); }

        var reviews = await Task.WhenAll(first, waiting).WaitAsync(Limit, Ct);
        Assert.Equal(callsAfterReconnect, f.Core.Client.Calls.Count);
        Assert.Empty(f.FavouriteLog.Lines);
        Assert.False(f.Runs.IsRunning(user));
        Assert.All(reviews, review =>
        {
            Assert.Equal(stored.Enabled, review.Enabled);
            Assert.Equal(stored.LastSync, review.LastSync);
            Assert.Equal(stored.Status, review.Status);
            Assert.Equal(stored.Pending, review.Pending);
        });
    }

    [Fact]
    public async Task RequestsAfterReconnectShareOneRunOnTheRenewedConnection()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Liked before reconnecting", favourite: true);
        var later = f.AddLocal("Liked after reconnecting");
        var firstRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var nextRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var firstRelease = new ManualResetEventSlim();
        using var nextRelease = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = _ =>
        {
            if (firstRead.TrySetResult()) Assert.True(firstRelease.Wait(Limit, Ct));
            else if (nextRead.TrySetResult()) Assert.True(nextRelease.Wait(Limit, Ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await firstRead.Task.WaitAsync(Limit, Ct);
        var waiting = f.Runs.SyncAsync(user, Ct);
        Task<FavouriteReview> second;
        Task<FavouriteReview> third;
        try
        {
            await ReconnectAsync(f);
            f.Library.SetFavourite(user, later.Id, true, Ct);
            second = f.Runs.SyncAsync(user, Ct);
            third = f.Runs.SyncAsync(user, Ct);
        }
        finally { firstRelease.Set(); }

        try
        {
            await nextRead.Task.WaitAsync(Limit, Ct);
            Assert.True(f.Runs.IsRunning(user));
            Assert.False(second.IsCompleted);
            Assert.False(third.IsCompleted);
            Assert.Null((await first.WaitAsync(Limit, Ct)).LastSync);
            Assert.Null((await waiting.WaitAsync(Limit, Ct)).LastSync);
        }
        finally { nextRelease.Set(); }

        foreach (var request in new[] { second, third })
        {
            Assert.NotNull((await request.WaitAsync(Limit, Ct)).LastSync);
            var love = Assert.Single(f.Core.Client.Calls, call => call.Method == "track.love" && call.Values["track"] == later.Track.Title);
            Assert.Equal("renewed-test-session", love.Session);
        }
        Assert.False(f.Runs.IsRunning(user));
        Assert.Single(f.FavouriteLog.Lines);
    }

    [Fact]
    public async Task DisconnectReturnsTheClearedStoredReview()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Liked before disconnecting", favourite: true);
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = _ =>
        {
            if (read.TrySetResult()) Assert.True(release.Wait(Limit, Ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        var waiting = f.Runs.SyncAsync(user, Ct);
        try { await f.Core.Accounts.DisconnectAsync(user, Ct); }
        finally { release.Set(); }

        var reviews = await Task.WhenAll(first, waiting).WaitAsync(Limit, Ct);
        Assert.All(reviews, review =>
        {
            Assert.False(review.Enabled);
            Assert.Null(review.LastSync);
            Assert.Null(review.Status);
            Assert.Empty(review.Pending);
        });
        Assert.False(f.Runs.IsRunning(user));
        Assert.Equal(2, f.Core.Client.Calls.Count);
    }

    [Fact]
    public async Task ADisconnectedAccountGetsNoRun()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct).WaitAsync(Limit, Ct);
        await f.Core.Accounts.DisconnectAsync(user, Ct).WaitAsync(Limit, Ct);
        var calls = f.Core.Client.Calls.Count;

        // The token stays cancelled after every reread, so the work must not be reported as accepted.
        Assert.Equal(FavouriteStart.Disconnected, f.Runs.TryStart(user));
        Assert.False(f.Runs.IsRunning(user));
        var review = await f.Runs.SyncAsync(user, Ct).WaitAsync(Limit, Ct);

        Assert.False(review.Enabled);
        Assert.False(f.Runs.IsRunning(user));
        Assert.Equal(calls, f.Core.Client.Calls.Count);
    }

    [Fact]
    public async Task AFollowUpDoesNotRunOnceTheAccountNeedsReconnecting()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct).WaitAsync(Limit, Ct);
        var reads = 0;
        var firstRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            Interlocked.Increment(ref reads);
            if (firstRead.TrySetResult()) Assert.True(release.Wait(Limit, ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await firstRead.Task.WaitAsync(Limit, Ct);
        var followUp = f.Runs.SyncAsync(user, Ct);
        // A rejected session marks the account without cancelling the work token.
        await f.Core.Accounts.MarkReconnectAsync(user, Ct).WaitAsync(Limit, Ct);
        await f.Runs.ReleaseToEndAsync(user, release, Ct);
        await Task.WhenAll(first, followUp).WaitAsync(Limit, Ct);

        Assert.Equal(1, Volatile.Read(ref reads));
        Assert.False(f.Runs.IsRunning(user));
    }

    [Fact]
    public async Task AStoppingServerOutranksADisconnectedAccount()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        await f.Core.Accounts.DisconnectAsync(user, Ct).WaitAsync(Limit, Ct);
        f.Runs.Dispose();

        Assert.Equal(FavouriteStart.Stopped, f.Runs.TryStart(user));
    }

    [Fact]
    public async Task RequestWithATokenFromBeforeAReconnectSyncsOnTheRenewedConnection()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        var staleAccount = f.Core.Accounts.GetOperationToken(user);
        await ReconnectAsync(f).WaitAsync(Limit, Ct);
        await f.Favourites.SetEnabledAsync(user, true, Ct).WaitAsync(Limit, Ct);
        var track = f.AddLocal("Liked before the request", favourite: true);

        // No run exists, so the request must not start one on the cancelled account token.
        var review = await f.Runs.SyncForAccountAsync(user, staleAccount, Ct).WaitAsync(Limit, Ct);

        Assert.NotNull(review.LastSync);
        var love = Assert.Single(f.Core.Client.Calls, call => call.Method == "track.love" && call.Values["track"] == track.Track.Title);
        Assert.Equal("renewed-test-session", love.Session);
        Assert.False(f.Runs.IsRunning(user));
    }

    [Fact]
    public async Task ASuccessfulRunAnswersWithTheStoredReview()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync().WaitAsync(Limit, Ct);
        var user = f.Core.UserId;
        var local = f.AddLocal("Loved twice", favourite: true);
        f.Loved.Add(local.Track);
        await f.EnableAndSyncAsync(Ct).WaitAsync(Limit, Ct);
        f.Library.SetFavourite(user, local.Id, false, Ct);
        var store = new ReviewHandledAfterRunWrite(f.Core.Store);
        var favourites = new FavouritesService(f.Api, f.Library, f.Library, store, f.Locks, f.Core.Clock, f.Core.Accounts, f.FavouriteLog, f.Reuse);
        using var runs = new FavouriteRuns(favourites, f.Core.Clock, Microsoft.Extensions.Logging.Abstractions.NullLogger<FavouriteRuns>.Instance);

        var review = await runs.SyncAsync(user, Ct).WaitAsync(Limit, Ct);

        // The run proposed the removal, then the review was handled before the request answered.
        Assert.Contains("1 removals awaiting review", f.FavouriteLog.LatestRecord.Message, StringComparison.Ordinal);
        Assert.Equal(1, store.Handled);
        Assert.Empty(review.Pending);
        Assert.NotNull(review.LastSync);
    }

    /// <summary>Clears the pending reviews right after the run's final write, as a review handled at that moment would.</summary>
    private sealed class ReviewHandledAfterRunWrite(IStateStore inner) : IStateStore
    {
        public int Handled { get; private set; }

        public Task<T?> ReadAsync<T>(Guid userId, string key, CancellationToken cancellationToken) =>
            inner.ReadAsync<T>(userId, key, cancellationToken);

        public Task WriteAsync<T>(Guid userId, string key, T value, CancellationToken cancellationToken) =>
            inner.WriteAsync(userId, key, value, cancellationToken);

        public Task<T> UpdateAsync<T>(Guid userId, string key, Func<T?, T> update, CancellationToken cancellationToken) =>
            inner.UpdateAsync(userId, key, update, cancellationToken);

        public async Task DeleteAsync(Guid userId, string key, CancellationToken cancellationToken)
        {
            await inner.DeleteAsync(userId, key, cancellationToken).ConfigureAwait(false);
            if (key != "feature-favourite-additions") return;
            await inner.UpdateAsync<FavouriteState>(userId, "feature-favourites", state => state! with { Pending = [] }, cancellationToken)
                .ConfigureAwait(false);
            Handled++;
        }

        public Task DeleteUserAsync(Guid userId, CancellationToken cancellationToken) => inner.DeleteUserAsync(userId, cancellationToken);

        public Task<IReadOnlyList<Guid>> GetUsersAsync(CancellationToken cancellationToken) => inner.GetUsersAsync(cancellationToken);
    }

    private static async Task ReconnectAsync(FeatureFixture f)
    {
        var user = f.Core.UserId;
        var previous = f.Core.Accounts.GetOperationToken(user);
        f.Core.Client.Handler = (method, parameters, session) => method switch
        {
            "auth.getSession" => JsonDocument.Parse("""{"session":{"name":"TestListener","key":"renewed-test-session"}}"""),
            "track.love" => JsonDocument.Parse("{}"),
            _ => f.Respond(method, parameters, session),
        };
        await f.Core.ApproveAsync(user);
        await f.Core.Accounts.FinishAsync(user, Ct);
        Assert.True(previous.IsCancellationRequested);
        Assert.False(f.Core.Accounts.GetOperationToken(user).IsCancellationRequested);
    }

    [Fact]
    public async Task RequestAfterLocalReadSendsNewFavouriteBeforeAnswering()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Initially liked", favourite: true);
        var later = f.AddLocal("Liked after the read");
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            read.TrySetResult();
            Assert.True(release.Wait(Limit, ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        f.Library.SetFavourite(user, later.Id, true, Ct);
        var second = f.Runs.SyncAsync(user, Ct);
        release.Set();

        var review = await second.WaitAsync(Limit, Ct);
        Assert.NotNull(review.LastSync);
        Assert.Contains(f.Loved, track => track.Title == later.Track.Title);
        await first.WaitAsync(Limit, Ct);
    }

    [Fact]
    public async Task LaterRequestsShareOneFollowUpWithoutRepeatingAnEarlierLove()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        var initial = f.AddLocal("Initially liked", favourite: true);
        var later = f.AddLocal("Liked later");
        var firstRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var nextRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var firstRelease = new ManualResetEventSlim();
        using var nextRelease = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            if (firstRead.TrySetResult()) Assert.True(firstRelease.Wait(Limit, ct));
            else if (nextRead.TrySetResult()) Assert.True(nextRelease.Wait(Limit, ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await firstRead.Task.WaitAsync(Limit, Ct);
        f.Library.SetFavourite(user, later.Id, true, Ct);
        var second = f.Runs.SyncAsync(user, Ct);
        var third = f.Runs.SyncAsync(user, Ct);
        var background = f.Runs.ReleaseToEndAsync(user, firstRelease, Ct);

        try
        {
            Assert.Same(nextRead.Task, await Task.WhenAny(nextRead.Task, second).WaitAsync(Limit, Ct));
            Assert.NotNull((await first.WaitAsync(Limit, Ct)).LastSync);
            Assert.True(f.Runs.IsRunning(user));
            Assert.False(second.IsCompleted);
            Assert.False(third.IsCompleted);
            Assert.False(background.IsCompleted);
        }
        finally { nextRelease.Set(); }

        await Task.WhenAll(second, third, background).WaitAsync(Limit, Ct);
        Assert.False(f.Runs.IsRunning(user));
        Assert.Equal(2, f.FavouriteLog.Lines.Count);
        var loves = f.Core.Client.Calls.Where(call => call.Method == "track.love").Select(call => call.Values["track"]);
        Assert.Equal([initial.Track.Title, later.Track.Title], loves);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task StoppingEndsTheHeldRunAndItsWaitingFollowUp(bool dispose)
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Held track", favourite: true);
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            read.TrySetResult();
            Assert.True(release.Wait(Limit, ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        var waiting = f.Runs.SyncAsync(user, Ct);
        if (dispose) f.Runs.Dispose();
        else Assert.False((await f.Runs.SetEnabledAsync(user, false, Ct).WaitAsync(Limit, Ct)).Enabled);

        var reviews = await Task.WhenAll(first, waiting).WaitAsync(Limit, Ct);
        Assert.False(f.Runs.IsRunning(user));
        Assert.All(reviews, review => Assert.Null(review.LastSync));
        Assert.Empty(f.Loved);
        Assert.Equal(2, f.Core.Client.Calls.Count(call => call.Method == "user.getLovedTracks"));
    }

    [Fact]
    public async Task AFailedRunDoesNotFailItsFollowUp()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        var local = f.AddLocal("Loved by the follow-up", favourite: true);
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            if (!read.TrySetResult()) return;
            Assert.True(release.Wait(Limit, ct));
            throw new IOException("Planted run failure");
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        var waiting = f.Runs.SyncAsync(user, Ct);
        release.Set();

        var failure = await Assert.ThrowsAsync<IOException>(() => first.WaitAsync(Limit, Ct));
        Assert.Equal("Planted run failure", failure.Message);
        var review = await waiting.WaitAsync(Limit, Ct);
        Assert.NotNull(review.LastSync);
        Assert.Equal(local.Track.Title, Assert.Single(f.Loved).Title);
    }

    [Fact]
    public async Task TryStartAfterLocalReadSchedulesAFollowUp()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var user = f.Core.UserId;
        await f.Favourites.SetEnabledAsync(user, true, Ct);
        f.AddLocal("Initially liked", favourite: true);
        var later = f.AddLocal("Liked later");
        var read = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var matching = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var releaseRead = new ManualResetEventSlim();
        using var releaseMatch = new ManualResetEventSlim();
        f.Library.AfterGetFavourites = ct =>
        {
            if (read.TrySetResult()) Assert.True(releaseRead.Wait(Limit, ct));
        };
        f.Library.OnMatch = ct =>
        {
            if (matching.TrySetResult()) Assert.True(releaseMatch.Wait(Limit, ct));
        };

        var first = f.Runs.SyncAsync(user, Ct);
        await read.Task.WaitAsync(Limit, Ct);
        f.Library.SetFavourite(user, later.Id, true, Ct);
        Assert.Equal(FavouriteStart.Accepted, f.Runs.TryStart(user));
        releaseRead.Set();
        await first.WaitAsync(Limit, Ct);

        // Only the follow-up has the first run's love to match before reading local favourites.
        await matching.Task.WaitAsync(Limit, Ct);
        await f.Runs.ReleaseToEndAsync(user, releaseMatch, Ct);
        Assert.Contains(f.Loved, track => track.Title == later.Track.Title);
        Assert.Equal(2, f.FavouriteLog.Lines.Count);
    }
}
