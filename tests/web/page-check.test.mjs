import assert from 'node:assert/strict';
import test from 'node:test';
import { pageChecks } from '../integration/page_check.mjs';

const origin = 'http://fixture.invalid';
// Jellyfin's JSON writes a Guid as 32 hexadecimal digits without dashes.
const id = 'a0b1c2d30123456789ab0123456789ab';
const playlistName = 'Last.fm loved tracks';
const detail = itemId => origin + '/web/index.html#/details?id=' + itemId + '&serverId=fixture-server';
const run = { origin, serverId: 'fixture-server', seed: 'Seed', seedPlays: 42, seedItemId: id,
  artist: 'Artist', album: 'Album', similarLocal: 'Local', similarPlays: 7, similarItemId: 'local',
  artistItemId: 'artist', albumItemId: 'album',
  similarRemote: 'Remote', lastfmUser: 'fixture-listener', admin: {}, listener: { id: 'listener' } };
const musicSelector = 'a[href^="https://www.last.fm/music/"]';
// An address names the same page whatever the order of its query.
const pageKey = address => {
  const [path, query] = address.split('?');
  const sorted = new URLSearchParams(query);
  sorted.sort();
  return path + '?' + sorted;
};
const musicLink = itemId => musicSelector + ':href@' + pageKey(detail(itemId));
const values = {
  '#jellysin-application-status': 'In use: an application override stored on this server. Connected accounts must connect again after a change.',
  '#jellysin-connection-status': 'Last.fm is not connected.',
  '#connection-status': 'Connected as fixture-listener',
  '#disconnect-confirmation p': 'Disconnect Last.fm and clear your plugin history, pending submissions and preferences? Your Last.fm account and Jellyfin library will remain.',
  'h3': ['Reconcile Last.fm favourites', 'Refresh Last.fm playlists', 'Retry Last.fm scrobble delivery'],
  '#chart-artists': 'Artist', '#chart-artists p': 'Artist · 49 plays',
  '#chart-albums': 'Album', '#chart-albums p': 'Album · 49 plays',
  '#chart-tracks': 'Seed', '#chart-tracks strong': 'Seed',
  '#listening-stats': '1,234 scrobbles · 56 artists · 78 albums',
  '#history-list': 'Seed Local', '#history-list strong': ['Seed', 'Local'], '#history-page': 'Page 1 of 1',
  '#discovery-external': 'Remote', '#discovery-local': 'Local',
  '#discovery-external strong': 'Remote', '#discovery-local strong': 'Local',
  '#discovery-local a': 'Open in Jellyfin', '#discovery-local a:href': detail('local'),
  '#library-exclusions-summary': 'Select which libraries scrobble to your Last.fm account:',
  '#library-exclusions-list label span': 'Smoke Public',
  '#device-exclusions-summary': 'No devices found for your account.',
  '#media-type-exclusions-summary': 'Select which media types scrobble to your Last.fm account:',
  '#media-type-exclusions-list label span': 'Music tracks', '#scrobble-log-count': '0 entries logged.',
  '#delivery-status': '0 saved for delivery · 0 awaiting retry',
  '#history-preview-list p:first-child': '2 matched tracks; 0 unmatched or ambiguous.',
  '#history-preview-list p': ['Artist — Seed: 0 → 42', 'Artist — Local: 0 → 7'],
  '#history-preview-list .detail': ['Last played: unknown → yesterday', 'Last played: unknown → yesterday'],
  '#playlist-list li': playlistName, '#playlist-list li a': 'Open playlist',
  '#playlist-list li a:href': detail(id),
  [musicSelector]: 'Last.fm',
  [musicLink('artist')]: 'https://www.last.fm/music/Artist',
  [musicLink('album')]: 'https://www.last.fm/music/Artist/Album',
};
const api = {
  recipe: { playlistId: id, name: playlistName },
  item: { Id: id.replaceAll('-', ''), Type: 'Playlist', Name: playlistName },
};

// The page checks pass one pattern, /\S/ (any visible text); the fake models it without running a pattern, and a new
// pattern fails here until it is modelled too.
const accepts = (value, { hasText, hasNotText }) => {
  if (hasText instanceof RegExp) {
    assert.equal(String(hasText), String(/\S/), 'unmodelled hasText pattern');
    return value.trim() !== '';
  }
  return hasText ? value.includes(hasText) : !value.startsWith(String(hasNotText ?? 'unmatched'));
};

function fixture(changes, apiChanges) {
  const contents = { ...values, ...changes };
  const { recipe, item, postStatus = 200 } = { ...api, ...apiChanges };
  const read = selector => [contents[selector] ?? ''].flat();
  // A link can differ per opened address, so the artist and album pages have their own.
  let address = '';
  // A filtered locator keeps only the values its filter accepts, as Playwright keeps only matching elements.
  class FakeLocator {
    constructor(selector, kept) { this.selector = selector; this.kept = kept; }
    shown() { return read(this.selector).filter(this.kept ?? (() => true)); }
    filter(options) {
      const kept = this.kept ?? (() => true);
      return new FakeLocator(this.selector, value => kept(value) && accepts(value, options));
    }
    or(other) {
      const either = [this.kept, other.kept].map(kept => kept ?? (() => true));
      return new FakeLocator(this.selector, value => either.some(kept => kept(value)));
    }
    first() { return new FakeLocator(this.selector); }
    locator(child, options) { return locate(this.selector + ' ' + child, options); }
    async waitFor() { assert.ok(!this.kept || this.shown().length > 0, 'text did not match ' + this.selector); }
    async getAttribute() {
      if (this.kept && this.shown().length === 0) return null;
      return contents[this.selector + ':href@' + address] ?? contents[this.selector + ':href'] ?? null;
    }
    async textContent() { return this.shown().join(' '); }
    async count() { return read(this.selector).length; }
    async isChecked() { return contents[this.selector] ?? true; }
    async click() {}
    async fill() {}
    async selectOption() {}
    async isVisible() { return true; }
    async isHidden() { return true; }
    async evaluate() { return true; }
  }
  const locate = (selector, options) => options ? new FakeLocator(selector).filter(options) : new FakeLocator(selector);
  const response = { url: () => origin + '/JellySin/Lastfm/Me/Playlists',
    request: () => ({ method: () => 'POST' }), status: () => postStatus, ok: () => postStatus === 200, json: async () => recipe };
  const page = { locator: locate, goto: async target => { address = pageKey(target); }, click: async () => {}, fill: async () => {}, waitForFunction: async () => {},
    waitForResponse: async (match, options) => {
      assert.ok(options.timeout > 0);
      if (await match(response)) return response;
      return { status: () => 200 };
    },
    request: { get: async (url, options) => {
      assert.equal(url, origin + '/Items/' + id + '?userId=listener');
      assert.equal(options.maxRedirects, 0);
      assert.ok(options.timeout > 0);
      return { ok: () => item !== null, status: () => 404, json: async () => item };
    } },
  };
  page.frameLocator = () => page;
  const context = { newPage: async () => page, addInitScript: async () => {} };
  return [context, { ...run, page, frame: () => page }, async () => {}];
}

const plants = [
  ['administrator settings page', { '#jellysin-application-status': 'Could not save' }, /jellysin-application-status/],
  ['administrator settings page', { '#jellysin-connection-status': 'Could not load' }, /jellysin-connection-status/],
  ['ordinary user connects through the stand-in', { '#connection-status': 'Connected as fixture-listener-other' }, /connection-status/],
  ['disconnect confirmation', { '#disconnect-confirmation p': 'Disconnect?' }, /disconnect-confirmation/],
  ['administrator scheduled tasks', { 'h3': ['Reconcile Last.fm favourites', 'Refresh Last.fm playlists (retired)', 'Retry Last.fm scrobble delivery'] }, /h3/],
  ['artist and album links to Last.fm', { [musicSelector]: 'Other site' }, /artist link/],
  ['artist and album links to Last.fm', { [musicLink('artist')]: 'https://www.last.fm/music/Artis' }, /artist link/],
  ['artist and album links to Last.fm', { [musicLink('artist')]: 'https://www.last.fm/music/Other' }, /artist link/],
  ['artist and album links to Last.fm', { [musicLink('artist')]: 'https://www.last.fm/music/Artist+2' }, /artist link/],
  ['artist and album links to Last.fm', { [musicLink('album')]: 'https://www.last.fm/music/Artist' }, /album link/],
  ['artist and album links to Last.fm', { [musicLink('album')]: 'https://www.last.fm/music/Artist/Album+2' }, /album link/],
  ['charts', { '#chart-albums p': 'Wrong album · 49 plays' }, /chart-albums/],
  ['charts', { '#chart-tracks strong': 'Wrong track' }, /chart-tracks/],
  ['charts', { '#chart-artists p': 'Artist · 5 plays' }, /chart-artists/],
  ['charts', { '#listening-stats': '5 scrobbles · 56 artists · 78 albums' }, /listening-stats/],
  ['recent listens', { '#history-list strong': ['Seed', 'Wrong track'] }, /history-list/],
  ['recent listens', { '#history-page': 'Page 2 of 2' }, /history-page/],
  ['one discovery result', { '#discovery-local strong': 'Local cover' }, /discovery-local/],
  ['one discovery result', { '#discovery-external strong': 'Remote cover' }, /discovery-external/],
  ['one discovery result', { '#discovery-local a:href': detail('another') }, /discovery link/],
  ['account settings', { '#scrobbling': false }, /scrobbling/],
  ['account settings', { '#device-exclusions-summary': 'Could not load devices.' }, /device-exclusions-summary/],
  ['account settings', { '#device-exclusions-summary': 'No devices found for your account. Retry later.' }, /device-exclusions-summary/],
  ['account settings', { '#library-exclusions-list label span': 'Other library' }, /library-exclusions-list/],
  ['account settings', { '#media-type-exclusions-list label span': 'Music videos' }, /media-type-exclusions-list/],
  ['account settings', { '#scrobble-log-count': 'Could not load scrobble log settings.' }, /scrobble-log-count/],
  ['delivery status', { '#delivery-status': 'Delivery unavailable.' }, /delivery-status/],
  ['delivery status', { '#delivery-status': '10 saved for delivery · 0 awaiting retry' }, /delivery-status/],
  ['charts', { '#chart-tracks strong': 'Seed remix' }, /chart-tracks/],
  ['import preview', { '#history-preview-list p:first-child': '0 matched tracks; 2 unmatched or ambiguous.' }, /first-child/],
  ['import preview', { '#history-preview-list p': ['Artist — Seed: 0 → 41'] }, /history-preview-list/],
  ['import preview', { '#history-preview-list .detail': [] }, /last-played dates/],
  ['playlist creation', { '#playlist-list li a:href': detail('another') }, /playlist link/],
  ['playlist creation', { '#playlist-list li a:href': detail(id).replace('fixture-server', 'another') }, /playlist link/],
  ['playlist creation', { '#playlist-list li a:href': detail(id).replace('#/details', '#/home') }, /playlist link/],
  ['playlist creation', { '#playlist-list li a:href': detail(id).replace(origin, 'https://other.invalid') }, /playlist link/],
  ['playlist creation', {}, /creation answered HTTP 500/, { postStatus: 500 }],
  ['playlist creation', {}, /creation response/, { recipe: { id, name: playlistName } }],
  ['playlist creation', {}, /creation response/, { recipe: { playlistId: 'a0b1c2d3-0123-4567-89ab-0123456789ab', name: playlistName } }],
  ['playlist creation', {}, /Jellyfin playlist lookup/, { item: null }],
  ['playlist creation', {}, /Jellyfin playlist lookup/, { item: { ...api.item, Type: 'Audio' } }],
  ['playlist creation', {}, /Jellyfin playlist lookup/, { item: { ...api.item, Name: 'Wrong playlist' } }],
  ['playlist creation', {}, /Jellyfin playlist lookup/, { item: { ...api.item, Id: 'different' } }],
];
test('browser checks reject planted false positives', async () => {
  const missed = [];
  for (const [name, edits, message, apiEdits] of plants) {
    await pageChecks[name](...fixture());
    try { await assert.rejects(() => pageChecks[name](...fixture(edits, apiEdits)), message); }
    catch (error) { missed.push(name + ' ' + String(message) + ': ' + error.message); }
  }
  assert.deepEqual(missed, []);
});
