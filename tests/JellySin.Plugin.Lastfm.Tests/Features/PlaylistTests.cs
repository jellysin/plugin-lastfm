using JellySin.Plugin.Lastfm.Features;
using MediaBrowser.Controller.Entities;
using MediaBrowser.Controller.Library;
using MediaBrowser.Controller.Playlists;
using MediaBrowser.Model.Playlists;
using Moq;

namespace JellySin.Plugin.Lastfm.Tests.Features;

public sealed class PlaylistTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    [Fact]
    public async Task CancellingBrokenPendingWorkPreservesNativePlaylistAndAllowsNewGeneration()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var local = f.AddLocal("Disappearing");
        f.Top.Add(local.Track);
        var host = new PlaylistHost(f) { FailUpdate = true };
        await Assert.ThrowsAsync<IOException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Broken", PlaylistSource.Top), Ct));
        var pending = (await host.Service.GetPendingOperationAsync(f.Core.UserId, Ct))!;
        f.Library.Items.Remove(local.Id);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => host.Service.RefreshDueAsync(f.Core.UserId, Ct));
        Assert.Contains("unavailable", (await host.Service.GetPendingOperationAsync(f.Core.UserId, Ct))!.Status!, StringComparison.Ordinal);
        await Assert.ThrowsAsync<InvalidOperationException>(() => host.Service.CancelPendingAsync(f.Core.UserId, Guid.NewGuid(), Ct));
        await host.Service.CancelPendingAsync(f.Core.UserId, pending.OperationId, Ct);
        Assert.Null(await host.Service.GetPendingOperationAsync(f.Core.UserId, Ct));
        Assert.Single(host.ItemUpdates);
        Assert.Single(host.Creations);
        f.Library.Items[local.Id] = local;
        host.FailUpdate = false;
        await host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Replacement", PlaylistSource.Top), Ct);
        Assert.Equal(2, host.ItemUpdates.Count);
    }

    [Fact]
    public async Task DurableCancellationRecoveryPausesDailyRefreshWithoutReplayingTheHostWrite()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var local = f.AddLocal("Daily");
        f.Top.Add(local.Track);
        var host = new PlaylistHost(f);
        var recipe = await host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Daily", PlaylistSource.Top, DailyRefresh: true), Ct);
        f.Core.Clock.Advance(TimeSpan.FromSeconds(86401));
        await f.Core.Store.WriteAsync(f.Core.UserId, "feature-playlist-operation",
            new PlaylistOperation(recipe, [Guid.NewGuid()], recipe.PlaylistId, Guid.NewGuid(), Cancelled: true), Ct);
        await host.Service.RefreshDueAsync(f.Core.UserId, Ct);
        Assert.Null(await host.Service.GetPendingOperationAsync(f.Core.UserId, Ct));
        Assert.False(Assert.Single(await host.Service.GetRecipesAsync(f.Core.UserId, Ct)).DailyRefresh);
        Assert.Single(host.ItemUpdates);
    }

    [Fact]
    public async Task StopManagingCanRemoveAPoisonedRecipeWithoutRetryingOwnershipFailure()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        f.Top.Add(f.AddLocal("Transferred").Track);
        var host = new PlaylistHost(f);
        var recipe = await host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Transferred", PlaylistSource.Top), Ct);
        host.Playlist.OwnerUserId = Guid.NewGuid();
        await Assert.ThrowsAsync<UnauthorizedAccessException>(() => host.Service.GenerateAsync(f.Core.UserId, recipe, Ct));
        await host.Service.DeleteRecipeAsync(f.Core.UserId, recipe.Id, Ct);
        Assert.Empty(await host.Service.GetRecipesAsync(f.Core.UserId, Ct));
        Assert.Null(await host.Service.GetPendingOperationAsync(f.Core.UserId, Ct));
        Assert.Single(host.ItemUpdates);
    }

    [Fact]
    public async Task NewPlaylistIsPrivateAndRepeatedCreationReusesItsOwnedRecipe()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var local = f.AddLocal("Playlist track");
        f.Top.Add(local.Track);
        var host = new PlaylistHost(f);
        var recipe = new PlaylistRecipe(Guid.Empty, "My month", PlaylistSource.Top);
        var result = await host.Service.GenerateAsync(f.Core.UserId, recipe, Ct);
        Assert.Equal(host.Playlist.Id, result.PlaylistId);
        Assert.False(host.Creations[0].Public);
        Assert.Equal(f.Core.UserId, host.Creations[0].UserId);
        Assert.Equal([local.Id], host.ItemUpdates[0].Ids);
        var retried = await host.Service.GenerateAsync(f.Core.UserId, recipe, Ct);
        Assert.Equal(result.Id, retried.Id);
        Assert.Single(host.Creations);
    }

    [Fact]
    public async Task NameIsSetAloneBeforeTheItemsAndCreationAddsNoItems()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var local = f.AddLocal("Ordered");
        f.Top.Add(local.Track);
        var host = new PlaylistHost(f);
        var created = await host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "First name", PlaylistSource.Top), Ct);
        Assert.Empty(Assert.Single(host.Creations).ItemIdList);
        Assert.Collection(host.Updates,
            rename => { Assert.Equal("First name", rename.Name); Assert.Null(rename.Ids); },
            items => { Assert.Null(items.Name); Assert.Equal([local.Id], items.Ids); });
        await host.Service.GenerateAsync(f.Core.UserId, created, Ct);
        Assert.Null(host.Updates[2].Name);
        Assert.Equal(3, host.Updates.Count);
        await host.Service.GenerateAsync(f.Core.UserId, created with { Name = "Second name" }, Ct);
        Assert.Equal(["Second name", null], host.Updates.Skip(3).Select(u => u.Name));
        Assert.Single(host.Creations);
    }

    [Fact]
    public async Task CancellationDuringTheRenameStartsNoItemWrite()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        f.Top.Add(f.AddLocal("Not written").Track);
        using var cancel = new CancellationTokenSource();
        var host = new PlaylistHost(f) { OnUpdate = request => { if (request.Ids is null) cancel.Cancel(); } };
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Cancelled", PlaylistSource.Top), cancel.Token));
        Assert.Single(host.Updates);
        Assert.Empty(host.ItemUpdates);
    }

    [Fact]
    public async Task InterruptedRenameIsRepeatedOnRetryBeforeTheItemsWithoutASecondPlaylist()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var local = f.AddLocal("Renamed later");
        f.Top.Add(local.Track);
        var host = new PlaylistHost(f) { FailRename = true };
        await Assert.ThrowsAsync<IOException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Kept name", PlaylistSource.Top), Ct));
        Assert.Empty(host.ItemUpdates);
        host.Playlist.Name = "JellySin interrupted";
        host.FailRename = false;
        await host.Service.RefreshDueAsync(f.Core.UserId, Ct);
        Assert.Single(host.Creations);
        Assert.Equal(["Kept name", "Kept name", null], host.Updates.Select(u => u.Name));
        Assert.Equal([local.Id], Assert.Single(host.ItemUpdates).Ids);
        Assert.Equal("Kept name", host.Playlist.Name);
    }

    [Fact]
    public async Task InterruptedUpdateRecoversTheCompleteDesiredListBeforeAcceptingNewWork()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        f.Top.Add(f.AddLocal("Recover").Track);
        var host = new PlaylistHost(f) { FailUpdate = true };
        await Assert.ThrowsAsync<IOException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Recover", PlaylistSource.Top), Ct));
        var pending = await f.Core.Store.ReadAsync<PlaylistOperation>(f.Core.UserId, "feature-playlist-operation", Ct);
        Assert.NotNull(pending);
        Assert.Single((await host.Service.GetRecipesAsync(f.Core.UserId, Ct)));
        host.FailUpdate = false;
        await host.Service.RefreshDueAsync(f.Core.UserId, Ct);
        Assert.Null(await f.Core.Store.ReadAsync<PlaylistOperation>(f.Core.UserId, "feature-playlist-operation", Ct));
        Assert.Single(host.Creations);
        Assert.Equal(host.ItemUpdates[0].Ids, host.ItemUpdates[1].Ids);
        Assert.NotNull(Assert.Single(await host.Service.GetRecipesAsync(f.Core.UserId, Ct)).UpdatedAt);
    }

    [Fact]
    public async Task CallerCannotChooseAnExistingPlaylistAndOwnershipIsRechecked()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        f.Top.Add(f.AddLocal("Owned").Track);
        var host = new PlaylistHost(f);
        var attempted = new PlaylistRecipe(Guid.Empty, "Owned", PlaylistSource.Top, PlaylistId: Guid.NewGuid());
        var result = await host.Service.GenerateAsync(f.Core.UserId, attempted, Ct);
        Assert.Equal(host.Playlist.Id, result.PlaylistId);
        host.Playlist.OwnerUserId = Guid.NewGuid();
        await Assert.ThrowsAsync<UnauthorizedAccessException>(() => host.Service.GenerateAsync(f.Core.UserId, result, Ct));
        Assert.Single(host.ItemUpdates);
    }

    [Fact]
    public async Task EmptyResolutionAndForeignRecipeIdsCannotChangeTheHost()
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var host = new PlaylistHost(f);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.NewGuid(), "Foreign", PlaylistSource.Top), Ct));
        await Assert.ThrowsAsync<InvalidOperationException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Empty", PlaylistSource.Top), Ct));
        Assert.Empty(host.Creations);
        Assert.Empty(host.ItemUpdates);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(201)]
    public async Task InvalidRecipeLimitsFailBeforeRemoteOrHostWork(int limit)
    {
        using var f = new FeatureFixture();
        await f.InitializeAsync();
        var host = new PlaylistHost(f);
        await Assert.ThrowsAsync<ArgumentException>(() => host.Service.GenerateAsync(f.Core.UserId, new(Guid.Empty, "Limit", PlaylistSource.Top, Limit: limit), Ct));
        Assert.Empty(f.Core.Client.Calls);
        Assert.Empty(host.Creations);
    }

    private sealed class PlaylistHost
    {
        public PlaylistService Service { get; }
        public Playlist Playlist { get; }
        public List<PlaylistCreationRequest> Creations { get; } = [];
        public List<PlaylistUpdateRequest> Updates { get; } = [];
        public List<PlaylistUpdateRequest> ItemUpdates => [.. Updates.Where(u => u.Ids is not null)];
        // Fails the host's clear-then-add item write; FailRename fails a name-only update.
        public bool FailUpdate { get; set; }
        public bool FailRename { get; set; }
        public Action<PlaylistUpdateRequest>? OnUpdate { get; set; }

        public PlaylistHost(FeatureFixture f)
        {
            Playlist = new Playlist { Id = Guid.NewGuid(), OwnerUserId = f.Core.UserId, Name = "Generated", Path = "" };
            var library = new Mock<ILibraryManager>(MockBehavior.Strict);
            library.Setup(l => l.GetItemList(It.IsAny<InternalItemsQuery>())).Returns(Array.Empty<BaseItem>());
            library.Setup(l => l.GetItemById<Playlist>(Playlist.Id, f.Core.UserId)).Returns(Playlist);
            var manager = new Mock<IPlaylistManager>(MockBehavior.Strict);
            manager.Setup(m => m.CreatePlaylist(It.IsAny<PlaylistCreationRequest>())).Returns<PlaylistCreationRequest>(request =>
            { Creations.Add(request); return Task.FromResult(new PlaylistCreationResult(Playlist.Id.ToString())); });
            manager.Setup(m => m.UpdatePlaylist(It.IsAny<PlaylistUpdateRequest>())).Returns<PlaylistUpdateRequest>(request =>
            {
                Updates.Add(request);
                OnUpdate?.Invoke(request);
                if (request.Name is not null) Playlist.Name = request.Name;
                var fail = request.Ids is null ? FailRename : FailUpdate;
                return fail ? Task.FromException(new IOException("interrupted")) : Task.CompletedTask;
            });
            var discovery = new DiscoveryService(f.Api, f.Library, Mock.Of<IDiscoveryLibrary>(), f.Core.Accounts);
            Service = new(f.Api, discovery, f.Library, library.Object, manager.Object, f.Core.Store, f.Locks, f.Core.Clock, f.Core.Accounts);
        }
    }
}
