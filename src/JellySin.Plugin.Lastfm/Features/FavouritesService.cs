using JellySin.Plugin.Lastfm.Api;
using JellySin.Plugin.Lastfm.Configuration;
using JellySin.Plugin.Lastfm.Storage;
using Microsoft.Extensions.Logging;

namespace JellySin.Plugin.Lastfm.Features;

public sealed record FavouriteRemoval(Guid Id, Guid ItemId, MusicTrack Track, string RemoveFrom,
    string LocalRevision = "", DateTimeOffset? RemoteLovedAt = null);
public sealed record FavouriteReview(bool Enabled, IReadOnlyList<FavouriteRemoval> Pending, DateTimeOffset? LastSync,
    string? Status)
{
    /// <summary>Whether a run can still change this review. Only <see cref="FavouriteRuns"/> knows and sets it.</summary>
    public bool Running { get; init; }
}
public sealed record FavouriteObservation(MusicTrack Track, bool Local, bool Remote,
    string LocalRevision = "", DateTimeOffset? RemoteLovedAt = null);
public sealed record FavouriteAddition(Guid ItemId, MusicTrack Track, string Target, string LocalRevision);
public sealed record FavouriteState(bool Enabled, Dictionary<Guid, FavouriteObservation> Observed,
    List<FavouriteRemoval> Pending, DateTimeOffset? LastSync = null, string? Status = null, Guid? AfterItem = null);

public sealed class FavouritesService(MusicApi api, IMusicLibrary library, IMusicWriter writer, IStateStore store,
    FeatureLocks locks, TimeProvider clock, AccountService accounts, ILogger<FavouritesService> logger, LovedReuse? reuse = null)
{
    private const string Key = "feature-favourites";
    private const string AdditionsKey = "feature-favourite-additions";
    private const int RunTracks = 200;

    /// <summary>How long a request waits for the user's lock while a reconciliation holds it.</summary>
    public TimeSpan LockWait { get; init; } = TimeSpan.FromSeconds(10);

    public async Task<FavouriteReview> GetReviewAsync(Guid userId, CancellationToken ct) =>
        Review(await ReadAsync(userId, ct).ConfigureAwait(false));

    internal CancellationToken GetAccountOperationToken(Guid userId) => accounts.GetOperationToken(userId);

    internal async Task<bool> NeedsReconnectAsync(Guid userId, CancellationToken ct) =>
        await accounts.GetAsync(userId, ct).ConfigureAwait(false) is not { NeedsReconnect: false };

    public async Task<FavouriteReview> SetEnabledAsync(Guid userId, bool enabled, CancellationToken ct)
    {
        using var accountOperation = accounts.LinkOperation(userId, ct);
        ct = accountOperation.Token;
        using (await EnterUserLockAsync(userId, ct).ConfigureAwait(false))
        {
            var state = await ReadAsync(userId, ct).ConfigureAwait(false);
            // A fresh opt-in starts an additive merge. Old differences must not become removal instructions.
            state = enabled && !state.Enabled ? new(true, [], []) : state with { Enabled = enabled };
            await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
            return Review(state);
        }
    }

    public async Task NoteUnfinishedAsync(Guid userId, CancellationToken ct)
    {
        using var accountOperation = accounts.LinkOperation(userId, ct);
        ct = accountOperation.Token;
        using (await EnterUserLockAsync(userId, ct).ConfigureAwait(false))
        {
            var state = await ReadAsync(userId, ct).ConfigureAwait(false);
            if (!state.Enabled) return;
            state = state with { Status = "The last synchronization did not finish. Synchronize again." };
            await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
        }
    }

    public Task<FavouriteReview> SyncAsync(Guid userId, CancellationToken ct) => SyncWithLocalReadAsync(userId, ct, null);

    internal async Task<FavouriteReview> SyncWithLocalReadAsync(Guid userId, CancellationToken ct, Action? beginLocalRead)
    {
        using var accountOperation = accounts.LinkOperation(userId, ct);
        ct = accountOperation.Token;
        using var lease = await locks.EnterAsync(userId, ct).ConfigureAwait(false);
        var state = await ReadAsync(userId, ct).ConfigureAwait(false);
        if (!state.Enabled) return Review(state);
        var remote = await ReadLovedAsync(userId, ct).ConfigureAwait(false);
        if (!remote.Complete)
        {
            NotePause(userId, remote.Gap);
            state = state with { Status = "Last.fm returned an incomplete or changing loved-track collection; synchronization is paused." };
            await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
            return Review(state);
        }
        var (remoteItems, unresolved) = Resolve(userId, remote.Tracks, ct);
        await RecoverAdditionsAsync(userId, state, remoteItems, ct).ConfigureAwait(false);
        var additions = new List<FavouriteAddition>();
        beginLocalRead?.Invoke();
        var localItems = library.GetFavourites(userId, ct).ToDictionary(t => t.Id);
        var ids = localItems.Keys.Concat(remoteItems.Keys).Concat(state.Observed.Keys).Distinct().Take(20001).ToArray();
        if (ids.Length > 20000) throw new InvalidOperationException("Favourite reconciliation reached its 20,000-track limit.");
        var batch = ids.Order().Where(id => state.AfterItem is null || id.CompareTo(state.AfterItem.Value) > 0).Take(RunTracks + 1).ToArray();
        // After the first full pass, a change outside this run's window is reconciled now rather than when the window reaches it.
        var changed = state.LastSync is null ? Enumerable.Empty<Guid>() : Changed(state, localItems, remoteItems).Except(batch.Take(RunTracks)).Order().Take(RunTracks);
        foreach (var id in changed.Concat(batch.Take(RunTracks)))
            await ReconcileTrackAsync(userId, id, remoteItems.GetValueOrDefault(id), unresolved, state, additions, ct).ConfigureAwait(false);
        var complete = batch.Length <= RunTracks;
        state = state with
        {
            AfterItem = complete ? null : batch[RunTracks - 1],
            LastSync = complete ? clock.GetUtcNow() : state.LastSync,
            Status = !complete ? "Processed 200 tracks. Synchronize again to continue; background refresh also resumes this work."
                : unresolved.Count == 0 ? "Synchronized; removals require review."
                : "Synchronized unambiguous tracks; unresolved identities were left unchanged."
        };
        await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
        await store.DeleteAsync(userId, AdditionsKey, ct).ConfigureAwait(false);
        NoteFinished(userId, state, additions, complete, unresolved.Count);
        return Review(state);
    }

    private async Task ReconcileTrackAsync(Guid userId, Guid itemId, MusicTrack? remoteTrack, HashSet<string> unresolved,
        FavouriteState state, List<FavouriteAddition> additions, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        LocalMusic? local;
        try { local = library.Get(userId, itemId, ct); }
        catch (KeyNotFoundException) { local = null; }
        if (local is null || string.IsNullOrWhiteSpace(local.Track.Artist) || string.IsNullOrWhiteSpace(local.Track.Title))
        {
            state.Observed.Remove(itemId);
            state.Pending.RemoveAll(p => p.ItemId == itemId);
            return;
        }
        // A name collision rejected by the library matcher proves neither a love nor a removal.
        if (unresolved.Contains(MusicFeatureService.TrackKey(local.Track))) return;
        await ReconcileAsync(userId, local, remoteTrack, state, additions, ct).ConfigureAwait(false);
    }

    public Task<FavouriteReview> ReviewRemovalAsync(Guid userId, Guid reviewId, bool apply, CancellationToken ct) =>
        ReviewRemovalWithStoredAsync(userId, reviewId, apply, null, ct);

    /// <summary>Calls <paramref name="stored"/> after the decision is stored and before another run can change the review.</summary>
    internal async Task<FavouriteReview> ReviewRemovalWithStoredAsync(Guid userId, Guid reviewId, bool apply, Action? stored, CancellationToken ct)
    {
        using var accountOperation = accounts.LinkOperation(userId, ct);
        ct = accountOperation.Token;
        using var lease = await EnterUserLockAsync(userId, ct).ConfigureAwait(false);
        var state = await ReadAsync(userId, ct).ConfigureAwait(false);
        if (!state.Enabled) throw new InvalidOperationException("Favourite synchronization is disabled.");
        var pending = state.Pending.SingleOrDefault(p => p.Id == reviewId) ?? throw new KeyNotFoundException("Review no longer exists.");
        var remote = await ReadLovedAsync(userId, ct).ConfigureAwait(false);
        if (!remote.Complete) throw new InvalidOperationException("Cannot verify this removal while Last.fm's collection is incomplete.");
        var (remoteItems, unresolved) = Resolve(userId, remote.Tracks, ct);
        if (unresolved.Contains(MusicFeatureService.TrackKey(pending.Track)))
            throw new InvalidOperationException("The remote track cannot be matched unambiguously. Synchronize again.");
        var remoteTrack = remoteItems.GetValueOrDefault(pending.ItemId);
        var remotelyLoved = remoteTrack is not null;
        var local = library.Get(userId, pending.ItemId, ct);
        if (library.Match(userId, pending.Track, ct).ItemId != pending.ItemId)
            throw new InvalidOperationException("The track's identity changed. Synchronize again.");
        var unchanged = pending.RemoveFrom == "lastfm" ? !local.Favourite && remotelyLoved : local.Favourite && !remotelyLoved;
        unchanged &= pending.LocalRevision == local.FavouriteRevision;
        if (pending.RemoveFrom == "lastfm") unchanged &= pending.RemoteLovedAt.HasValue && pending.RemoteLovedAt == remoteTrack?.PlayedAt;
        if (apply && !unchanged) throw new InvalidOperationException("This favourite changed or its edit date cannot be verified. Synchronize again.");
        if (apply && pending.RemoveFrom == "lastfm")
            await api.SetLovedAsync(userId, pending.Track, false, ct).ConfigureAwait(false);
        else if (apply && !writer.TrySetFavourite(userId, pending.ItemId, false, pending.LocalRevision, ct))
            throw new InvalidOperationException("This favourite changed during review. Synchronize again.");
        local = library.Get(userId, pending.ItemId, ct);
        state.Pending.Remove(pending);
        state.Observed[pending.ItemId] = new(local.Track, local.Favourite, apply ? false : remotelyLoved,
            local.FavouriteRevision, apply ? null : remoteTrack?.PlayedAt);
        await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
        stored?.Invoke();
        return Review(state);
    }

    private async Task ReconcileAsync(Guid userId, LocalMusic local, MusicTrack? remoteTrack, FavouriteState state,
        List<FavouriteAddition> additions, CancellationToken ct)
    {
        var remote = remoteTrack is not null;
        var previous = state.Observed.GetValueOrDefault(local.Id);
        if (previous is not null && MusicFeatureService.TrackKey(previous.Track) != MusicFeatureService.TrackKey(local.Track))
        {
            state.Pending.RemoveAll(p => p.ItemId == local.Id);
            previous = null;
        }
        var pending = state.Pending.FirstOrDefault(p => p.ItemId == local.Id);
        if (pending is not null && local.Favourite == remote)
        {
            state.Pending.Remove(pending);
            pending = null;
        }
        if (pending is not null && (pending.LocalRevision != local.FavouriteRevision || pending.RemoteLovedAt != remoteTrack?.PlayedAt))
        {
            state.Pending.Remove(pending);
            state.Pending.Add(new(Guid.NewGuid(), local.Id, local.Track, pending.RemoveFrom, local.FavouriteRevision, remoteTrack?.PlayedAt));
        }
        if (pending is null && previous is not null && local.Favourite != remote)
        {
            if ((previous.Local || previous.LocalRevision != local.FavouriteRevision) && !local.Favourite && remote)
                state.Pending.Add(new(Guid.NewGuid(), local.Id, local.Track, "lastfm", local.FavouriteRevision, remoteTrack?.PlayedAt));
            else if (previous.Remote && !remote && local.Favourite)
                state.Pending.Add(new(Guid.NewGuid(), local.Id, local.Track, "jellyfin", local.FavouriteRevision, remoteTrack?.PlayedAt));
        }
        if (!state.Pending.Any(p => p.ItemId == local.Id))
        {
            if (local.Favourite && !remote && (previous is null || !previous.Local))
            {
                await StageAdditionAsync(userId, local, "lastfm", additions, ct).ConfigureAwait(false);
                await api.SetLovedAsync(userId, local.Track, true, ct).ConfigureAwait(false);
                remote = true;
            }
            else if (!local.Favourite && remote && (previous is null || !previous.Remote))
            {
                await StageAdditionAsync(userId, local, "jellyfin", additions, ct).ConfigureAwait(false);
                writer.TrySetFavourite(userId, local.Id, true, local.FavouriteRevision, ct);
                local = library.Get(userId, local.Id, ct);
                if (!local.Favourite) state.Pending.Add(new(Guid.NewGuid(), local.Id, local.Track, "lastfm", local.FavouriteRevision, remoteTrack?.PlayedAt));
            }
        }
        state.Observed[local.Id] = new(local.Track, local.Favourite, remote, local.FavouriteRevision, remoteTrack?.PlayedAt);
    }

    /// <summary>Ids whose favourite or love differs from what the last run observed of them. A love this plugin sent has no
    /// observed date: Last.fm listing it with one is no change, and a collection that does not show it yet proposes no removal.</summary>
    private static IEnumerable<Guid> Changed(FavouriteState state, Dictionary<Guid, LocalMusic> local, Dictionary<Guid, MusicTrack> remote)
    {
        var added = local.Where(item => state.Observed.GetValueOrDefault(item.Key) is not { Local: true } seen || seen.LocalRevision != item.Value.FavouriteRevision);
        var loved = remote.Where(track => state.Observed.GetValueOrDefault(track.Key) is not { Remote: true } seen || (seen.RemoteLovedAt is not null && seen.RemoteLovedAt != track.Value.PlayedAt));
        var removed = state.Observed.Where(seen => (seen.Value.Local && !local.ContainsKey(seen.Key))
            || (seen.Value.Remote && seen.Value.RemoteLovedAt is not null && !remote.ContainsKey(seen.Key)));
        return added.Select(item => item.Key).Concat(loved.Select(track => track.Key)).Concat(removed.Select(seen => seen.Key)).Distinct();
    }

    private async Task StageAdditionAsync(Guid userId, LocalMusic local, string target, List<FavouriteAddition> additions, CancellationToken ct)
    {
        additions.Add(new(local.Id, local.Track, target, local.FavouriteRevision));
        await store.WriteAsync(userId, AdditionsKey, additions, ct).ConfigureAwait(false);
    }

    private async Task RecoverAdditionsAsync(Guid userId, FavouriteState state, Dictionary<Guid, MusicTrack> remote, CancellationToken ct)
    {
        var additions = await store.ReadAsync<List<FavouriteAddition>>(userId, AdditionsKey, ct).ConfigureAwait(false);
        if (additions is null) return;
        if (additions.Count > 200) throw new InvalidDataException("Favourite recovery journal exceeds its operation limit.");
        foreach (var addition in additions)
        {
            if (library.Match(userId, addition.Track, ct).ItemId != addition.ItemId) continue;
            var local = library.Get(userId, addition.ItemId, ct);
            var remotelyLoved = remote.TryGetValue(local.Id, out var loved);
            var wasAdded = addition.Target == "lastfm" ? remotelyLoved
                : local.Favourite || local.FavouriteRevision != addition.LocalRevision;
            state.Observed[local.Id] = new(local.Track, wasAdded, wasAdded && remotelyLoved,
                addition.LocalRevision, loved?.PlayedAt);
        }
        await store.WriteAsync(userId, Key, state, ct).ConfigureAwait(false);
        await store.DeleteAsync(userId, AdditionsKey, ct).ConfigureAwait(false);
    }

    /// <summary>The loved collection; a run reuses the one kept from an earlier run while a fresh page 1 shows it unchanged.</summary>
    private async Task<MusicPage> ReadLovedAsync(Guid userId, CancellationToken ct)
    {
        if (reuse is null) return await api.GetAllLovedAsync(userId, ct).ConfigureAwait(false);
        var account = await accounts.GetAsync(userId, ct).ConfigureAwait(false) ?? throw new NotConnectedException();
        var first = await api.GetPageAsync(userId, "user.getLovedTracks", 1, null, ct, fresh: true).ConfigureAwait(false);
        if (reuse.Reuse(userId, account.Username, first) is { } kept) return kept;
        var remote = await api.GetAllLovedAsync(userId, ct, first).ConfigureAwait(false);
        reuse.Keep(userId, account.Username, first, remote);
        return remote;
    }

    private (Dictionary<Guid, MusicTrack> Matched, HashSet<string> Unresolved) Resolve(Guid userId, IReadOnlyList<MusicTrack> tracks, CancellationToken ct)
    {
        var ids = reuse is null ? tracks.Select(track => library.Match(userId, track, ct).ItemId).ToArray()
            : reuse.Match(userId, tracks, track => library.Match(userId, track, ct).ItemId);
        var result = new Dictionary<Guid, MusicTrack>();
        var unresolved = new HashSet<string>(StringComparer.Ordinal);
        for (var index = 0; index < tracks.Count; index++)
        {
            if (ids[index] is { } id) result.TryAdd(id, tracks[index]);
            else unresolved.Add(MusicFeatureService.TrackKey(tracks[index]));
        }
        return (result, unresolved);
    }

    private async Task<IDisposable> EnterUserLockAsync(Guid userId, CancellationToken ct)
    {
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(ct);
        limit.CancelAfter(LockWait);
        try { return await locks.EnterAsync(userId, limit.Token).ConfigureAwait(false); }
        catch (OperationCanceledException) when (limit.IsCancellationRequested && !ct.IsCancellationRequested)
        {
            throw new InvalidOperationException("Favourites are being synchronized. Try again when it has finished.");
        }
    }

    private async Task<FavouriteState> ReadAsync(Guid id, CancellationToken ct) =>
        await store.ReadAsync<FavouriteState>(id, Key, ct).ConfigureAwait(false) ?? new(false, [], []);

    private static FavouriteReview Review(FavouriteState state) => new(state.Enabled, state.Pending, state.LastSync, state.Status);

    /// <summary>One line per finished run, with counts only. A run never unloves: removals wait for the listener's review.</summary>
    private void NoteFinished(Guid userId, FavouriteState state, List<FavouriteAddition> additions, bool complete, int unresolved)
    {
        var loved = additions.Count(a => a.Target == "lastfm");
        var favourited = additions.Count(a => a.Target == "jellyfin" && state.Observed.GetValueOrDefault(a.ItemId) is { Local: true });
        logger.LogInformation(
            "Favourite synchronization for user {User} finished {Scope}: {Loved} loved on Last.fm, {Favourited} set as server favourites, {Pending} removals awaiting review, {Unresolved} ambiguous tracks left unchanged.",
            LogName.Of(userId), complete ? "all tracks" : "200 tracks, more remain", loved, favourited, state.Pending.Count, unresolved);
    }

    private void NotePause(Guid userId, LovedReadGap? gap)
    {
        if (gap is null) return;
        if (gap.FirstPage is { } page)
        {
            logger.LogWarning(
                "Favourite synchronization for user {User} paused: Last.fm's loved tracks failed the {Check} check after {PagesRead} of {TotalPages} pages ({FirstTotal} tracks reported first, {LatestTotal} last, {ItemsRead} read, {DistinctItems} distinct); page 1 read again: {PositionsDiffering} of {Positions} positions differ, same tracks: {SameTracks}, {TiedDates} of its tracks share a loved date with another.",
                LogName.Of(userId), gap.Check, gap.PagesRead, gap.TotalPages, gap.FirstTotal, gap.LatestTotal, gap.ItemsRead, gap.DistinctItems,
                page.PositionsDiffering, page.Positions, page.SameTracks ? "yes" : "no", page.TiedDates);
            return;
        }
        logger.LogWarning(
            "Favourite synchronization for user {User} paused: Last.fm's loved tracks failed the {Check} check after {PagesRead} of {TotalPages} pages ({FirstTotal} tracks reported first, {LatestTotal} last, {ItemsRead} read, {DistinctItems} distinct).",
            LogName.Of(userId), gap.Check, gap.PagesRead, gap.TotalPages, gap.FirstTotal, gap.LatestTotal, gap.ItemsRead, gap.DistinctItems);
    }
}
