<!-- markdownlint-disable MD013 MD033 MD041 -->
# JellySin Last.fm

Send your Jellyfin plays to Last.fm and keep favourites in sync across both services.

[![Release](https://img.shields.io/github/v/release/jellysin/plugin-lastfm?style=for-the-badge&labelColor=111a35)](https://github.com/jellysin/plugin-lastfm/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/jellysin/plugin-lastfm/ci.yml?branch=main&event=push&style=for-the-badge&labelColor=111a35)](https://github.com/jellysin/plugin-lastfm/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-EUPL--1.2_·_CC--BY--SA--4.0-3b82f6?style=for-the-badge&labelColor=111a35)](LICENSE)

**[Install and connect](https://jellysin.github.io/plugin-lastfm/get-started/)** · [Check your first play](https://jellysin.github.io/plugin-lastfm/get-started/#first-check-that-a-play-arrives) · [Feature guide](https://jellysin.github.io/plugin-lastfm/guide/)

On **Jellyfin 12.4 or later**, follow the steps below for plugin 0.6.1 and later.
On **Jellyfin 12.0–12.3**, the catalog offers plugin 0.5.0. Follow the
[0.5.0 connection instructions](https://jellysin.github.io/plugin-lastfm/get-started/#which-version-you-get).
Each user signs in at `/JellySin/Lastfm/` on the server because this version has no Last.fm row in user settings.

If you already use another Last.fm plugin, [follow the migration guide](docs/migration.md) first.

<div align="center">
<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/readme-phone.png">
  <img src="docs/assets/readme.png" width="100%" alt="plugin-lastfm — your listening, kept and counted. A gramophone records each play as a tally in a book.">
</picture>
</div>

## Get started

<a id="installation-after-the-first-release"></a>

### Install from the JellySin catalog on Jellyfin 12.4 or later

1. In **Dashboard > Plugins > Manage Repositories**, choose **New Repository**
   and add the **JellySin Plugin Repository** with this address:

   ```text
   https://raw.githubusercontent.com/jellysin/repo/main/manifest.json
   ```

2. Open **Plugins > Available**, install **JellySin Last.fm** and restart Jellyfin.
3. As administrator, open the plugin's settings page and select **Connect Last.fm**
   to connect your own account. Release builds need no application key.
4. Every other user opens the Last.fm row of Jellyfin's user settings, selects
   **Connect Last.fm** and enables the features they want for their account.

Jellyfin 10.11 is unsupported. Users of the older
Last.fm plugin must remove it, restart Jellyfin and reconnect their accounts in
this plugin. The new GUID is `2034650d-a290-4a16-b195-89fb44cfb932`; old
credentials and XML settings are not silently copied. See
[migration](docs/migration.md).

### Removing the plugin

Removing the plugin in Jellyfin removes its program files only. Its data folder,
which holds the account state and the key ring, and its settings file stay on the
server, and Last.fm keeps each authorization until its user revokes it there.
[Stored data](docs/operations.md#stored-data) names the places and what a check showed.

## Why JellySin Last.fm

### Music features

- Now-playing updates and scrobbles based on observed listening, with a bounded
  durable delivery queue and visible retry/reconnect state.
- Last.fm loved tracks and Jellyfin favourites, with additive initial reconciliation
  and an explicit review before propagating removals.
- Recent history, top tracks/artists/albums and listening statistics; an optional
  previewed import raises local aggregate play counts and last-played dates.
- Discovery of playable music already in your library and off-library tracks,
  artists and albums linked to Last.fm.
- Private Jellyfin playlists from loved tracks, charts, similarity and discovery,
  with saved recipes and optional daily refresh.
- Metadata providers for artist biographies, album wikis and album release dates,
  with HTML stripped to plain text and a link back to the Last.fm page.
- External links to Last.fm artist and album pages built from library names on page
  render without network calls.

The user page opens from the Last.fm row of Jellyfin's user settings using the
web client session. Select **Connect Last.fm**: the browser opens Last.fm, you allow access there,
and it returns connected. Each Jellyfin user manages their own
account. Last.fm passwords and session keys are never entered into the dashboard.

## Architecture at a glance

### Jellyfin versions and clients

The plugin is compiled against Jellyfin 12.4.0 and supports Jellyfin 12.4 and
later; Jellyfin 12.0 to 12.3 servers are no longer supported. Every change is
checked on Jellyfin 12.4; [release readiness](docs/release-readiness.md) names
what each check covers.

Scrobbling reads the playback reports the server receives, whichever client sends
them; a client that reports no playback to the server produces no listen. Some
clients report only when a track starts and when it stops. For such a session the
server's own once-a-second position updates count as listening time, up to the
position the client's stop reports, and only once that stop arrives. Plays a client
made offline and reports later only as a last-played date are not scrobbled
([#129](https://github.com/jellysin/plugin-lastfm/issues/129)). The checks
send these reports through the server's API. The account dashboard is a web page of
the server and was checked in a Chromium browser and in Jellyfin's web interface;
Jellyfin's TV, mobile and desktop clients were not checked.

### Boundaries

Generated playlists contain items the user can access in Jellyfin. External
discovery links do not stream or download unavailable music. The plugin does not
use Last.fm's deprecated radio or playlist APIs and does not download artwork.
Its dashboard is a separate authenticated page; custom controls do not
automatically appear in every Jellyfin TV or mobile client.

History import updates Jellyfin's aggregate play count and last-played fields,
without fabricating native chronological play events. It retains the higher count
and later verified date; a later deliberate Jellyfin reset remains possible.
Unmatched and ambiguous tracks remain for review. Last.fm offers no idempotency key for scrobbles, so an accepted request
whose reply is lost cannot be guaranteed exactly once.

## Guides and reference

Detailed documentation covers architecture, integration points, operations, and benchmarks:

- [Architecture and design](docs/architecture.md)
- [Where each function lives in Jellyfin](docs/jellyfin-integration.md)
- [Last.fm API research and integration boundaries](docs/lastfm-api.md)
- [Account privacy and operations](docs/operations.md)
- [Release readiness and test matrix](docs/release-readiness.md)
- [Migration from older plugins](docs/migration.md)
- [Benchmark documentation](benchmarks/README.md)

## Contribute

Build and validation instructions are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap and releases

- [Releases and downloads](https://github.com/jellysin/plugin-lastfm/releases)
- [Changelog](CHANGELOG.md)
- Planned work is listed in the repository's [milestones](https://github.com/jellysin/plugin-lastfm/milestones).

## Upstream and licence

The desktop and mobile illustrations come from [Lineamentum](https://github.com/plurano/lineamentum/blob/bca66120e008c6f4f83f6c74a0fbf8b6a6c73005/tools/look/projects/plugin-lastfm.py) and are licensed under [EUPL-1.2](LICENSES/EUPL-1.2.txt).

[JellySin](https://github.com/jellysin) combines Jellyfin and sin, a little
temptation for your media server. Say it JELLY-sin. The plugin connects
[Jellyfin](https://jellyfin.org/) to the [Last.fm API](https://www.last.fm/api).

Code is licensed under EUPL-1.2 and documentation under CC-BY-SA-4.0, as [REUSE.toml](REUSE.toml) records file by file; Last.fm data and third-party dependencies retain their own terms. Full licence texts live in [`LICENSE`](LICENSE) and under [`LICENSES/`](LICENSES/).

## Project status

[![CodeQL](https://github.com/jellysin/plugin-lastfm/actions/workflows/codeql.yml/badge.svg?branch=main&event=push)](https://github.com/jellysin/plugin-lastfm/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://img.shields.io/badge/OpenSSF-Scorecard-06b6d4?style=for-the-badge&labelColor=111a35)](https://scorecard.dev/viewer/?uri=github.com/jellysin/plugin-lastfm)
[![Codacy](https://app.codacy.com/project/badge/Grade/0fb5f6413ce34af6984aecaac7ace613)](https://app.codacy.com/gh/jellysin/plugin-lastfm/dashboard)
[![CodeRabbit](https://img.shields.io/badge/Reviews-CodeRabbit-8b5cf6?style=for-the-badge&logo=coderabbit&logoColor=white&labelColor=111a35)](https://coderabbit.ai)
[![HISS-21](https://img.shields.io/badge/Standards-HISS--21-06b6d4?style=for-the-badge&labelColor=111a35)](AGENTS.md)
[![Conventional Commits](https://img.shields.io/badge/Commits-Conventional-8b5cf6?style=for-the-badge&logo=conventionalcommits&logoColor=white&labelColor=111a35)](CONTRIBUTING.md)
[![Discord](https://img.shields.io/badge/Discord-join-3b82f6?style=for-the-badge&labelColor=111a35&logo=discord&logoColor=white)](https://discord.gg/xrNmh56vb7)

## Standards & Governance

<!-- praetor:readme-governance:start -->
Praetor manages this repository's declared governance policy. This managed
block records adoption state; it is not a verification certificate.

**Verification**: `make verify-all` runs the repository's configured
verification cascade.

**HISS Audit**: `praetorctl audit` enforces policy, generated-surface
integrity, and the debt ratchet.

**Context Sync**: `praetorctl compile-context --verify` verifies every
generated agent context against `AGENTS.md`.

**Debt Baseline**: `.standards-baseline.json` anchors the debt ratchet at
0 recorded infractions; audit forbids growth.
<!-- praetor:readme-governance:end -->
