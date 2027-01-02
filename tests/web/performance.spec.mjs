import { test, expect } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
import { installServer, passwordLogin, track } from './fixture.mjs';

function observePerformance() {
  const metrics = { lcpMilliseconds: 0, cls: 0, worstInteractionMilliseconds: 0, observedInteractions: 0, layoutShifts: [], clicks: [] };
  let start = 0;
  let last = 0;
  let shift = 0;
  const interactions = new Set();
  globalThis.jellysinLabMetrics = metrics;
  globalThis.addEventListener('click', event => {
    if (metrics.clicks.length < 50) metrics.clicks.push({ time: globalThis.performance.now(), element: event.target.id || event.target.nodeName });
  });
  new globalThis.PerformanceObserver(list => {
    for (const entry of list.getEntries()) metrics.lcpMilliseconds = entry.startTime;
  }).observe({ type: 'largest-contentful-paint', buffered: true });
  new globalThis.PerformanceObserver(list => {
    for (const entry of list.getEntries()) {
      if (entry.hadRecentInput) continue;
      if (metrics.layoutShifts.length < 50) metrics.layoutShifts.push({
        startTime: entry.startTime, value: entry.value,
        sources: entry.sources.map(source => ({
          element: source.node?.id || source.node?.nodeName,
          previous: source.previousRect.toJSON(), current: source.currentRect.toJSON(),
        })),
      });
      if (entry.startTime - last > 1000 || entry.startTime - start > 5000) { shift = 0; start = entry.startTime; }
      last = entry.startTime;
      shift += entry.value;
      metrics.cls = Math.max(metrics.cls, shift);
    }
  }).observe({ type: 'layout-shift', buffered: true });
  new globalThis.PerformanceObserver(list => {
    for (const entry of list.getEntries()) {
      if (!entry.interactionId) continue;
      interactions.add(entry.interactionId);
      metrics.observedInteractions = interactions.size;
      metrics.worstInteractionMilliseconds = Math.max(metrics.worstInteractionMilliseconds, entry.duration);
    }
  }).observe({ type: 'event', buffered: true, durationThreshold: 16 });
}

for (const width of [320, 1280]) {
  test(`page performance budgets with 4x CPU slowdown at ${width}px`, async ({ page, context, browser }, testInfo) => {
    const protocol = await context.newCDPSession(page);
    await protocol.send('Emulation.setCPUThrottlingRate', { rate: 4 });
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(observePerformance);
    await installServer(page, { prefix: '/jellyfin', latencyMs: 80, initial: { historyTracks: Array.from({ length: 200 }, (_, index) => ({ ...track, Title: `History track ${index}` })) } });
    await passwordLogin(page);
    await expect.poll(() => page.evaluate(() => globalThis.jellysinLabMetrics.lcpMilliseconds)).toBeGreaterThan(0);
    for (const id of ['history-refresh', 'charts-refresh', 'discovery-refresh', 'favourites-refresh', 'playlists-refresh']) {
      await page.locator(`#${id}`).click();
      await expect(page.locator('#workspace')).toHaveAttribute('aria-busy', 'false');
    }
    // Event timing entries arrive after the next presentation frame.
    await page.evaluate(() => new Promise(resolve => globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve))));
    const metrics = await page.evaluate(() => globalThis.jellysinLabMetrics);
    const report = JSON.stringify({
      ...metrics, viewportWidth: width, viewportHeight: 900, browser: browser.version(), cpuSlowdown: 4,
      fixtureLatencyMillisecondsPerResponse: 80, networkBandwidthThrottled: false, renderedHistoryTracks: 200,
      responsivenessMetric: 'Worst observed interaction; events below 16ms are not reported. This laboratory result is not field INP.',
    }, null, 2);
    const reportPath = testInfo.outputPath('frontend-lab-metrics.json');
    await writeFile(reportPath, report + '\n');
    await testInfo.attach('frontend-lab-metrics', { contentType: 'application/json', path: reportPath });
    await protocol.detach();
    expect(metrics.lcpMilliseconds).toBeLessThan(2500);
    expect(metrics.cls).toBeLessThan(0.1);
    expect(metrics.worstInteractionMilliseconds).toBeLessThan(200);
  });
}

/** Waits until the browser has painted, so the shift measurement sees the page as it is now. */
function paintedFrame(page) {
  return page.evaluate(() => new Promise(resolve => globalThis.requestAnimationFrame(() => globalThis.requestAnimationFrame(resolve))));
}

const heldSettingsPaths = ['Me/Libraries', 'Me/Devices', 'Me/MediaTypes', 'Me/ScrobbleLog/Settings'];
const twelveDevices = Array.from({ length: 12 }, (_, index) => ({
  Id: `dev-${index + 1}`, Name: `Device ${index + 1}`, CustomName: null, AppName: 'Jellyfin Web', DateLastActivity: '2026-10-16T12:00:00Z',
}));
const expectedSettingsTexts = {
  en: {
    libraries: { loaded: 'The server allows scrobbling only from selected libraries. You may exclude additional libraries.', failed: 'Could not load library settings.' },
    devices: 'Could not load devices.',
    mediaTypes: 'Could not load media type settings.',
    scrobbleLog: { loaded: '5 entries logged.', failed: 'Could not load scrobble log settings.' },
  },
  de: {
    libraries: { loaded: 'Der Server erlaubt das Scrobbeln nur für ausgewählte Bibliotheken. Weitere Bibliotheken können ausgeschlossen werden.', failed: 'Bibliothekseinstellungen konnten nicht geladen werden.' },
    devices: 'Geräte konnten nicht geladen werden.',
    mediaTypes: 'Medientypeinstellungen konnten nicht geladen werden.',
    scrobbleLog: { loaded: '5 Einträge protokolliert.', failed: 'Scrobble-Protokolleinstellungen konnten nicht geladen werden.' },
  },
};

for (const locale of ['en', 'de']) {
  test.describe(`locale ${locale}`, () => {
    test.use({ locale });
    // 641 px is the first width past the phone layout, where the reserved heights change.
    for (const width of [320, 641, 1280]) {
      for (const outcome of ['loaded', 'failed']) {
        test(`late connection settings do not shift #overview at ${width}px when ${outcome}`, async ({ page }) => {
          await page.setViewportSize({ width, height: 900 });
          await page.addInitScript(observePerformance);
          let release;
          const until = new Promise(resolve => { release = resolve; });
          const initial = outcome === 'loaded'
            ? { libraryMode: 'AllowList', devices: twelveDevices, scrobbleLogCount: 5 }
            : { librariesFail: true, deviceFail: true, mediaTypesFail: true, scrobbleLogFail: true };
          await installServer(page, { prefix: '/jellyfin', hold: { paths: heldSettingsPaths, until }, initial });
          await passwordLogin(page);
          const readOverviewOffset = () => page.evaluate(() => {
            const overview = globalThis.document.getElementById('overview');
            return overview.getBoundingClientRect().top + globalThis.scrollY;
          });
          await paintedFrame(page);
          const before = await readOverviewOffset();
          release();
          if (outcome === 'loaded') {
            await expect(page.locator('#library-exclusions-list label')).toHaveCount(3);
            await expect(page.locator('#device-exclusions-list label')).toHaveCount(12);
            await expect(page.locator('#media-type-exclusions-list label')).toHaveCount(3);
          } else {
            await expect(page.locator('#device-exclusions-summary')).toHaveText(expectedSettingsTexts[locale].devices);
            await expect(page.locator('#media-type-exclusions-summary')).toHaveText(expectedSettingsTexts[locale].mediaTypes);
          }
          await expect(page.locator('#library-exclusions-summary')).toHaveText(expectedSettingsTexts[locale].libraries[outcome]);
          await expect(page.locator('#scrobble-log-count')).toHaveText(expectedSettingsTexts[locale].scrobbleLog[outcome]);
          await paintedFrame(page);
          const after = await readOverviewOffset();
          expect(after).toBe(before);
          const metrics = await page.evaluate(() => globalThis.jellysinLabMetrics);
          expect(metrics.cls).toBeLessThan(0.1);
        });
      }
    }
  });
}
