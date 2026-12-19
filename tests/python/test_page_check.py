"""Test evidence directory isolation and browser assertions without starting containers."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))
import page_check  # noqa: E402


def fail_at_startup(evidence):
    with patch.object(page_check, "StandInContainer") as stand_in, patch.object(page_check, "DockerHost"):
        stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")
        page_check.run("fixture image", Path("fixture.dll"), evidence)


class EvidenceTests(unittest.TestCase):
    def test_refuses_foreign_evidence_without_constructing_containers(self):
        with (
            tempfile.TemporaryDirectory() as name,
            patch.object(page_check, "StandInContainer") as stand_in,
            patch.object(page_check, "DockerHost") as host,
        ):
            evidence = Path(name)
            settings_result = evidence / "result.json"
            settings_result.write_text('{"runner": "settings_entry"}', encoding="utf-8")
            stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")

            with self.assertRaises(page_check.SmokeFailure) as refused:
                page_check.run("fixture image", Path("fixture.dll"), evidence)

            self.assertEqual([settings_result], list(evidence.iterdir()))
            self.assertEqual('{"runner": "settings_entry"}', settings_result.read_text(encoding="utf-8"))
            self.assertIn(str(evidence), str(refused.exception))
            self.assertIn("new or empty", str(refused.exception))
            stand_in.assert_not_called()
            host.assert_not_called()

    def test_refuses_evidence_directory_containing_only_a_subfolder(self):
        with tempfile.TemporaryDirectory() as name:
            evidence = Path(name)
            nested = evidence / "nested"
            nested.mkdir()

            with self.assertRaisesRegex(page_check.SmokeFailure, "new or empty"):
                fail_at_startup(evidence)

            self.assertTrue(nested.is_dir())

    def test_missing_and_empty_evidence_directories(self):
        with tempfile.TemporaryDirectory() as name:
            evidence = Path(name)
            empty = evidence / "empty"
            empty.mkdir()
            for folder in (evidence / "missing", empty):
                with self.subTest(folder=folder):
                    with self.assertRaisesRegex(page_check.SmokeFailure, "fixture startup failure"):
                        fail_at_startup(folder)
                    self.assertTrue(folder.is_dir())
                    self.assertEqual([], list(folder.iterdir()))


PAGE_PLANTS = r"""
import assert from 'node:assert/strict';
import { pageChecks } from './tests/integration/page_check.mjs';

const origin = 'http://fixture.invalid';
// Jellyfin's JSON writes a Guid as 32 hexadecimal digits without dashes.
const id = 'a0b1c2d30123456789ab0123456789ab';
const playlistName = 'Last.fm loved tracks';
const detail = itemId => origin + '/web/index.html#/details?id=' + itemId + '&serverId=fixture-server';
const run = { origin, serverId: 'fixture-server', seed: 'Seed', seedPlays: 42, seedItemId: id,
  artist: 'Artist', album: 'Album', similarLocal: 'Local', similarPlays: 7, similarItemId: 'local',
  similarRemote: 'Remote', lastfmUser: 'fixture-listener', admin: {}, listener: { id: 'listener' } };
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
};
const api = {
  recipe: { playlistId: id, name: playlistName },
  item: { Id: id.replaceAll('-', ''), Type: 'Playlist', Name: playlistName },
};

function fixture(changes, apiChanges) {
  const contents = { ...values, ...changes };
  const { recipe, item, postStatus = 200 } = { ...api, ...apiChanges };
  const read = selector => [contents[selector] ?? ''].flat();
  function locator(selector, kept) {
    // A filtered locator keeps only the values its filter accepts, as Playwright keeps only matching elements.
    const shown = () => read(selector).filter(kept ?? (() => true));
    const matches = () => !kept || shown().length > 0;
    const filter = ({ hasText, hasNotText }) => locator(selector, value => (kept ?? (() => true))(value) && (
      hasText instanceof RegExp ? hasText.test(value) : hasText ? value.includes(hasText)
        : !value.startsWith(String(hasNotText ?? 'unmatched'))));
    return {
      filter, first: () => locator(selector), locator: (child, options) => locate(selector + ' ' + child, options),
      waitFor: async () => assert.ok(matches(), 'text did not match ' + selector),
      getAttribute: async () => contents[selector + ':href'] ?? null,
      textContent: async () => shown().join(' '),
      count: async () => read(selector).length, isChecked: async () => contents[selector] ?? true,
      click: async () => {}, fill: async () => {}, selectOption: async () => {},
      isVisible: async () => true, isHidden: async () => true, evaluate: async () => true,
    };
  }
  const locate = (selector, options) => options ? locator(selector).filter(options) : locator(selector);
  const response = { url: () => origin + '/JellySin/Lastfm/Me/Playlists',
    request: () => ({ method: () => 'POST' }), status: () => postStatus, ok: () => postStatus === 200, json: async () => recipe };
  const page = { locator: locate, goto: async () => {}, click: async () => {}, fill: async () => {}, waitForFunction: async () => {},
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
const missed = [];
for (const [name, edits, message, apiEdits] of plants) {
  await pageChecks[name](...fixture());
  try { await assert.rejects(() => pageChecks[name](...fixture(edits, apiEdits)), message); }
  catch (error) { missed.push(name + ' ' + String(message) + ': ' + error.message); }
}
assert.deepEqual(missed, []);
"""


class BrowserAssertionTests(unittest.TestCase):
    def test_browser_checks_reject_planted_false_positives(self):
        result = subprocess.run(  # nosec B603  # noqa: S603 - fixed Node invocation, local in-memory fixture
            ["node", "--input-type=module", "-"],  # noqa: S607 - standard node executable, as in page_check.py
            input=PAGE_PLANTS,
            cwd=ROOT, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
