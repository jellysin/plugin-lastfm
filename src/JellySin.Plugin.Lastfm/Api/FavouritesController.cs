using System.ComponentModel.DataAnnotations;
using JellySin.Plugin.Lastfm.Features;
using Microsoft.AspNetCore.Mvc;

namespace JellySin.Plugin.Lastfm.Api;

[Route("JellySin/Lastfm/Me/Favourites")]
public sealed class FavouritesController(FavouritesService favourites, FavouriteRuns runs) : PrivateController
{
    [HttpGet]
    public Task<FavouriteReviewView> Get(CancellationToken cancellationToken, [FromQuery, Range(1, 100)] int page = 1) =>
        ViewAsync(page, cancellationToken);

    [HttpPut]
    public async Task<FavouriteReviewView> Enable(ToggleRequest request, CancellationToken cancellationToken)
    {
        await runs.SetEnabledAsync(CallerId, request.Enabled, cancellationToken).ConfigureAwait(false);
        return await ViewAsync(1, cancellationToken).ConfigureAwait(false);
    }

    [HttpPost("Sync")]
    public async Task<FavouriteReviewView> Sync(CancellationToken cancellationToken)
    {
        await runs.SyncAsync(CallerId, cancellationToken).ConfigureAwait(false);
        return await ViewAsync(1, cancellationToken).ConfigureAwait(false);
    }

    [HttpPost("Review")]
    public async Task<FavouriteReviewView> Review(RemovalDecision request, CancellationToken cancellationToken)
    {
        await favourites.ReviewRemovalAsync(CallerId, request.ReviewId, request.Apply, cancellationToken).ConfigureAwait(false);
        return await ViewAsync(1, cancellationToken).ConfigureAwait(false);
    }

    // The flag is read before the review: a run that ends in between is still reported as running, never an old review as the finished one.
    private async Task<FavouriteReviewView> ViewAsync(int page, CancellationToken cancellationToken)
    {
        var running = runs.IsRunning(CallerId);
        return FavouriteReviewView.From(await favourites.GetReviewAsync(CallerId, cancellationToken).ConfigureAwait(false), page, running);
    }
}

public sealed record RemovalDecision(Guid ReviewId, bool Apply);

public sealed record FavouriteReviewView(bool Enabled, IReadOnlyList<FavouriteRemoval> Pending, DateTimeOffset? LastSync,
    string? Status, int Total, int Page, int Pages, bool Running)
{
    public static FavouriteReviewView From(FavouriteReview review, int page, bool running)
    {
        var pages = Math.Max(1, (review.Pending.Count + 199) / 200);
        page = Math.Clamp(page, 1, pages);
        return new(review.Enabled, review.Pending.Skip((page - 1) * 200).Take(200).ToArray(), review.LastSync,
            review.Status, review.Pending.Count, page, pages, running);
    }
}
