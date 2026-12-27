# Status

JellySin Last.fm is in active development. It is a fresh implementation built
for Jellyfin 12 and .NET 10 with its own plugin GUID
(`2034650d-a290-4a16-b195-89fb44cfb932`), separate from older Jellyfin 10.11
and Emby plugins. Published packages, checksums and release notes are listed on
the [releases page](https://github.com/jellysin/plugin-lastfm/releases).

## What is checked and on which Jellyfin versions

!!! note "This page describes version 0.6.1 and later"

    For version 0.5.0, see [Which version you get](get-started.md#which-version-you-get).

The plugin compiles against Jellyfin 12.4.0 and supports Jellyfin 12.4 and
later. Jellyfin 10.11 and Jellyfin 12.0 to 12.3 servers are unsupported.

### Checked on every change (Jellyfin 12.4)

Jellyfin 12.4 is both the oldest supported and the newest release the checks run
on today. When a newer Jellyfin 12 is added, the oldest and the newest are both
checked.

- **Server checks**: CI boots a real Jellyfin 12.4 server against a local Last.fm
  stand-in. It checks account isolation, load and restart, the **Last.fm** row in
  the user settings, history writes, the recovery of an interrupted playlist
  write, the listener flows in the plugin pages, the browser sign-in behind a
  proxy that ends TLS, and search and playback load with a 10,000-track library.
- **Installing, updating and removing**: a catalog installation over a canary
  build, and what remains after the plugin is removed. An account connected on
  the previous plugin release stays connected after the plugin is updated, and
  after the server configuration is restored from a copy. Upgrading the Jellyfin
  server itself is not covered until a newer release is added.
- **Browser and unit suites**: Browser scenarios in Chromium and client unit
  tests verify root and reverse-proxy base paths, mismatched-address sign-in
  refusals, disconnect and removal review confirmations, accessibility (`axe`),
  keyboard navigation and bundle budgets. Unit and security tests cover user
  isolation, Data Protection session storage, outbox bounds and retry rules,
  conservative library matching, storage limits and metadata sanitization.
- **Benchmark**: playback callbacks stay within latency and allocation budgets
  with 256 linked accounts.
- **Repeatable build**: CI builds the package from two independent checkouts and
  requires identical bytes.

### Checked on every release

The release workflow signs the package with cosign and publishes build
provenance and a list of its dependencies (SBOM) with it. Signature files are
attached from version 0.6.1 on; older versions carry provenance and the list of
dependencies only. See
[Release readiness](release-readiness.md).

### Historical live Last.fm and earlier Jellyfin 12 observations

- Before the supported floor moved to Jellyfin 12.4, live checks with the
  registered project Last.fm application verified browser authorization, live
  history, charts, discovery and one explicitly authorized test scrobble on
  Jellyfin 12.0.0 (2026-09-08).
- On Jellyfin 12.2.0, a live Last.fm browser sign-in succeeded behind a
  TLS-terminating reverse proxy to a private network address (2026-10-11), and
  a canary build repeated the live browser grant and one live scrobble
  (2026-10-12). Library matching, parental-limit playlist visibility and
  10,000-track load runs were also recorded across Jellyfin 12.0.0, 12.1.0 and
  12.2.0.

Full test matrices and recorded evidence are in
[Release readiness](release-readiness.md) and
[Acceptance criteria](acceptance.md).

## What was not checked

- **Native Jellyfin TV, mobile, desktop and third-party apps**: The user
  dashboard was checked in a Chromium browser and inside Jellyfin's hosted web
  interface. Native TV, mobile, desktop and third-party clients were not
  checked.
- **Last.fm's exact age cutoff for delayed scrobbles**: Last.fm documents
  ignore code 3 (timestamp too old) and code 4 (timestamp too new) without
  publishing an age window, and that window has not been measured against a
  live Last.fm account. The 7-day age warning under **Delivery status**
  is the plugin's own threshold.
- **Read-only canary folders**: Installing a Plugin Repository release over a
  manual canary folder was checked when Jellyfin can write to the canary
  folder; a canary in a folder the server process cannot write was not checked
  (remove such a folder by hand while Jellyfin is stopped).
- **Separate written confirmation from Last.fm**: Account sign-in uses a
  registered Last.fm application and documented API calls. Storage bounds,
  attribution links and omitting all Last.fm images (clause 5.1.8) follow the
  project's own reading of the Last.fm API terms; the optional clarification
  draft was not sent, and no separate written approval from Last.fm exists.

## Known limits

- **Requires the hosted web client for user pages**: Listeners reach the
  Last.fm page from `#/mypreferencesmenu` in the Jellyfin web client hosted by
  the server. Servers that do not host the web client and native apps that do
  not embed it show no Last.fm user menu entry, although scrobbling and
  administrator settings still function.
- **No scrobbling of offline client plays**: Plays completed offline and
  reported later only as an updated play count or last-played date carry no
  original start timestamp in Jellyfin 12 plugin events and are not scrobbled;
  see [Offline plays](offline-scrobbles.md).
- **No exactly-once scrobble guarantee across network drops**: Last.fm offers
  no request idempotency key, so retrying a batch whose reply was lost in
  transit can duplicate an accepted listen.
- **Aggregate history import only**: Play-count import updates Jellyfin's
  aggregate count and last-played date without creating chronological play
  history events, and leaves unmatched or ambiguous tracks for review.
- **Local library boundaries and no Last.fm artwork or streaming**: Generated
  playlists (1 to 200 items) and playable discovery results contain only local
  Jellyfin items the user can access. Off-library discovery links open Last.fm
  without streaming or downloading missing audio. Last.fm's deprecated radio
  and playlist APIs are unused, and no Last.fm images or artwork are fetched;
  see [Last.fm API boundaries](lastfm-api.md).
- **Single-server local disk state**: State and protection keys live on local
  disk under `jellysin-lastfm/` in Jellyfin's data directory (80 MB aggregate
  state budget, 8 MB per document) with no multi-node cluster sharing, and stay
  on disk when the plugin is uninstalled until removed while Jellyfin is
  stopped; see [Accounts, privacy and recovery](operations.md#stored-data).

## Planned work and releases

- Planned work and open targets are tracked in the repository
  [milestones](https://github.com/jellysin/plugin-lastfm/milestones).
- Published plugin builds, release notes, checksums and provenance artifacts
  are on the [releases page](https://github.com/jellysin/plugin-lastfm/releases),
  with change history in the
  [changelog](https://github.com/jellysin/plugin-lastfm/blob/main/CHANGELOG.md).
