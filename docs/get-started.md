# Get started

This page walks through installing JellySin Last.fm on a Jellyfin 12 server,
connecting administrator and listener accounts, checking your first play, and
removing the plugin. If you run an older Last.fm plugin, follow
[Moving to JellySin Last.fm](migration.md) before you start.

## Which version you get

These pages describe version 0.6.1 and later. Your Jellyfin version decides what
the plugin catalog offers you:

- **Jellyfin 12.4 or later**: the newest version.
- **Jellyfin 12.0 to 12.3**: version 0.5.0. It has no **Last.fm** row in the user
  settings. Each user opens `/JellySin/Lastfm/` on the server, signs in to
  Jellyfin there and selects **Connect Last.fm**.

The catalog shows the version before you install it. Version 0.6.0 was never
published. The [releases page](https://github.com/jellysin/plugin-lastfm/releases)
lists every published version.

## Requirements

- **Jellyfin 12.4 or later**: The plugin compiles against Jellyfin 12.4.0 and
  supports Jellyfin 12.4 and newer releases. On Jellyfin 12.0 to 12.3 only
  version 0.5.0 and older install. Jellyfin 10.11 is unsupported.
- **Jellyfin web client on the server**: Listeners open their Last.fm page from
  the Last.fm row in Jellyfin user settings (`#/mypreferencesmenu`). On a
  server that does not host the Jellyfin web client, that row is absent, while
  scrobbling and administrator settings still work.
- **A browser with cookies allowed for Jellyfin**: Connecting opens Last.fm in
  your browser and returns to your server. Finish the attempt in the browser
  that started it within 10 minutes, with cookies allowed for Jellyfin. Your
  server does not need to be reachable from the public internet because your
  own browser opens the return address.
- **Matching server address behind a reverse proxy**: When TLS ends at a
  reverse proxy, publish the public server URL (`--published-server-url` or
  `JELLYFIN_PublishedServerUrl`) or configure forwarded headers and known
  proxies under **Networking**, then open Jellyfin at that address. See
  [Account connection](operations.md#account-connection) for proxy behavior.
- **No Last.fm API key for release builds**: Release builds carry the project's
  registered Last.fm application, so you need no API key of your own.
- **Previous Last.fm plugin uninstalled**: Older Last.fm plugins are not
  upgraded in place. JellySin Last.fm uses its own plugin GUID
  (`2034650d-a290-4a16-b195-89fb44cfb932`), copies no old XML settings or
  session keys, and suppresses listening delivery while a legacy plugin is
  present. Uninstall the older plugin and restart first; see
  [Moving to JellySin Last.fm](migration.md).

## Install

1. Sign in to Jellyfin as an administrator, open **Dashboard > Plugins** and
   select **Manage Repositories**.
2. Select **New Repository** and add the JellySin Plugin Repository with this
   address:

    ```text
    https://raw.githubusercontent.com/jellysin/repo/main/manifest.json
    ```

3. Go back to **Plugins**, show the **Available** ones, select **JellySin
   Last.fm** and install it.
4. Restart Jellyfin so the server loads the plugin.

## Connect as administrator

1. In Jellyfin's web interface, open **Dashboard > Plugins > JellySin Last.fm**.
2. Select **Connect Last.fm** to connect your own Last.fm account. (This button
   is shown when Jellyfin's web interface runs on the same server address;
   otherwise connect from Jellyfin user settings as described below.)
3. Your browser opens Last.fm. Allow access there, and the browser returns to
   Jellyfin connected without another step. You never enter a Last.fm password
   or session key into Jellyfin.
4. Review server-wide settings on the same page if needed. Music tracks count
   by default; audiobook chapters and music videos count only when an
   administrator turns them on. Administrators can also set allowed or blocked
   libraries, stricter scrobble thresholds, server-wide block rules, metadata
   cleanup rules, a MusicBrainz recording ID requirement, or an application
   credential override under **Advanced**.

## Connect as another user

Each Jellyfin listener manages their own Last.fm account and preferences.

1. Sign in to Jellyfin's web client and open **User settings**
   (`#/mypreferencesmenu`).
2. Select the **Last.fm** row. The page opens inside the web client using your
   active Jellyfin session, with no separate sign-in.
3. Select **Connect Last.fm**, allow access on Last.fm in the same browser
   within 10 minutes, and wait for the browser to return connected.
4. Scrobbling is on after the first connect; the **Connection** view turns it
   off. Set any personal exclusions (libraries, playback devices you have signed
   in on, or media types) and optional features such as favourite
   synchronization, playlists or the local scrobble log.

## First check that a play arrives

1. Confirm that your account shows as connected and scrobbling is enabled under
   **User settings > Last.fm > Connection**.
2. Start playing a music track longer than the minimum length set by the
   administrator (30 seconds unless changed) from an allowed Jellyfin library in
   a client that reports playback to the server.
3. Check **Now playing** on your Last.fm profile. A now-playing update is sent
   as soon as playback reports start. In the Jellyfin server log, an accepted
   update writes `Playing-now update for user ...: Last.fm accepted it.`
4. Listen for at least half the track or four minutes (or your server's
   stricter threshold) without counting pauses or seeks. On clients that report
   only start and stop events, the play is recorded when the stop report
   reaches the server.
5. Open **User settings > Last.fm > Connection** and check **Delivery status**,
   or open the **History** view. Eligible plays are stored in the durable queue
   and submitted right away. In the server log, a delivered batch writes
   `Plays submitted for user ...` with the sent and accepted counts. For queue
   warnings, ignore codes and log lines, see
   [Accounts, privacy and recovery](operations.md#scrobbling).

## Removal

1. To remove your personal state before uninstalling, open **User settings >
   Last.fm > Connection**, select **Disconnect**, and confirm with **Disconnect
   and clear plugin data**. Disconnecting cancels work for your account and
   deletes your local plugin state, including session data, private caches,
   pending delivery and any local scrobble log. It does not remove plays
   already sent to Last.fm or undo Jellyfin favourites, imported aggregate
   counts, library metadata or playlists.
2. In **Dashboard > Plugins**, uninstall **JellySin Last.fm** and restart
   Jellyfin.
3. Uninstalling in Jellyfin removes the plugin program files only. The plugin
   settings file `configurations/JellySin.Plugin.Lastfm.xml` in Jellyfin's
   plugin directory and the `jellysin-lastfm` folder in Jellyfin's data
   directory (`jellysin-lastfm/state` and `jellysin-lastfm/keys`) remain on
   disk. To delete all stored plugin data too, stop Jellyfin and delete that
   file and folder; see [Stored data](operations.md#stored-data).
4. Last.fm keeps each account grant until that user revokes the application in
   their Last.fm application settings.

For full operational details, backups, canary upgrades and log messages, read
[Accounts, privacy and recovery](operations.md). For moving off an older
Last.fm plugin, read [Moving to JellySin Last.fm](migration.md).
