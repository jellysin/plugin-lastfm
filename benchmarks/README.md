# Performance measurements

Run the production callback harness with:

```sh
dotnet run --project benchmarks/JellySin.Plugin.Lastfm.Benchmarks -c Release
```

It prepares 256 linked synthetic accounts and session identities, then measures
20,480 progress callbacks per scenario after warmup, with one and four producer
threads and the observation worker active. Setup, account persistence and host
entities are outside the measurement. The harness rejects unlinked accounts and
fails on queue overflow, failed writes, p95 above 50 microseconds, p99 above 200
microseconds or allocation above 1,024 bytes per callback. These are regression
budgets; no network, disk or library query runs inside the playback callback.
CI first runs the harness with `--self-test`, which requires each budget to refuse a
planted result just above it and to accept one at the budget.

Measured on 2026-10-11 for `5489d0a` (before the ABI floor moved to Jellyfin 12.4.0,
ending support for 12.0 to 12.3 servers). The recorded run used the Jellyfin 12.0.0
interfaces of that commit in one process; the harness now compiles against Jellyfin
12.4.0, and the numbers have not been re-measured. No server takes part, so these
numbers do not depend on the server release.

| Run | Producers | Median | p95 | p99 | Mean allocation |
| --- | ---: | ---: | ---: | ---: | ---: |
| Hosted CI: .NET 10.0.12, Ubuntu 24.04.5, 4 logical processors | 1 | 1.0 μs | 1.6 μs | 2.2 μs | 260.8 bytes/callback |
| | 4 | 1.5 μs | 2.0 μs | 2.8 μs | 276.1 bytes/callback |
| Local SDK container: .NET 10.0.12, Ubuntu 24.04.5, 5 logical processors | 1 | 0.3 μs | 0.4 μs | 1.7 μs | 260.8 bytes/callback |
| | 4 | 0.4 μs | 1.1 μs | 1.8 μs | 276.1 bytes/callback |

All scenarios recorded zero dropped observations and failed writes. These are
callback measurements, not whole-server latency or improvement claims against an
inherited implementation. CI retains its own runtime, OS, processor count and
measurement JSON. Compare equivalent workloads on the same runtime and hardware.

## Real library workload

```sh
python tools/library_load.py --plugin src/JellySin.Plugin.Lastfm/bin/Release/net10.0/JellySin.Plugin.Lastfm.dll --tracks 10000 --server newest
```

The harness starts a fresh pinned Jellyfin 12 container with two CPUs and 1,536 MiB
memory, generates and scans 10,000 silent tracks, then runs eight parallel HTTP
clients: four ordinary-user plugin searches and four playback-progress producers.
Each client sends at least 55 requests and keeps going until the scrobble delivery
check below ends; the first five requests of each client are warmup and not timed.
Searches must return the exact generated track, the load account's delivery state
must remain empty and healthy, and HTTP p95 must stay below 1,000 ms. No real
Last.fm account is connected and no external music API is called. Only this
harness's uniquely owned containers, volumes and fixtures are cleaned up.

Measured on 2026-10-11 for `5489d0a`, one run each, before the delivery check was
added; each request type then recorded 200 samples. At that commit CI enforced the
budget on Jellyfin 12.2.0 only; the 12.0.0 row is a local run for comparison on the
same host. CI now enforces it on Jellyfin 12.4 (servers 12.0 to 12.3 are no longer
supported).

| Run | Server | Scan | Request | Median | p95 | p99 |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| Hosted CI | 12.2.0 | 12.6 s | Plugin library search | 207.9 ms | 323.0 ms | 437.3 ms |
| | | | Native playback progress | 191.4 ms | 398.5 ms | 534.0 ms |
| Local | 12.2.0 | 8.2 s | Plugin library search | 35.8 ms | 139.0 ms | 176.4 ms |
| | | | Native playback progress | 37.0 ms | 187.5 ms | 324.3 ms |
| Local | 12.0.0 | 10.4 s | Plugin library search | 27.7 ms | 174.5 ms | 190.6 ms |
| | | | Native playback progress | 47.6 ms | 463.7 ms | 626.2 ms |

The local host is an AMD Ryzen 9 9950X3D that ran other work at the same time. An
earlier local run on 12.2.0 the same day measured 33.3/171.6/299.5 ms for search and
24.4/315.0/351.3 ms for playback, so single runs differ by this much and the table
shows no difference between the two servers. All runs stayed below the budget.

These numbers include Docker networking, HTTP, authorization and Jellyfin's own
work. They do not describe the plugin callback alone. The load clients' playback
requests are paused and use an unconnected test account, so they send no scrobbles
themselves.

### Scrobble delivery under that load

While the eight load clients run, four Jellyfin users connected to four accounts of
a Last.fm stand-in (`tests/integration/lastfm_stand_in.py`, a container on a private
Docker network; no real Last.fm account or credentials) each play two 40-second
tracks in real time past the scrobble threshold:

1. The first listen is played while the stand-in accepts scrobbles. Every account
   must receive it exactly once, and no account may receive another account's
   listen.
2. The second listen is played while the stand-in refuses scrobbles with Last.fm
   error 16 (service temporarily unavailable). Every account must have answered a
   refused attempt and still hold the listen in its queue.
3. The stand-in accepts again. Within 600 seconds every refused listen must arrive
   exactly once, for its own account, and every queue must be empty.
4. One account plays a third, 100-second track for 56 seconds as a player that
   reports only the start and the stop, with no progress in between. One report
   credits at most 45 seconds, so only the server's own position updates can
   carry that play past half of the track, and the stand-in must receive that
   listen exactly once.

With `--plant-dropped-listen` the stand-in silently loses one accepted listen; the
check must then fail. Measured on 2026-10-17 on the local host for this change on
top of `3e9b3d6`, one run each:

| Server | Accounts | Listens delivered | Refused attempts | Recovery | Search p95 | Playback p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 12.2.0 | 4 | 8 of 8 | 4 | 37.2 s | 121.5 ms | 119.8 ms |
| 12.1.0 | 4 | 8 of 8 | 4 | 98.4 s | 117.4 ms | 182.1 ms |
| 12.2.0, planted dropped listen | 4 | 7 of 8 | n/a | n/a | n/a | n/a |

The planted run failed as required: "missing [('four', 'JellySin Delivery Artist -
JellySin Delivery Open')]". Recovery is the time from the end of the refused period
until the last refused listen arrived and every queue was empty. It follows the retry delay of 15 seconds
doubled per attempt plus up to 15 seconds of jitter, and the one-minute retry task,
so it varies between runs; the check asserts only the 600-second bound. Without the
trigger re-arm of #126, a fresh server ran the retry task only once at startup and
then not again for an hour, and both runs before that fix failed the 600-second
bound with every refused listen still queued. The check shows each listen arriving
once in these runs; it does not prove exactly-once delivery in general.

The fourth period was measured on 2026-10-17 on the local host for its change on
top of `dcb62fb`, 2,000 generated tracks, one run each:

| Server | Accounts | Listens delivered | Refused attempts | Recovery | Search p95 | Playback p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 12.2.0 | 4 | 9 of 9 | 4 | 33.1 s | 91.9 ms | 105.1 ms |
| 12.1.0 | 4 | 9 of 9 | 4 | 37.1 s | 90.4 ms | 91.0 ms |
| 12.2.0, server updates ignored | 4 | 8 of 9 | 4 | n/a | n/a | n/a |

The last row ran with the plugin changed back to ignore the server's own updates;
it failed as required: "The listen of a player that reports only its start and stop
did not arrive: missing [('one', 'JellySin Delivery Artist - JellySin Delivery
Silent')]". An earlier version of the period played the silent track for only 24
seconds; the client's stop alone then credited the listen, and the same planted
change passed, so the period was lengthened past the 45-second limit.

## Favourite synchronization

```sh
python tools/favourites_load.py --plugin src/JellySin.Plugin.Lastfm/bin/Release/net10.0/JellySin.Plugin.Lastfm.dll --tracks 10000 --server newest
```

The harness generates and scans the same library as the real library workload, in
a container with the same limits. The Last.fm stand-in of the page check serves
every generated track but the last as loved, 200 to a page, under a made-up
application. It lists each love the plugin sends newest first, ahead of the
generated tracks, until the plugin unloves it, as Last.fm does. One ordinary user
connects, and the harness times four phases:

- **Initial:** favourites are turned on, and every loved track becomes a favourite.
- **Unchanged:** a synchronization with nothing changed on either side.
- **One favourite:** the last track is marked a favourite in Jellyfin. The phase ends
  when the love has reached the stand-in and the reconciliation has completed.
- **One removal:** the stand-in stops serving the oldest loved track. The phase ends
  when the plugin proposes removing that favourite from Jellyfin and the
  reconciliation has completed. The review then applies the proposal in one request.

A run reconciles at most 200 track ids, so each phase triggers runs back to back
until it is done, and records its runs and the loved pages the stand-in served.
**Time to the love** is how long after the mark the stand-in received the love, and
**time to the proposal** how long after the drop the removal was proposed.
**Review** is the request that applies the proposal; it reads the loved collection
again to confirm the removal before it changes the favourite.
No real Last.fm account, application or credential takes part.

Measured on 2026-10-14 on Jellyfin 12.2.0, one run each, on the local host of the
table above (other work running, load average 6 to 15 at the start of each run).
**Before** is `09423ea`. **Reuse** is this change applied to `2979a9d`; the commit
between the two changes only the held-play warning.

| Tracks | Phase | Before | Before pages | Reuse | Reuse pages |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Initial | 41.8 s | 30 | 31.8 s | 10 |
| | Unchanged | 23.5 s | 30 | 3.7 s | 5 |
| | One favourite | 28.9 s | 30 | 6.7 s | 5 |
| | Time to the love | 9.7 s | | 3.8 s | |
| 10,000 | Initial | 2,267.0 s | 2,550 | 348.7 s | 100 |
| | Unchanged | 2,152.8 s | 2,550 | 68.5 s | 50 |
| | One favourite | 2,067.2 s | 2,550 | 80.2 s | 50 |
| | Time to the love | 213.1 s | | 21.5 s | |

The removal phase and its review were measured later the same day, one run each, with
the harness of this section: **Before** is again `09423ea`, **Reuse** is `b07a4c6`,
which carries the change. The 10,000-track before run started at a load average of 4
and ended at 37.

| Tracks | Phase | Before | Before pages | Reuse | Reuse pages |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | One removal | 32.8 s | 30 | 13.2 s | 10 |
| | Time to the proposal | 28.1 s | | 12.4 s | |
| | Review | 4.0 s | 6 | 0.05 s | 1 |
| 10,000 | One removal | 2,875.1 s | 2,550 | 100.9 s | 100 |
| | Time to the proposal | 777.0 s | | 54.2 s | |
| | Review | 75.9 s | 51 | 0.1 s | 1 |

The review reads page 1 and, before the change, the whole collection again; with
reuse it keeps the collection the run read, because page 1 has not changed since.

Before, every run read the whole loved collection and matched every loved track
against the library again. With reuse, a run reads page 1 and keeps the earlier
collection while that page is unchanged. It keeps a track's library match until
the library or the user's access changes. The initial phase writes favourites, and
each write changes the library, so its runs still match again.

In production, runs do not follow one another back to back. The periodic refresh
starts one every five minutes, so with reuse alone, at 10,000 loved tracks, a change
can wait about 50 refreshes for the run whose 200 ids hold it.

### Changed favourites first

After the first full pass, a run reconciles up to 200 changed track ids before its
window of 200: favourites changed in Jellyfin since the run last saw them, and loves
Last.fm newly lists, lists with a new date or no longer lists. A change then reaches
the next run, the next five-minute refresh in production, instead of waiting for its
window. A love the plugin sent counts as a change only once a run has seen Last.fm
list it with its date; removing such a love on Last.fm before that still waits for
its window.

Measured on 2026-10-14 on Jellyfin 12.2.0, one run each, on the local host (other
work running, load average 22 to 37 at the start of each run). **Reuse** is `4ba1141`,
which carries reuse but not this change; **Changed first** carries it. Both builds
run against the stand-in that lists the plugin's loves.

| Tracks | Phase | Reuse | Reuse runs | Changed first | Changed first runs |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Initial | 38.7 s | 5 | 31.9 s | 5 |
| | Unchanged | 3.9 s | 5 | 3.8 s | 5 |
| | One favourite | 7.9 s | 6 | 7.0 s | 6 |
| | Time to the love | 4.4 s | | 3.8 s | |
| | One removal | 14.2 s | 5 | 4.3 s | 5 |
| | Time to the proposal | 13.2 s | | 1.0 s | |
| | Review | 0.25 s | | 0.06 s | |
| 10,000 | Initial | 482.5 s | 50 | 513.5 s | 50 |
| | Unchanged | 66.7 s | 50 | 79.2 s | 50 |
| | One favourite | 81.2 s | 51 | 95.5 s | 51 |
| | Time to the love | 22.6 s | | 5.5 s | |
| | One removal | 108.7 s | 49 | 72.5 s | 50 |
| | Time to the proposal | 58.4 s | | 1.7 s | |
| | Review | 0.36 s | | 0.93 s | |

Both builds read the same loved pages in every phase. The phase times are single
runs on a busy host and vary by more than the differences between the builds: the
reuse build's 10,000-track initial phase took 348.7 s in the first table and 482.5 s
here. The times to the love and to the proposal are what this change moves; the
phases end only when every window has run, so their length does not show it.

## Browser budgets

Playwright measures the plugin page at 320 and 1,280 pixels wide, with Chromium
CPU slowed by a factor of four, 80 ms fixture latency per response and a 200-track
history page. Network bandwidth is not throttled. It requires LCP below 2,500 ms,
CLS below 0.1 and the worst observed interaction below 200 ms. The latter is a
conservative laboratory responsiveness check, not a field INP claim; browser event
timing does not report interactions below its configured 16 ms threshold.

The final local Chromium 153 run recorded LCP of 428/428 ms, CLS of zero and worst
reported interactions of 40/56 ms for mobile/desktop respectively. Delayed-response
tests exposed layout shifts; stable, keyboard-accessible result panes resolved
them. Test artifacts record each subsequent run. The JavaScript gzip budget is
150 KB; the current eight modules are approximately 12 KB. Accessibility checks separately cover axe,
keyboard navigation, focus recovery and narrow-screen overflow.

The measurement definitions follow the browser's
[Event Timing API](https://developer.mozilla.org/en-US/docs/Web/API/PerformanceEventTiming),
[CLS session windows](https://web.dev/articles/cls) and
[CPU throttling control](https://chromedevtools.github.io/devtools-protocol/tot/Emulation/#method-setCPUThrottlingRate).
