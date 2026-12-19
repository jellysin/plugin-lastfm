// The browser half of page_check.py captures the plugin's Jellyfin surfaces, then reviews a favourite removal
// after the listener flows. Either phase exits 1 on a failed check or page error.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { chromium, errors as playwrightErrors } from '@playwright/test';

const settingsPage = '/web/index.html#/configurationpage?name=jellysin-lastfm';
const listenerSettingsPage = '/web/index.html#/mypreferencesmenu?lastfm=open';
const wait = 30_000;
const approvalToken = 'stand-in-approval-token';

class Refused extends Error {}
const ensure = (condition, description) => { if (!condition) throw new Refused(description); };
const text = async (target, selector) => ((await target.locator(selector).textContent()) ?? '').trim();
const lastfmMusicUrl = (...segments) => 'https://www.last.fm/music/' + segments
  .map(segment => encodeURIComponent(segment).replaceAll('%20', '+')).join('/');
const detailsAddress = (run, id) => `${run.origin}/web/index.html#/details?id=${encodeURIComponent(id)}&serverId=${encodeURIComponent(run.serverId)}`;
// Jellyfin's JSON writes a Guid as 32 hexadecimal digits without dashes.
const guid = /^[0-9a-f]{32}$/i;
const canonicalId = id => typeof id === 'string' ? id.replaceAll('-', '').toLowerCase() : '';
const publicAddress = address => address.split('?', 1)[0];

function redact(run, detail) {
  for (const value of [approvalToken, run.admin.token, run.listener.token]) {
    if (value) detail = detail.replaceAll(value, '[redacted]');
  }
  return detail;
}

async function shows(target, selector, expected) {
  // expected is one text or a list of accepted texts; the element must show one of them as its whole text.
  const texts = [expected].flat();
  const refused = () => { throw new Refused(`${selector} did not show ${texts.join(' or ')}`); };
  const located = texts.map(text => target.locator(selector).filter({ hasText: text })).reduce((either, other) => either.or(other));
  await located.waitFor({ state: 'visible', timeout: wait }).catch(refused);
  // hasText alone also accepts a text inside a longer one.
  if (!texts.includes((await located.textContent({ timeout: wait }))?.trim())) refused();
}

async function linksTo(link, address, description) {
  await link.waitFor({ state: 'visible', timeout: wait });
  ensure(await link.getAttribute('href', { timeout: wait }) === address, `${description} has the wrong target`);
}

/** A context that reaches only the server under test. Last.fm's approval page approves at once and returns to the callback. */
async function open(browser, errors, run) {
  const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1280, height: 900 } });
  context.setDefaultTimeout(wait);
  context.setDefaultNavigationTimeout(wait);
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === run.origin) return route.continue();
    if (url.origin === 'https://www.last.fm' && url.pathname === '/api/auth/') {
      const back = new URL(url.searchParams.get('cb') ?? 'about:blank');
      if (back.origin !== run.origin) return route.abort();
      back.searchParams.set('token', approvalToken);
      return route.fulfill({ status: 302, headers: { location: back.href } });
    }
    return route.abort();
  });
  context.on('page', page => {
    page.on('pageerror', error => errors.push(redact(run, `${publicAddress(page.url())}: ${String(error).split('\n')[0]}`)));
    // A request this context aborts on purpose (anything not on the server) is logged as a failed load; that is no page error.
    page.on('console', message => {
      const source = message.location().url ?? '';
      const foreign = source.length > 0 && !source.startsWith(run.origin);
      if (message.type() === 'error' && !(foreign && message.text().startsWith('Failed to load resource'))) {
        const detail = redact(run, message.text()).slice(0, 200);
        errors.push(redact(run, `${publicAddress(page.url())}: console: ${detail} (${publicAddress(source)})`));
      }
    });
  });
  return context;
}

/** Writes stored web client credentials for an account and opens a page on that session. */
async function session(context, run, account) {
  const credentials = { Servers: [{ Id: run.serverId, Name: 'Test', ManualAddress: run.origin, manualAddressOnly: true, LastConnectionMode: 2,
    AccessToken: account.token, UserId: account.id, DateLastAccessed: Date.now() }] };
  await context.addInitScript(([stored, origin]) => {
    if (location.origin !== origin) return;
    localStorage.setItem('jellyfin_credentials', stored);
    localStorage.setItem('_deviceId2', 'page-check');
  }, [JSON.stringify(credentials), run.origin]);
  return context.newPage();
}

/** The server's own web client, signed in the way it stores a session, on the plugin's settings page. */
async function settings(context, run) {
  const page = await session(context, run, run.admin);
  await page.goto(run.origin + settingsPage);
  await page.locator('#jellysin-settings').waitFor({ state: 'visible', timeout: wait });
  return page;
}

async function saved(page, path, method, click) {
  const response = page.waitForResponse(answer => new URL(answer.url()).pathname.endsWith(path) && answer.request().method() === method, { timeout: wait });
  await page.click(click);
  return (await response).status();
}

async function createPlaylist(run, frame, name) {
  const endpoint = run.origin + '/JellySin/Lastfm/Me/Playlists';
  let recipe;
  const [response] = await Promise.all([
    run.page.waitForResponse(async answer => {
      if (answer.url() !== endpoint || answer.request().method() !== 'POST') return false;
      // Read the body within the same bounded wait as the matching response.
      if (answer.ok()) recipe = await answer.json().catch(() => undefined);
      return true;
    }, { timeout: wait }),
    frame.locator('#playlist-create').click({ timeout: wait }),
  ]);
  ensure(response.ok(), `playlist creation answered HTTP ${response.status()}`);
  const id = recipe?.playlistId ?? recipe?.PlaylistId;
  ensure(typeof id === 'string' && guid.test(id) && (recipe.name ?? recipe.Name) === name,
    'playlist creation response did not identify the named playlist');
  return id;
}

async function checkJellyfinPlaylist(run, id, name) {
  const address = new URL(`/Items/${encodeURIComponent(id)}`, run.origin);
  address.searchParams.set('userId', run.listener.id);
  // Use the ordinary user's web session, and keep request diagnostics out of evidence.
  const response = await run.page.request.get(address.href, {
    headers: { Authorization: `MediaBrowser Token="${run.listener.token}"` },
    maxRedirects: 0,
    timeout: wait,
  }).catch(() => { throw new Refused('Jellyfin playlist lookup failed'); });
  ensure(response.ok(), `Jellyfin playlist lookup answered HTTP ${response.status()}`);
  const item = await response.json().catch(() => undefined);
  ensure(canonicalId(item?.Id ?? item?.id) === canonicalId(id)
    && (item?.Type ?? item?.type) === 'Playlist' && (item?.Name ?? item?.name) === name,
    'Jellyfin playlist lookup did not return the named playlist');
}

const pageChecks = {
  'administrator settings page': async (context, run, shot) => {
    const page = await settings(context, run);
    // The page fills the settings first and the application status after them; once the status shows, both are loaded.
    await page.locator('#jellysin-application-status').filter({ hasText: /\S/ }).waitFor({ timeout: wait });
    ensure(await page.locator('#jellysin-enabled').isChecked(), 'the plugin is not shown as enabled');
    const settingsStatus = await saved(page, '/Plugins/2034650d-a290-4a16-b195-89fb44cfb932/Configuration', 'POST', '#jellysin-settings button[type=submit]');
    ensure(settingsStatus >= 200 && settingsStatus < 300, `saving the settings answered HTTP ${settingsStatus}`);
    // With no application configured the page opens this section itself; a click would close it again.
    if (!(await page.locator('#jellysin-advanced').evaluate(details => details.open))) await page.click('#jellysin-advanced summary');
    await page.fill('#jellysin-api-key', 'a'.repeat(32));
    await page.fill('#jellysin-api-secret', 'b'.repeat(32));
    const applicationStatus = await saved(page, '/JellySin/Lastfm/Admin/Application', 'PUT', '#jellysin-application-form button[type=submit]');
    ensure(applicationStatus >= 200 && applicationStatus < 300, `saving the application answered HTTP ${applicationStatus}`);
    await page.locator('#jellysin-remove-override').waitFor({ state: 'visible', timeout: wait });
    // The form re-enables its button once the account section below has been refreshed for the new application.
    await page.waitForFunction(() => !document.querySelector('#jellysin-application-form button[type=submit]').disabled, null, { timeout: wait });
    await shows(page, '#jellysin-application-status', 'In use: an application override stored on this server. Connected accounts must connect again after a change.');
    await shows(page, '#jellysin-connection-status', 'Last.fm is not connected.');
    await shot(page, '1-admin-settings');
    return `settings saved (${settingsStatus}), application override active (${applicationStatus}), administrator disconnected`;
  },
  'ordinary user connects through the stand-in': async (context, run, shot) => {
    const page = await session(context, run, run.listener);
    await page.goto(run.origin + listenerSettingsPage);
    let frame = page.frameLocator('iframe[title="Last.fm"]');
    await frame.locator('#connect-lastfm').waitFor({ state: 'visible', timeout: wait });
    await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/JellySin/Lastfm/Callback'), { timeout: wait }),
      frame.locator('#connect-lastfm').click(),
    ]);
    frame = page.frameLocator('iframe[title="Last.fm"]');
    await shows(frame, '#connection-status', `Connected as ${run.lastfmUser}`);
    await shot(page, '2-connected');
    run.page = page;
    run.frame = () => page.frameLocator('iframe[title="Last.fm"]');
    return await text(frame, '#connection-status');
  },
  'charts': async (_context, run, shot) => {
    const frame = run.frame();
    await frame.locator('#charts-refresh').click();
    await shows(frame, '#chart-artists p', `${run.artist} · 49 plays`);
    await shows(frame, '#chart-albums p', `${run.album} · 49 plays`);
    await shows(frame, '#chart-tracks strong', run.seed);
    await shows(frame, '#listening-stats', '1,234 scrobbles · 56 artists · 78 albums');
    await shot(frame, '3-charts', '#overview');
    return `tracks: ${JSON.stringify((await text(frame, '#chart-tracks')).slice(0, 80))}`;
  },
  'recent listens': async (_context, run, shot) => {
    const frame = run.frame();
    await frame.locator('#history-refresh').click();
    for (const title of [run.seed, run.similarLocal]) await shows(frame, '#history-list strong', title);
    await shows(frame, '#history-page', 'Page 1 of 1');
    await shot(frame, '4-history', '#history');
    return JSON.stringify((await text(frame, '#history-list')).slice(0, 80));
  },
  'one discovery result': async (_context, run, shot) => {
    const frame = run.frame();
    await frame.locator('#discovery-search').fill(run.seed);
    await frame.locator('#discovery-search-button').click();
    await frame.locator(`#discovery-seed option[value="${run.seedItemId}"]`).waitFor({ state: 'attached', timeout: wait });
    await frame.locator('#discovery-seed').selectOption(run.seedItemId);
    await frame.locator('#discovery-refresh').click();
    await shows(frame, '#discovery-external strong', run.similarRemote);
    await shows(frame, '#discovery-local strong', run.similarLocal);
    await linksTo(frame.locator('#discovery-local a', { hasText: 'Open in Jellyfin' }),
      detailsAddress(run, run.similarItemId), 'local discovery link');
    await shot(frame, '5-discovery', '#discovery');
    return `in library: ${JSON.stringify((await text(frame, '#discovery-local')).slice(0, 60))}; beyond: ${JSON.stringify((await text(frame, '#discovery-external')).slice(0, 60))}`;
  },
  'account settings': async (_context, run, shot) => {
    const frame = run.frame();
    for (const id of ['#scrobbling', '#library-exclusions', '#device-exclusions', '#media-type-exclusions', '#scrobble-log']) {
      ensure(await frame.locator(id).isVisible(), `${id} is not visible`);
    }
    ensure(await frame.locator('#scrobbling').isChecked({ timeout: wait }), 'scrobbling is disabled for the new account');
    await shows(frame, '#library-exclusions-list label span', 'Smoke Public');
    await shows(frame, '#media-type-exclusions-list label span', 'Music tracks');
    await shows(frame, '#device-exclusions-summary',
      ['No devices found for your account.', 'Select which devices scrobble to your Last.fm account:']);
    await shows(frame, '#scrobble-log-count', '0 entries logged.');
    await shot(frame, '6-account-settings', '#connection');
    const lib = (await text(frame, '#library-exclusions-summary')).slice(0, 60);
    const dev = (await text(frame, '#device-exclusions-summary')).slice(0, 60);
    const med = (await text(frame, '#media-type-exclusions-summary')).slice(0, 60);
    return `libraries: ${JSON.stringify(lib)}; devices: ${JSON.stringify(dev)}; media types: ${JSON.stringify(med)}`;
  },
  'delivery status': async (_context, run, shot) => {
    const frame = run.frame();
    const details = frame.locator('#connection details', { hasText: 'Delivery status' });
    if (!(await details.evaluate(el => el.open))) await details.locator('summary').click();
    await frame.locator('#delivery-refresh').click();
    await shows(frame, '#delivery-status', '0 saved for delivery · 0 awaiting retry');
    await shot(details, '7-delivery-status');
    return JSON.stringify((await text(frame, '#delivery-status')).slice(0, 80));
  },
  'import preview': async (_context, run, shot) => {
    const frame = run.frame();
    const details = frame.locator('#history details', { hasText: 'Import play counts into Jellyfin' });
    if (!(await details.evaluate(el => el.open))) await details.locator('summary').click();
    await frame.locator('#history-preview').click();
    await shows(frame, '#history-preview-list p:first-child', '2 matched tracks; 0 unmatched or ambiguous.');
    for (const [title, plays] of [[run.seed, run.seedPlays], [run.similarLocal, run.similarPlays]]) {
      await shows(frame, '#history-preview-list p', `${run.artist} — ${title}: 0 → ${plays}`);
    }
    ensure(await frame.locator('#history-preview-list .detail').count() === 2, 'the preview is missing the two last-played dates');
    await shot(details, '8-import-preview');
    return JSON.stringify((await text(frame, '#history-preview-list p:first-child')).slice(0, 80));
  },
  'playlist creation': async (_context, run, shot) => {
    const frame = run.frame();
    const name = 'Last.fm loved tracks';
    await frame.locator('#playlist-name').fill(name, { timeout: wait });
    const id = await createPlaylist(run, frame, name);
    const playlist = frame.locator('#playlist-list li', { hasText: name });
    await linksTo(playlist.locator('a', { hasText: 'Open playlist' }), detailsAddress(run, id), 'playlist link');
    await checkJellyfinPlaylist(run, id, name);
    await shot(frame, '10-playlists', '#playlists');
    return `created ${name}; the link targets its details on this server and the signed-in listener can read the matching Jellyfin playlist`;
  },
  'disconnect confirmation': async (_context, run, shot) => {
    const frame = run.frame();
    await frame.locator('#disconnect-lastfm').click();
    await shows(frame, '#disconnect-confirmation p',
      'Disconnect Last.fm and clear your plugin history, pending submissions and preferences? Your Last.fm account and Jellyfin library will remain.');
    await shot(frame, '9-disconnect-confirmation', '#disconnect-confirmation');
    await frame.locator('#cancel-disconnect').click();
    await frame.locator('#disconnect-confirmation').waitFor({ state: 'hidden', timeout: wait });
    ensure(await frame.locator('#disconnect-confirmation').isHidden(), '#disconnect-confirmation is still visible');
    const status = await text(frame, '#connection-status');
    ensure(status === `Connected as ${run.lastfmUser}`, `the page says ${JSON.stringify(status)}`);
    return status;
  },
  'administrator scheduled tasks': async (context, run, shot) => {
    const page = await context.newPage();
    await page.goto(run.origin + '/web/index.html#/dashboard/tasks', { timeout: wait });
    const tasks = ['Reconcile Last.fm favourites', 'Refresh Last.fm playlists', 'Retry Last.fm scrobble delivery'];
    for (const task of tasks) await shows(page, 'h3', task);
    await shot(page, '11-scheduled-tasks');
    return tasks.join(', ');
  },
  'administrator metadata downloaders': async (context, run, shot) => {
    const page = await context.newPage();
    await page.goto(run.origin + '/web/index.html#/dashboard/libraries', { timeout: wait });
    await page.getByText('Smoke Public', { exact: true }).waitFor({ state: 'visible', timeout: wait });
    await page.locator('main button.MuiIconButton-root').last().click({ timeout: wait });
    const manage = page.locator('[role=menuitem]').filter({ hasText: 'Manage library', visible: true });
    await manage.click({ timeout: wait });
    const downloaders = page.locator('.metadataFetchers').filter({ visible: true });
    for (const type of ['MusicArtist', 'MusicAlbum']) {
      const lastfm = downloaders.locator(`.metadataFetcher[data-type="${type}"] .metadataFetcherItem[data-pluginname="Last.fm"]`);
      await lastfm.scrollIntoViewIfNeeded({ timeout: wait });
      await lastfm.waitFor({ state: 'visible', timeout: wait });
    }
    await shot(downloaders, '12-metadata-downloaders');
    return 'Last.fm is listed for Music Artists and Music Albums';
  },
  'artist and album links to Last.fm': async (context, run, shot) => {
    const openDetails = async id => {
      const page = await context.newPage();
      const query = new URLSearchParams({ id, serverId: run.serverId });
      await page.goto(`${run.origin}/web/index.html#/details?${query}`, { timeout: wait });
      return page;
    };
    const lastfmLink = page => page.locator('a[href^="https://www.last.fm/music/"]').filter({ hasText: 'Last.fm', visible: true });
    const artist = await openDetails(run.artistItemId);
    const artistUrl = lastfmMusicUrl(run.artist);
    ensure(await lastfmLink(artist).getAttribute('href', { timeout: wait }) === artistUrl, `the artist link does not point to ${artistUrl}`);
    await shot(artist, '13-artist-link');
    const album = await openDetails(run.albumItemId);
    const albumUrl = lastfmMusicUrl(run.artist, run.album);
    ensure(await lastfmLink(album).getAttribute('href', { timeout: wait }) === albumUrl, `the album link does not point to ${albumUrl}`);
    await shot(album, '14-album-link');
    return 'both Jellyfin detail pages link to Last.fm';
  },
  'page outside Jellyfin': async (context, run, shot) => {
    const page = await context.newPage();
    await page.goto(run.origin + '/JellySin/Lastfm/', { timeout: wait });
    await page.locator('#open-in-jellyfin').waitFor({ state: 'visible', timeout: wait });
    ensure(await page.locator('input[type=password]').count() === 0, 'the standalone page has a password input');
    await shot(page, '15-outside-jellyfin');
    await page.locator('#open-in-jellyfin-link').click({ timeout: wait });
    await page.waitForURL(run.origin + '/web/index.html#/mypreferencesmenu', { timeout: wait });
    await page.locator('a.lnkJellySinLastfm').waitFor({ state: 'visible', timeout: wait });
    return 'Open in Jellyfin leads to the Last.fm entry in user settings';
  },
};

async function waitForRemoval(frame, removal, title) {
  // The sync can finish before Jellyfin's native favourite save event reaches the plugin.
  for (let attempt = 0; attempt < 5; attempt++) {
    await frame.locator('#favourites-sync').click({ timeout: wait });
    try {
      await removal.waitFor({ state: 'visible', timeout: 5_000 });
      return;
    } catch (error) {
      if (!(error instanceof playwrightErrors.TimeoutError)) throw error;
    }
  }
  throw new Refused(`no proposal to remove ${title} from Last.fm after five syncs`);
}

const reviewChecks = {
  'favourite removal review': async (context, run, shot) => {
    const page = await session(context, run, run.listener);
    await page.goto(run.origin + listenerSettingsPage, { timeout: wait });
    const frame = page.frameLocator('iframe[title="Last.fm"]');
    await frame.locator('#connection-status', { hasText: `Connected as ${run.lastfmUser}` }).waitFor({ state: 'visible', timeout: wait });
    const response = await page.request.delete(new URL(`/UserFavoriteItems/${run.similarItemId}`, page.url()).href, {
      headers: { Authorization: `MediaBrowser Token="${run.listener.token}"` },
      maxRedirects: 0,
      timeout: wait,
    });
    ensure(response.ok(), `removing the Jellyfin favourite answered HTTP ${response.status()}`);
    const row = frame.locator('#removal-list li', { hasText: run.similarLocal });
    const removal = row.filter({ hasText: 'Remove the favourite from Last.fm?' });
    await waitForRemoval(frame, removal, run.similarLocal);
    // Opened by its address, the dialog can show before the web client has finished loading behind it.
    await page.locator('.docspinner.mdlSpinnerActive').waitFor({ state: 'detached', timeout: wait });
    await shot(frame, '16-favourite-removal-review', '#favourites');
    await removal.locator('button').nth(1).filter({ hasText: 'Keep unchanged' }).click({ timeout: wait });
    await row.waitFor({ state: 'detached', timeout: wait });
    return `dismissed the Last.fm removal proposal for ${run.similarLocal}`;
  },
};

async function main() {
  const phase = process.argv[3];
  if (phase !== 'pages' && phase !== 'review') {
    console.error('Choose a browser phase: pages or review.');
    return 1;
  }
  const run = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  const shot = (target, name, selector) => (selector ? target.locator(selector) : target).screenshot({ path: join(run.evidence, name + '.png'), timeout: wait });
  const checks = phase === 'pages' ? pageChecks : reviewChecks;
  const browser = await chromium.launch();
  const results = [];
  const errors = [];
  try {
    const admin = await open(browser, errors, run);
    const user = await open(browser, errors, run);
    for (const [name, check] of Object.entries(checks)) {
      const context = name.startsWith('administrator') ? admin : user;
      try { results.push({ name, passed: true, detail: redact(run, await check(context, run, shot)) }); }
      catch (error) {
        const detail = error instanceof Refused ? error.message : String(error).split('\n')[0];
        results.push({ name, passed: false, detail: redact(run, detail) });
        for (const [index, page] of context.pages().entries()) {
          await shot(page, `failed-${name.replaceAll(/[^a-z]+/g, '-')}-${index}`)
            .catch(error => console.log(`screenshot skipped: ${redact(run, String(error).split('\n')[0])}`));
        }
      }
      const last = results.at(-1);
      console.log(`${last.passed ? 'PASS' : 'FAIL'}: ${last.name}: ${last.detail}`);
      if (!last.passed) break;
    }
  } finally { await browser.close(); }
  for (const error of errors) console.log(`PAGE ERROR: ${error}`);
  const resultFile = phase === 'pages' ? 'result.json' : 'result-review.json';
  writeFileSync(join(run.evidence, resultFile), JSON.stringify({ server: run.version, results, errors }, null, 1) + '\n');
  return results.length === Object.keys(checks).length && results.every(result => result.passed) && errors.length === 0 ? 0 : 1;
}

if (import.meta.main) process.exitCode = await main();

export { pageChecks };
