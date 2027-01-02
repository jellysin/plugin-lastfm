# Changelog

## [0.6.2](https://github.com/jellysin/plugin-lastfm/compare/v0.6.1...v0.6.2) (2027-01-01)


### Bug Fixes

* **ci:** re-adopt praetor at engine pin 700c8f74 ([#387](https://github.com/jellysin/plugin-lastfm/issues/387)) ([b662012](https://github.com/jellysin/plugin-lastfm/commit/b662012f6ad39da6877624320b1df78a2ec94d1d))

## [0.6.1](https://github.com/jellysin/plugin-lastfm/compare/v0.6.0...v0.6.1) (2026-12-26)


### Bug Fixes

* **favourites:** report a sync that ends while its review is read ([#363](https://github.com/jellysin/plugin-lastfm/issues/363)) ([c8606d9](https://github.com/jellysin/plugin-lastfm/commit/c8606d94c64bdf90973d843a509066961c92f72e))
* **favourites:** send a like made while a synchronization runs ([#348](https://github.com/jellysin/plugin-lastfm/issues/348)) ([072ccf1](https://github.com/jellysin/plugin-lastfm/commit/072ccf16a30557a40aaac1d34b90d7a4e102c8d6))
* **playlists:** keep the recipe name when a playlist is regenerated ([#351](https://github.com/jellysin/plugin-lastfm/issues/351)) ([5288db4](https://github.com/jellysin/plugin-lastfm/commit/5288db43d10044fb587ebdb6f56a980ba2a00b78))

## [0.6.0](https://github.com/jellysin/plugin-lastfm/compare/v0.5.0...v0.6.0) (2026-12-15)


### ⚠ BREAKING CHANGES

* raise the Jellyfin floor to 12.4 ([#335](https://github.com/jellysin/plugin-lastfm/issues/335))
* remove the plugin's anonymous Quick Connect status endpoint ([#210](https://github.com/jellysin/plugin-lastfm/issues/210))

### Features

* raise the Jellyfin floor to 12.4 ([#335](https://github.com/jellysin/plugin-lastfm/issues/335)) ([f4a0141](https://github.com/jellysin/plugin-lastfm/commit/f4a0141db1f1887bff7a17a21620b0c14e78cdeb))
* **web:** add a Last.fm row to the Jellyfin user settings ([#204](https://github.com/jellysin/plugin-lastfm/issues/204)) ([5729ae8](https://github.com/jellysin/plugin-lastfm/commit/5729ae888c16819bfc0c21c89a04ef673902967f)), closes [#197](https://github.com/jellysin/plugin-lastfm/issues/197)
* **web:** open the Last.fm page inside the Jellyfin web client ([#206](https://github.com/jellysin/plugin-lastfm/issues/206)) ([73abaac](https://github.com/jellysin/plugin-lastfm/commit/73abaac9beec439eeda3166db0254a7c2d9602d7))


### Bug Fixes

* **ci:** accept a patch pin of the scanners Python line ([#337](https://github.com/jellysin/plugin-lastfm/issues/337)) ([971f415](https://github.com/jellysin/plugin-lastfm/commit/971f415335f67ada1c3114be543092c91f77f4c5))
* **ci:** set up Python 3.14 for the scanners job ([#307](https://github.com/jellysin/plugin-lastfm/issues/307)) ([a40bcd9](https://github.com/jellysin/plugin-lastfm/commit/a40bcd981b9d38fb0937765a8288f8655b210c74))
* **deps:** override minimatch to 11.0.3 for GHSA-g3hv-75wg-m249 ([#247](https://github.com/jellysin/plugin-lastfm/issues/247)) ([7a77e49](https://github.com/jellysin/plugin-lastfm/commit/7a77e492c598f144b7063d0da530ce1d8aa187b3))
* **deps:** update cross-spawn to 7.1.2 ([#326](https://github.com/jellysin/plugin-lastfm/issues/326)) ([eb0b062](https://github.com/jellysin/plugin-lastfm/commit/eb0b06215ccce16216f62b0c0aed823a56bfa010))
* **renovate:** keep the documented analyzer link an exact pin ([#334](https://github.com/jellysin/plugin-lastfm/issues/334)) ([39f5d85](https://github.com/jellysin/plugin-lastfm/commit/39f5d85af7fcca4c06633254219f9a9b39aeec4f))
* **web:** keep the in-client Last.fm view below Jellyfin's header ([#214](https://github.com/jellysin/plugin-lastfm/issues/214)) ([292f5e2](https://github.com/jellysin/plugin-lastfm/commit/292f5e2474f567142a2048c255b41363a9873161))
* **web:** open the Last.fm view below Jellyfin's header after the sign-in return ([#219](https://github.com/jellysin/plugin-lastfm/issues/219)) ([ae63934](https://github.com/jellysin/plugin-lastfm/commit/ae6393475f5f6e6a005de350ed34c2d24767e9c5)), closes [#218](https://github.com/jellysin/plugin-lastfm/issues/218)


### Performance Improvements

* cut the local gate below three minutes ([#205](https://github.com/jellysin/plugin-lastfm/issues/205)) ([a3d9146](https://github.com/jellysin/plugin-lastfm/commit/a3d9146479579f99421db06ce869eac267770796))


### Code Refactoring

* remove the plugin's anonymous Quick Connect status endpoint ([#210](https://github.com/jellysin/plugin-lastfm/issues/210)) ([4fd26c7](https://github.com/jellysin/plugin-lastfm/commit/4fd26c794eca95542259b0673ba584988b23925c)), closes [#197](https://github.com/jellysin/plugin-lastfm/issues/197)

## [0.5.0](https://github.com/jellysin/plugin-lastfm/compare/v0.4.0...v0.5.0) (2026-10-19)


### Features

* optional local scrobble log with JSON/CSV export ([#185](https://github.com/jellysin/plugin-lastfm/issues/185)) ([f273748](https://github.com/jellysin/plugin-lastfm/commit/f273748828cc03e5988679111cdd47bb52e676e9))
* optionally scrobble only tracks with a MusicBrainz recording ID ([#183](https://github.com/jellysin/plugin-lastfm/issues/183)) ([ccdd61b](https://github.com/jellysin/plugin-lastfm/commit/ccdd61b74943310f0d33c26b1d7e2a9784390816))
* rotate similarity and discovery playlists with a retention period ([#184](https://github.com/jellysin/plugin-lastfm/issues/184)) ([f424c01](https://github.com/jellysin/plugin-lastfm/commit/f424c01f049c997850c841daace7166cda4beed4))
* skip plays that match server block rules ([#182](https://github.com/jellysin/plugin-lastfm/issues/182)) ([cac75d2](https://github.com/jellysin/plugin-lastfm/commit/cac75d28472ed79866ed4d8696bb25d11d122e27))
* **web:** translate the dashboard and settings page, with German ([#186](https://github.com/jellysin/plugin-lastfm/issues/186)) ([20de04f](https://github.com/jellysin/plugin-lastfm/commit/20de04f1b583d1886e2bbe0184c11debc725fa4f))


### Bug Fixes

* **web:** name the brand link by its visible text ([#179](https://github.com/jellysin/plugin-lastfm/issues/179)) ([090724a](https://github.com/jellysin/plugin-lastfm/commit/090724af6db815583a3b4eee7dacfb33e89dd1a5))

## [0.4.0](https://github.com/jellysin/plugin-lastfm/compare/v0.3.0...v0.4.0) (2026-10-18)


### Features

* remove featured-artist credits from titles and artists ([#174](https://github.com/jellysin/plugin-lastfm/issues/174)) ([bc08a25](https://github.com/jellysin/plugin-lastfm/commit/bc08a25b38646c5430fd45a00747675647331daf)), closes [#173](https://github.com/jellysin/plugin-lastfm/issues/173) [#97](https://github.com/jellysin/plugin-lastfm/issues/97)

## [0.3.0](https://github.com/jellysin/plugin-lastfm/compare/v0.2.0...v0.3.0) (2026-10-18)


### Features

* clean track metadata with server rules before sending it ([#171](https://github.com/jellysin/plugin-lastfm/issues/171)) ([f89c405](https://github.com/jellysin/plugin-lastfm/commit/f89c405156ee6233b1d26ac267f9d920d822f1ac))
* let administrators make the scrobble threshold stricter ([#156](https://github.com/jellysin/plugin-lastfm/issues/156)) ([55d7960](https://github.com/jellysin/plugin-lastfm/commit/55d796046fcd04e0fd91242eacf702f52c5cedce))
* send the joined artist credit as an option ([#163](https://github.com/jellysin/plugin-lastfm/issues/163)) ([11c92a1](https://github.com/jellysin/plugin-lastfm/commit/11c92a17a39f18bc5fc2ed1b63a39b98418df0df))


### Bug Fixes

* label the adapted register skills with their upstream MIT licence ([#170](https://github.com/jellysin/plugin-lastfm/issues/170)) ([4eb575c](https://github.com/jellysin/plugin-lastfm/commit/4eb575c6a7d459ee157efa99c4af4338adc1cd67))
* stop reading changelog prose as an MIT notice ([#172](https://github.com/jellysin/plugin-lastfm/issues/172)) ([123f243](https://github.com/jellysin/plugin-lastfm/commit/123f24342dd172997d783e6e47e567f975a9b979))

## [0.2.0](https://github.com/jellysin/plugin-lastfm/compare/v0.1.0...v0.2.0) (2026-10-17)


### Features

* **favourites:** log one line per finished favourites run ([#136](https://github.com/jellysin/plugin-lastfm/issues/136)) ([4d3f110](https://github.com/jellysin/plugin-lastfm/commit/4d3f11032387b6dadcd641294ffd71a1839e3dde))
* **favourites:** match pending loved tracks after a library scan ([#124](https://github.com/jellysin/plugin-lastfm/issues/124)) ([55252e6](https://github.com/jellysin/plugin-lastfm/commit/55252e6fb6d247aaf433998c73da0532c4139808))
* **favourites:** reuse loved-track matches by MusicBrainz id ([#117](https://github.com/jellysin/plugin-lastfm/issues/117)) ([78d836e](https://github.com/jellysin/plugin-lastfm/commit/78d836e4b538d3158c06b156105a79d0e00fb125))
* let administrators choose the media types to scrobble ([#119](https://github.com/jellysin/plugin-lastfm/issues/119)) ([28c1ce9](https://github.com/jellysin/plugin-lastfm/commit/28c1ce9a7bbd24674a3d3c934414359fa8659f03))
* let users choose which devices and media types scrobble ([#123](https://github.com/jellysin/plugin-lastfm/issues/123)) ([d0cbb55](https://github.com/jellysin/plugin-lastfm/commit/d0cbb55be88c0a221ae7dd05ae0729bbe4f2fb35))
* **metadata:** add Last.fm artist and album metadata providers ([#130](https://github.com/jellysin/plugin-lastfm/issues/130)) ([f1b681e](https://github.com/jellysin/plugin-lastfm/commit/f1b681e231bb62653782ce8febf9c46c13a0043c))
* **metadata:** link artists and albums to their Last.fm pages ([#133](https://github.com/jellysin/plugin-lastfm/issues/133)) ([9ba4e88](https://github.com/jellysin/plugin-lastfm/commit/9ba4e8875174248a5edcde5f1e772509c619a425))
* **playback:** scrobble plays of clients that report only start and stop ([#131](https://github.com/jellysin/plugin-lastfm/issues/131)) ([9634c8d](https://github.com/jellysin/plugin-lastfm/commit/9634c8dad9b5eaf562b4d6a9ad1ccd6588442305))
* run favourites, playlists and delivery retry as scheduled tasks ([#118](https://github.com/jellysin/plugin-lastfm/issues/118)) ([8ad6b46](https://github.com/jellysin/plugin-lastfm/commit/8ad6b46e38f350062223195be1cafb225842b5c9))
* **scrobble:** let admins and users choose which libraries scrobble ([#116](https://github.com/jellysin/plugin-lastfm/issues/116)) ([fa8c591](https://github.com/jellysin/plugin-lastfm/commit/fa8c591bd2f4a249cf787682c7b4bac377dd0bfd))


### Bug Fixes

* **agents:** give the audit and gate personas their model tiers ([#111](https://github.com/jellysin/plugin-lastfm/issues/111)) ([21f2ac7](https://github.com/jellysin/plugin-lastfm/commit/21f2ac7edf00b03ec132a0130caee0f5c1fb8bc3))
* **api:** answer a missing Last.fm application with its own status ([#137](https://github.com/jellysin/plugin-lastfm/issues/137)) ([dfc3c66](https://github.com/jellysin/plugin-lastfm/commit/dfc3c66be8418619b478070ce64647723421041b)), closes [#99](https://github.com/jellysin/plugin-lastfm/issues/99)
* **playback:** never scrobble audiobook chapters ([#114](https://github.com/jellysin/plugin-lastfm/issues/114)) ([8a88694](https://github.com/jellysin/plugin-lastfm/commit/8a88694468ee23a21e70d4da7bcd7742cbf1b886))
* **release:** tag the release commit when the draft is created ([#113](https://github.com/jellysin/plugin-lastfm/issues/113)) ([33443a9](https://github.com/jellysin/plugin-lastfm/commit/33443a9f0bd5262e4e6e509b598a2acfcb56a55b))
* **tasks:** re-arm the interval after a task's first run ([#126](https://github.com/jellysin/plugin-lastfm/issues/126)) ([3e9b3d6](https://github.com/jellysin/plugin-lastfm/commit/3e9b3d66f43be708b5353346c55009508045f77b))

## 0.1.0 (2026-10-16)


### Features

* connect Last.fm with one button and a return to the server ([#52](https://github.com/jellysin/plugin-lastfm/issues/52)) ([c2ac064](https://github.com/jellysin/plugin-lastfm/commit/c2ac06463c6dc0c1cc98cbdc936f10c8a5194946))
* count how page 1 differs when the favourite synchronization pauses on it ([#77](https://github.com/jellysin/plugin-lastfm/issues/77)) ([f387249](https://github.com/jellysin/plugin-lastfm/commit/f387249f81d4f602518c131dd5ddd7f8481b5782))
* introduce JellySin Last.fm for Jellyfin 12 ([#2](https://github.com/jellysin/plugin-lastfm/issues/2)) ([0ab3b9e](https://github.com/jellysin/plugin-lastfm/commit/0ab3b9e19ff9fe09f12195c4aaa918377ff36ab4))
* log one line per submitted batch of plays and per playing-now update ([#71](https://github.com/jellysin/plugin-lastfm/issues/71)) ([22a7a2e](https://github.com/jellysin/plugin-lastfm/commit/22a7a2e18852f2d0c7947454d2adafbba07bfff6)), closes [#67](https://github.com/jellysin/plugin-lastfm/issues/67)
* log which check paused the favourite synchronization ([#73](https://github.com/jellysin/plugin-lastfm/issues/73)) ([d8e7364](https://github.com/jellysin/plugin-lastfm/commit/d8e7364f6a03dabb8b935dfdf3eb11fed9fa975d))
* remove the native metadata and similarity providers ([#60](https://github.com/jellysin/plugin-lastfm/issues/60)) ([7ca8ea6](https://github.com/jellysin/plugin-lastfm/commit/7ca8ea6c81f67065211d467effe9b161ad7839eb))


### Bug Fixes

* accept writes from the published address behind a TLS proxy ([#56](https://github.com/jellysin/plugin-lastfm/issues/56)) ([5dd33c7](https://github.com/jellysin/plugin-lastfm/commit/5dd33c705d12a44103a944061bf78e9f4ff4e901))
* build the sign-in return from the published server address ([#53](https://github.com/jellysin/plugin-lastfm/issues/53)) ([aede7e8](https://github.com/jellysin/plugin-lastfm/commit/aede7e8a782386c25290f7898b7f9693e4eeead9))
* **ci:** fail the secret-scan self-test clearly when the scanner misses the planted key ([#81](https://github.com/jellysin/plugin-lastfm/issues/81)) ([b2e289d](https://github.com/jellysin/plugin-lastfm/commit/b2e289d160c99cd8013c51ac5c8cc84573eed408))
* name users by their log pseudonym in feature refresh warnings ([#74](https://github.com/jellysin/plugin-lastfm/issues/74)) ([044ff89](https://github.com/jellysin/plugin-lastfm/commit/044ff89a4b1a0760fb4f4ad9824d432459569561))
* offer only Connect until a Last.fm account is connected ([#61](https://github.com/jellysin/plugin-lastfm/issues/61)) ([77870ea](https://github.com/jellysin/plugin-lastfm/commit/77870ea537ca7bf4b6ec348413e011faf91d97ae))
* pause listening when the legacy Last.fm plugin runs under the Id its assembly declares ([#95](https://github.com/jellysin/plugin-lastfm/issues/95)) ([59c6eeb](https://github.com/jellysin/plugin-lastfm/commit/59c6eeb35002abb07ff152401f9495252df9af12))
* reconcile a changed favourite before the run whose window holds it ([#107](https://github.com/jellysin/plugin-lastfm/issues/107)) ([099e44f](https://github.com/jellysin/plugin-lastfm/commit/099e44fae20ed4a9da6354949079079d01e366e3))
* retry a play Last.fm found ahead of its clock by itself ([#100](https://github.com/jellysin/plugin-lastfm/issues/100)) ([13c4cd2](https://github.com/jellysin/plugin-lastfm/commit/13c4cd2eb13d0200b8875ac4e83cd29a24439ead))
* run the favourite reconciliation outside the web request ([#70](https://github.com/jellysin/plugin-lastfm/issues/70)) ([f909c9d](https://github.com/jellysin/plugin-lastfm/commit/f909c9d24fce2d3bdbdd6d98ec3d0d275c8322d7)), closes [#69](https://github.com/jellysin/plugin-lastfm/issues/69)
* send the album artist with scrobbles and now playing ([#101](https://github.com/jellysin/plugin-lastfm/issues/101)) ([2979a9d](https://github.com/jellysin/plugin-lastfm/commit/2979a9d359f19e2c4cf443c0af17494a003d1200))
* start and report an application override the restored server cannot read ([#98](https://github.com/jellysin/plugin-lastfm/issues/98)) ([f7c0bc0](https://github.com/jellysin/plugin-lastfm/commit/f7c0bc044569c9478ce57b69d1be884b663c38e8))
* warn when the oldest held play is seven days old ([#102](https://github.com/jellysin/plugin-lastfm/issues/102)) ([09423ea](https://github.com/jellysin/plugin-lastfm/commit/09423ea46d3ba7b09c4b3a482ff922373cf02fbb))


### Performance Improvements

* reuse the loved collection and library matches between favourite runs ([#105](https://github.com/jellysin/plugin-lastfm/issues/105)) ([b07a4c6](https://github.com/jellysin/plugin-lastfm/commit/b07a4c60dd8d30b429257da7a33554c02661ae2a))
