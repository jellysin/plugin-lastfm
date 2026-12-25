"""The playlist name flow fails when Jellyfin shows a generated playlist under another name than its recipe's."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests" / "integration")]
import playlist_names  # noqa: E402
from smoke import SmokeFailure  # noqa: E402

HIDDEN = "listener-credential-never-printed"
USER = "0123456789abcdef0123456789abcdef"


class FakeListener:
    """Answers the plugin's playlist POST like the plugin and Jellyfin's item read like Jellyfin, with planted names."""

    def __init__(self, shown=None, regenerate_new=False):
        self.token = HIDDEN
        self.paths = []
        self.recipes = {}
        self.reads = 0
        self.shown = shown or (lambda read, playlist, name: name)
        self.regenerate_new = regenerate_new

    def request(self, path, method="GET", body=None, expected=200):
        if method == "POST":
            return self.generate(body)
        self.reads += 1
        self.paths.append(path)
        playlist = path.split("/Items/")[1].split("?")[0]
        name = next(recipe["name"] for recipe in self.recipes.values() if recipe["playlistid"] == playlist)
        return {"id": playlist, "type": "Playlist", "name": self.shown(self.reads, playlist, name)}

    def generate(self, body):
        recipe = body["Id"]
        if recipe == playlist_names.NEW_RECIPE:
            recipe = f"{len(self.recipes) + 1:032x}"
        playlist = self.recipes.get(recipe, {}).get("playlistid")
        if playlist is None or self.regenerate_new:
            playlist = f"{len(self.recipes) + 100:032x}"
        self.recipes[recipe] = {"id": recipe, "name": body["Name"], "playlistid": playlist}
        return dict(self.recipes[recipe])


def run(listener):
    sleeps = []
    return playlist_names.playlist_name_flow(listener, USER, sleeps.append), sleeps


class PlaylistNameFlowTests(unittest.TestCase):
    def test_names_that_match_for_every_read_pass(self):
        listener = FakeListener()
        result, sleeps = run(listener)
        self.assertIn("every Jellyfin name matched", result)
        self.assertEqual(playlist_names.PLAYLISTS, len(listener.recipes))
        self.assertEqual(playlist_names.PLAYLISTS * playlist_names.POLLS, listener.reads)
        self.assertEqual([playlist_names.POLL_SECONDS] * playlist_names.POLLS, sleeps)
        self.assertTrue(all(path.endswith("?userId=" + USER) for path in listener.paths))

    def test_a_playlist_left_on_the_creation_marker_fails_with_its_names(self):
        marker = "JellySin " + "a" * 32
        listener = FakeListener(lambda read, playlist, name: marker if name == "Stress playlist 3 renamed" else name)
        with self.assertRaises(SmokeFailure) as caught:
            run(listener)
        message = str(caught.exception)
        self.assertIn(f"'Stress playlist 3 renamed' shows as {marker!r}", message)
        self.assertIn(f"Read 1 of {playlist_names.POLLS}", message)
        self.assertNotIn(HIDDEN, message)

    def test_a_name_that_reverts_on_the_last_read_fails(self):
        last = (playlist_names.POLLS - 1) * playlist_names.PLAYLISTS + 1
        listener = FakeListener(lambda read, playlist, name: "Stress playlist 1" if read == last else name)
        with self.assertRaisesRegex(SmokeFailure, rf"Read {playlist_names.POLLS} of {playlist_names.POLLS}: 'Stress playlist 1 renamed' shows as 'Stress playlist 1'"):
            run(listener)

    def test_a_regeneration_that_makes_a_new_playlist_fails(self):
        with self.assertRaisesRegex(SmokeFailure, "Regenerating 'Stress playlist 1' made a new playlist"):
            run(FakeListener(regenerate_new=True))

    def test_an_answer_without_the_playlist_fails(self):
        complete = {"id": "1" * 32, "playlistid": "2" * 32}
        for missing in complete:
            with self.subTest(missing=missing):
                listener = FakeListener()
                listener.generate = lambda body, gap=missing: {**complete, "name": body["Name"], gap: None}
                with self.assertRaisesRegex(SmokeFailure, "did not answer the playlist 'Stress playlist 1'"):
                    run(listener)


if __name__ == "__main__":
    unittest.main()
