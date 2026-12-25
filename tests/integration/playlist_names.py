"""Generated playlists keep their recipe's name in Jellyfin, also when several are made and renamed back to back.

The plugin creates a playlist and then names it. Jellyfin saves a playlist's metadata file for the name and, after
items are added, again from a refresh it queues and runs later. The flow below creates PLAYLISTS playlists one after
another, regenerates each under a new name, and then reads every playlist as the listener for POLLS seconds: a name
that is not the recipe's at any read fails the flow.
"""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import Any

from smoke import PREFIX, Client, SmokeFailure, require

PLAYLISTS = 8
POLLS = 10
POLL_SECONDS = 1.0
NEW_RECIPE = "00000000-0000-0000-0000-000000000000"
LOVED_TRACKS = 0


def generate(listener: Client, recipe: str, name: str) -> dict[str, Any]:
    """Create (NEW_RECIPE) or regenerate a loved-tracks playlist recipe and return the plugin's answer."""
    body = {"Id": recipe, "Name": name, "Source": LOVED_TRACKS, "Period": "1month", "Limit": 50,
            "DailyRefresh": False, "RetentionDays": 0}
    answer = listener.request(PREFIX + "/Me/Playlists", "POST", body)
    require(isinstance(answer, dict) and answer.get("name") == name
            and all(isinstance(answer.get(key), str) for key in ("id", "playlistid")),
            f"The plugin did not answer the playlist {name!r} with its recipe and Jellyfin playlist.")
    return answer


def wrong_names(listener: Client, user: str, expected: dict[str, str]) -> list[str]:
    """Each playlist whose Jellyfin name is not its recipe's, as one statement."""
    wrong = []
    for playlist, name in expected.items():
        shown = listener.request(f"/Items/{playlist}?userId={user}").get("name")
        if shown != name:
            wrong.append(f"{name!r} shows as {shown!r}")
    return wrong


def playlist_name_flow(listener: Client, user: str, sleep: Callable[[float], None] = time.sleep) -> str:
    """Create and rename PLAYLISTS playlists back to back, then require every Jellyfin name to match for POLLS reads."""
    names = [f"Stress playlist {index}" for index in range(1, PLAYLISTS + 1)]
    answers = [generate(listener, NEW_RECIPE, name) for name in names]
    created = [(name, answer["id"], answer["playlistid"]) for name, answer in zip(names, answers, strict=True)]
    expected = {}
    for name, recipe, playlist in created:
        renamed = generate(listener, recipe, f"{name} renamed")
        require(renamed["playlistid"] == playlist, f"Regenerating {name!r} made a new playlist.")
        expected[renamed["playlistid"]] = renamed["name"]
    for poll in range(1, POLLS + 1):
        wrong = wrong_names(listener, user, expected)
        if wrong:
            raise SmokeFailure(f"Read {poll} of {POLLS}: " + "; ".join(wrong) + ".")
        sleep(POLL_SECONDS)
    return f"{PLAYLISTS} playlists created and renamed back to back; every Jellyfin name matched its recipe for {POLLS} reads"
