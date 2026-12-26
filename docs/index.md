---
hide: [navigation, toc]
---

<div class="vx-hero" markdown>

<div class="vx-hero__intro" markdown>

# JellySin Last.fm

Last.fm music integration for people who run their own Jellyfin 12 server.
It adds scrobbling, favourites, listening insights, discovery and playlists.

[Get started](get-started.md){ .md-button .md-button--primary }
[Feature guide](guide.md){ .md-button }

</div>

<div class="vx-hero__command" markdown>

Plugin repository address

```text
https://raw.githubusercontent.com/jellysin/repo/main/manifest.json
```

</div>

</div>

## Start here

These steps are for version 0.6.0 and later. The catalog may still offer 0.5.0;
[Which version you get](get-started.md#which-version-you-get) names the
differences.

<div class="vx-steps" markdown>

1. **Add the repository** in the administrator dashboard on Jellyfin 12.4 or
   later using the Plugin Repository address above.

2. **Install and restart** by choosing **JellySin Last.fm** from the catalog,
   then restarting the Jellyfin server.

3. **Connect Last.fm** from the Last.fm row in Jellyfin user settings (or the
   plugin settings page as administrator) and allow access on Last.fm.

4. **Choose features** for your account, including scrobbling, favourite
   reconciliation, history import and private playlists.

</div>

## What it does

<div class="grid cards vx-backends" markdown>

- [Scrobbling](guide.md#scrobbling)

    Send now-playing updates and scrobbles from observed listening through a
    bounded durable queue with visible retry state.

- [Favourites](guide.md#favourites)

    Reconcile Last.fm loved tracks and Jellyfin favourites with an additive
    first merge and explicit review before removals.

- [Listening history and insights](guide.md#listening-history-and-insights)

    Browse recent listens, top charts and overview statistics, or preview an
    optional import of aggregate play counts and dates.

- [Discovery](guide.md#discovery)

    Find similar music already playable in your Jellyfin library alongside
    Last.fm links for tracks, artists and albums you do not have locally.

- [Playlists](guide.md#playlists)

    Build private Jellyfin playlists from loved tracks, charts, similarity or
    discovery with saved recipes and optional daily refresh.

- [Metadata](guide.md#metadata)

    Fetch plain-text artist biographies, album wikis and release dates into
    Jellyfin, and show Last.fm links on artist and album pages.

</div>

## How a play reaches Last.fm

Playback callbacks record bounded observations in memory without blocking media
playback. Once actual listening passes the track threshold, the play enters a
bounded durable queue on disk and goes to Last.fm, where temporary failures
stay queued for retry.

<div class="vx-figure" markdown>

![Play flow from Jellyfin to Last.fm](assets/how-it-works.light.svg#only-light)
![Play flow from Jellyfin to Last.fm](assets/how-it-works.dark.svg#only-dark)

</div>

## The name

JellySin Last.fm is a project of the [JellySin](https://github.com/jellysin)
organisation. JellySin means Jellyfin plus sin, a little temptation for your
media server, and is pronounced JELLY-sin.

The plugin is in development; see [Status](status.md) for checks and known limits.
