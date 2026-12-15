# Moving to JellySin Last.fm

JellySin Last.fm is a new plugin for Jellyfin 12, with a new GUID:
`2034650d-a290-4a16-b195-89fb44cfb932`. It uses the JellySin Plugin Repository.
It does not replace an older plugin automatically and cannot run on Jellyfin 10.11.

The plugin is in development; the first release is [0.1.0](https://github.com/jellysin/plugin-lastfm/releases/tag/v0.1.0).

Before you start, check that the server hosts the Jellyfin web client. A server that
does not host it gets no Last.fm row in user settings, and the plugin logs that the entry is
unavailable (`src/JellySin.Plugin.Lastfm/Api/WebClientEntry.cs` lines 26-29), so users
could not connect in step 4 after step 2 has removed the previous plugin.

To move to JellySin Last.fm:

1. Back up the Jellyfin configuration and plugin data directories.
2. Disable the previous Last.fm plugin's scrobbling and favourite synchronization,
   then uninstall that plugin and restart Jellyfin. JellySin suppresses listening
   delivery while it detects the legacy plugin, to prevent duplicate submissions.
3. Update the server to Jellyfin 12.4 or later: the plugin declares `targetAbi`
   12.4.0.0 (`plugin.json` line 8), so Jellyfin 12.0 to 12.3 mark it incompatible.
   Add `https://raw.githubusercontent.com/jellysin/repo/main/manifest.json` in
   Jellyfin's plugin repository settings and install JellySin Last.fm. Restart
   Jellyfin.
4. Each user opens the Last.fm row of Jellyfin's user settings
   (`web/entry.ts` line 168) and selects **Connect Last.fm**
   (`src/JellySin.Plugin.Lastfm/Web/index.html` line 29). The browser opens
   Last.fm's authorization page and returns connected; there is no separate page
   and no second Jellyfin sign-in. Opened outside the Jellyfin web client, the
   address `/JellySin/Lastfm/` from earlier builds shows an **Open in Jellyfin** card
   in place of the account controls; its **Open user settings** link leads to those
   user settings (`src/JellySin.Plugin.Lastfm/Web/index.html` lines 19-23,
   `web/account.ts` lines 14-15).
5. Enable scrobbling and optional music features for that account. Review favourite
   removals and history import previews before applying changes.

Old XML fields, inherited application credentials and user session keys are not
silently copied. The project-owned Last.fm application needs a fresh authorization.
Existing Last.fm history remains on Last.fm; installing this plugin does not erase it.

The previous repositories have been deleted. Existing Jellyfin installations
still require the uninstall and reconnect steps above. A new plugin release uses
SemVer independently of Jellyfin's ABI.

To stop using JellySin, disconnect the account in the dashboard and disable the
plugin. Disconnect cancels account work and removes the plugin's local account data.
It does not undo existing scrobbles, native favourites, imported aggregate counts,
or generated Jellyfin playlists. Revoke the application's permission in Last.fm
settings when you also want to remove its upstream authorization.
