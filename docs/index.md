---
hide: [navigation, toc]
---

<div class="vx-hero" markdown>

<div class="vx-hero__intro" markdown>

# JellySin Last.fm

JellySin Last.fm connects your Jellyfin server to Last.fm. It sends what you
listen to and keeps favourites and loved tracks in step.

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

These steps are for version 0.6.1 and later. If your server still runs
Jellyfin 12.0 to 12.3, its catalog offers you 0.5.0, and
[Which version you get](get-started.md#which-version-you-get) names the
differences.

<div class="vx-steps" markdown>

1. **Add the repository** in the administrator dashboard on Jellyfin 12.4 or
   later using the Plugin Repository address above.

2. **Install and restart** by choosing **JellySin Last.fm** from the catalog,
   then restarting the Jellyfin server.

3. **Connect Last.fm** from the Last.fm row in Jellyfin user settings (or the
   plugin settings page as administrator) and allow access on Last.fm.

4. **Choose features** for your account, such as scrobbling, shared
   favourites, history import and private playlists.

</div>

## What it does

<div class="grid cards vx-backends" markdown>

- [Scrobbling](guide.md#scrobbling)

    Last.fm shows what is playing now and records what you really listened to.
    If Last.fm cannot be reached, plays wait on your server.

- [Favourites](guide.md#favourites)

    Bring loved tracks and Jellyfin favourites together. The first run only
    adds; you see later removals before they are applied.

- [Listening history and insights](guide.md#listening-history-and-insights)

    See recent plays, top charts and statistics. You can also import play
    counts and last-played dates after a preview.

- [Discovery](guide.md#discovery)

    Find similar music you already own, and Last.fm links for tracks, artists
    and albums you do not.

- [Playlists](guide.md#playlists)

    Build private Jellyfin playlists from loved tracks, charts, similar music
    or discovery, refreshed every day if you like.

- [Metadata](guide.md#metadata)

    Show artist biographies, album texts and release dates from Last.fm, with
    a link to the page they come from.

</div>

## How a play reaches Last.fm

Jellyfin tells the plugin what is playing, and playback never waits for the
plugin. Once you have listened long enough for the play to count, it is saved on
your server and sent to Last.fm. If that fails for now, it stays saved and is
sent again later.

<div class="vx-figure" markdown>

![Play flow from Jellyfin to Last.fm](assets/how-it-works.light.svg#only-light)
![Play flow from Jellyfin to Last.fm](assets/how-it-works.dark.svg#only-dark)

</div>

## The name

JellySin Last.fm is a project of the [JellySin](https://github.com/jellysin)
organisation. JellySin means Jellyfin plus sin, a little temptation for your
media server, and is pronounced JELLY-sin.

The plugin is in development; see [Status](status.md) for checks and known limits.
