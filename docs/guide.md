# Feature guide

JellySin Last.fm runs inside Jellyfin 12 without separate servers or sign-ins.
Each listener opens their personal controls from **User settings > Last.fm**,
while administrators manage server-wide rules under **Dashboard > Plugins >
JellySin Last.fm**.

!!! note "This page describes version 0.6.1 and later"

    For version 0.5.0, see [Which version you get](get-started.md#which-version-you-get).

## Scrobbling

### What scrobbling does

- Sends now-playing updates when playback starts and scrobbles completed plays
  from actual observed listening time. Pauses and seeks do not count.
- Stores eligible plays with their original UTC start time in a bounded durable
  outbox on disk that survives restarts, submitting batches of at most 50 plays
  as soon as they are saved.
- Includes artist, title and duration, plus album, MusicBrainz track ID and
  album artist (when different from the track artist) when present.
- Lets administrators choose which media types count (music tracks by default;
  audiobook chapters and music videos optional), set a stricter scrobble
  threshold (50 to 100 percent of the track, 240 to 7200 seconds maximum wait,
  30 to 600 seconds minimum length), restrict libraries, require a valid
  MusicBrainz recording ID, send all credited artists (`A, B & C`, up to 16
  artists or 1024 characters), strip trailing featured credits, add up to 64
  whole-field block rules (genre, artist, title or official rating), and add up
  to 64 ordered metadata cleanup rules.
- Lets each user exclude specific libraries, signed-in playback devices (newest
  first, up to 64 of their own devices) and media types, inspect **Delivery
  status** with a warning once a held play reaches 7 days, trigger retries, and
  opt into a local **Scrobble log** (capped at 10,000 delivered entries per
  user, downloadable as JSON or RFC 4180 CSV; turning it off deletes the file).

### Where to find scrobbling

- Listener controls, exclusions, **Delivery status** and **Scrobble log**:
  **User settings > Last.fm > Connection**.
- Server-wide media types, thresholds, library rules, block rules and cleanup
  rules: **Dashboard > Plugins > JellySin Last.fm**.
- Automatic retry runner: **Dashboard > Scheduled Tasks > Retry Last.fm
  scrobble delivery** (runs at server start and every minute by default).

### What scrobbling needs

- A connected Last.fm account with scrobbling enabled.
- A usable server Last.fm application (included in release builds).
- Playback reported to Jellyfin on a track longer than the minimum length set
  by the administrator, 30 seconds unless changed, heard for at least half the
  track or four minutes (or a stricter listening threshold). For clients that
  report only start and stop events, server once-a-second position ticks count
  up to the stop position once the stop report arrives.

### Limits of scrobbling

- Clients that send no playback events to Jellyfin produce no listens. Plays
  made offline and reported later only as a play count or last-played date
  carry no start time and are not scrobbled; see
  [Offline plays](offline-scrobbles.md).
- Failed now-playing updates are discarded rather than retried because they
  describe the present moment.
- A play running while its user reconnects to Last.fm is dropped; the next
  track counts as usual.
- Users can add exclusions of their own, never turn on a library or media type
  an administrator turned off.
- Last.fm ignore code 4 (timestamp too new) and code 5 (daily scrobble limit
  exceeded) hold later plays for that user so order is preserved. Code 4
  retries automatically with backoff up to an hour; code 5 waits until the user
  selects **Retry retained submissions** under **Delivery status**.
- If disk storage fails while Jellyfin runs, a bounded in-memory recovery
  buffer retries saving, which cannot survive a process crash or continued disk
  failure.
- Last.fm provides no scrobble idempotency key. If Last.fm accepts a batch and
  the reply is lost, retrying can duplicate a listen.

## Favourites

### What favourites do

- Synchronizes Last.fm loved tracks and Jellyfin favourites for opted-in users.
- Starts with an additive merge that adds missing items to each side without
  deleting items missing from the other side.
- Matches tracks conservatively against accessible Jellyfin music libraries,
  preferring MusicBrainz track IDs before name matching.
- Turns detected removals into review proposals and rechecks both library
  identity and Last.fm state before applying any confirmed removal.
- Processes up to 200 tracks in ID order per run (plus up to 200 tracks whose
  love or favourite state changed after the first full pass), reuses unchanged
  loved-track snapshots and matches in memory, and triggers a non-blocking run
  after every Jellyfin library scan.

### Where to find favourites

- Opt-in toggle, manual **Sync now** and removal review: **User settings >
  Last.fm > Favourites**.
- Periodic background reconciliation: **Dashboard > Scheduled Tasks > Reconcile
  Last.fm favourites** (runs at server start and every 5 minutes by default)
  and automatically after library scans.

### What favourites need

- A connected Last.fm account with favourite synchronization enabled.
- Accessible matching tracks in Jellyfin music libraries.

### Limits of favourites

- Large collections take several 200-track runs to finish their first pass.
- One account can hold at most 10,000 Jellyfin favourites and 10,000 Last.fm
  loved tracks. Above either number every run stops and nothing is reconciled.
- Ambiguous tracks with multiple local candidates are left unchanged rather
  than guessed.
- Background and manual sync runs never unlove a track on Last.fm or clear a
  Jellyfin favourite; removals happen only when confirmed on the review page.
- Reconciliation pauses for that run if Last.fm's paginated loved-track list
  changes during the read, returns an empty intermediate page or mismatches its
  reported total.
- In-memory snapshot and match reuse lasts at most 24 hours for up to 8 users
  and 10,000 tracks per user, and is cleared on server restart.

## Listening history and insights

### What listening history and insights do

- Shows your recent Last.fm listens, listening overview statistics, and top
  tracks, top artists and top albums for Last.fm's supported chart periods.
- Offers an optional, resumable **Import play counts** preview that compares
  your Last.fm listening history with accessible Jellyfin library tracks.
- When confirmed, raises a track's Jellyfin play count to the higher of the
  local count and Last.fm's aggregate count, and advances its last-played date
  when a verified remote listening date is newer.
- Coordinates writes with Jellyfin's native user-data service so an older
  in-flight playback snapshot does not overwrite imported counts, while still
  allowing a deliberate later reset in Jellyfin.

### Where to find listening history and insights

- Overview statistics and top charts: **User settings > Last.fm > Your
  listening**.
- Recent listening history and **Import play counts**: **User settings >
  Last.fm > History**.

### What listening history and insights need

- A connected Last.fm account.
- For play-count import: accessible matching tracks in Jellyfin, completion of
  the two-stage preview (aggregate counts, then verified listening dates), and
  explicit confirmation before the preview expires.

### Limits of listening history and insights

- Top charts cover Last.fm's fixed supported periods only, not custom date
  ranges or Last.fm Pro reports.
- History import updates Jellyfin's aggregate play count and last-played date
  only. It does not sum local and remote counts, and it does not fabricate
  chronological play events in Jellyfin.
- An import covers at most 100,000 different tracks from the Last.fm history; a
  larger history stops with a message.
- Confirmed imports apply in saved chunks of up to 200 tracks. Expired previews
  must be refreshed before applying.
- Unmatched and ambiguous tracks are listed separately for review and left
  unchanged.

## Discovery

### What discovery does

- Uses Last.fm track and artist similarity to surface music related to your
  listening or chosen library seeds.
- Separates tracks you can play right away from your Jellyfin library from
  off-library tracks, artists and albums linked to their Last.fm pages.
- Lets you search accessible items in your Jellyfin library to pick a starting
  seed.

### Where to find discovery

- **User settings > Last.fm > Discover**.

### What discovery needs

- A connected Last.fm account.
- Access to at least one Jellyfin music library for playable local matches and
  library seed search.

### Limits of discovery

- Playable results include only Jellyfin items the signed-in user is allowed to
  access.
- Off-library suggestions link to Last.fm and do not stream or download missing
  audio.
- Last.fm's public API has no supported personalized recommendation endpoint
  and its radio API is deprecated, so suggestions come from track and artist
  similarity.
- Jellyfin's built-in similar-item rows on native library pages are unchanged;
  discovery lives in the Last.fm user page and generated playlists.

## Playlists

### What playlists do

- Generates private Jellyfin playlists owned by the requesting user from saved
  recipes: loved tracks, top tracks, similarity or discovery.
- Supports 1 to 200 tracks per playlist and optional daily refresh.
- Supports optional rotation on similarity and discovery recipes with a 1 to 90
  day retention window, preferring fresh candidates on daily refreshes and
  filling from the oldest previously used tracks when fewer candidates remain.
- Resolves full playlist membership before writing and records pending updates
  on disk so interrupted writes recover automatically on server restart.

### Where to find playlists

- Recipe creation, management and interrupted-update review: **User settings >
  Last.fm > Playlists**.
- Generated playlists: your Jellyfin Playlists views, visible to the owning
  user.
- Scheduled refresh and restart recovery: **Dashboard > Scheduled Tasks >
  Refresh Last.fm playlists** (runs at server start and every 5 minutes by
  default).

### What playlists need

- A connected Last.fm account.
- Accessible matching tracks in your Jellyfin music libraries.

### Limits of playlists

- An account can keep at most 20 playlist recipes.
- Playlists hold 1 to 200 accessible local Jellyfin tracks (subject to the
  owner's library permissions and parental limits) and never include
  off-library items.
- Playlists are not pushed to or synchronized with Last.fm, whose playlist API
  is deprecated.
- Removing a recipe stops plugin management while leaving the playlist itself
  in Jellyfin.
- Jellyfin's playlist clear-and-add update API is not atomic. If an interrupted
  update appears for review and you cancel it, daily refresh pauses and the
  possibly partial playlist is kept as is.
- Playlist browsing and playback behavior varies across Jellyfin TV, mobile and
  third-party clients.

## Metadata

### What metadata does

- Adds remote metadata providers for music artists and music albums that write
  artist biographies, album wikis and album release dates (`PremiereDate` and
  `ProductionYear`) into Jellyfin's library database during metadata refreshes.
- Queries Last.fm over HTTPS using existing artist or album MusicBrainz IDs
  when present on the library item, strips HTML to plain text, and keeps a
  `Read more on Last.fm` attribution link at the end of the overview text.
- Adds external Last.fm links on Jellyfin artist and album detail pages, built
  locally from item names when the page renders without network, database or
  disk calls.

### Where to find metadata

- Metadata fetcher toggles per music library: **Dashboard > Libraries > Manage
  library > Metadata downloaders** (under **Music Artists** and **Music
  Albums**).
- External Last.fm links: the external links section of music artist and album
  detail pages in Jellyfin.

### What metadata needs

- External links need only an enabled plugin and non-empty names (plus an album
  artist on albums); they need no user connection and no API key.
- Remote metadata fetching needs a usable server Last.fm application (included
  in release builds). If a library has saved downloader selections for the
  item type, enable **Last.fm** there and refresh metadata. Without saved
  selections, Jellyfin runs every remote provider the server allows.
  Artists derived from tags without their own folder use every remote
  provider. See
  [Last.fm API boundaries](lastfm-api.md#metadata-providers-and-stored-data).

### Limits of metadata

- Downloads no artist, album or track artwork or images; clause 5.1.8 of the
  Last.fm API terms excludes images and artwork.
- Fetches no track descriptions or community tags, and never overwrites
  `MusicBrainzArtist` or `MusicBrainzAlbum` identifiers on Jellyfin items from
  Last.fm responses.
- Albums without an album artist and items with empty or whitespace names get
  no external Last.fm link.
- Biographies, wikis and release dates are stored in Jellyfin's own library
  database, so disconnecting a Last.fm account or uninstalling the plugin does
  not remove metadata already written there; see
  [Stored data](operations.md#stored-data).
