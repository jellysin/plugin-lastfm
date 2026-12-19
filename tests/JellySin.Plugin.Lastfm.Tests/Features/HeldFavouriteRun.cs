using JellySin.Plugin.Lastfm.Features;

namespace JellySin.Plugin.Lastfm.Tests.Features;

internal static class HeldFavouriteRun
{
    /// <summary>Selects the current run or its follow-up before releasing the gate, then waits for that selection.</summary>
    internal static async Task ReleaseToEndAsync(this FavouriteRuns runs, Guid userId, ManualResetEventSlim release, CancellationToken ct)
    {
        Assert.False(release.IsSet, "The release gate is already set.");
        Assert.True(runs.IsRunning(userId), "No favourite run is held for this user.");

        var ended = runs.RunToEndAsync(userId, ct);
        release.Set();
        await ended.WaitAsync(TimeSpan.FromSeconds(10), ct).ConfigureAwait(false);
    }
}
