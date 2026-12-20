#!/usr/bin/env python3
"""Regression tests for score.py, validate_plan.py and render_board.py.

Run: python3 -m unittest desktop/sort-liked-songs/evals/test_scripts.py  (or `make test`)

Every library here is made up in code: fake 22-character ids, invented playlist names.
The bookmark tests guard the skill's promise that no part of Liked Songs is skipped.
"""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import score  # noqa: E402

ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def fid(label):
    """A stable fake Spotify id for a label."""
    h = hashlib.sha256(label.encode()).digest()
    return "".join(ALNUM[b % 62] for b in h[:22])


def track(label, *artists, bpm=None):
    line = f"{fid('t' + label)} {','.join(fid('a' + a) for a in artists)}"
    return line + (f" {bpm}" if bpm else "")


def like(label, *artists, bpm=None):
    return {"uri": f"spotify:track:{fid('t' + label)}", "name": label,
            "artists": [{"name": a, "uri": f"spotify:artist:{fid('a' + a)}"} for a in artists],
            **({"bpm": bpm} if bpm else {})}


def library(liked, **extra):
    lib = {
        "date": "2026-12-20",
        "liked_uri": fid("liked"),
        "playlists": [
            {"uri": fid("p-house"), "name": "Desert House",
             "tracks": [track(f"h{i}", "Sand Echo", bpm=122 + i % 4) for i in range(6)]
                       + [track("h-shared", "Kite Lantern", bpm=124)]},
            {"uri": fid("p-slow"), "name": "Sunday Slow Burn",
             "tracks": [track("s1", "Moss Choir"), track("s2", "Moss Choir"), track("s3", "Kite Lantern")]},
            {"uri": fid("p-rap"), "name": "Late Train Rap",
             "tracks": [track("r1", "Ninth Line"), track("r2", "Ninth Line", "Gray Arrow")]},
        ],
        "excluded": [{"uri": fid("p-trip"), "name": "Road trip May 25", "tracks": [track("x1", "Old Ferry")]}],
        "liked": liked,
    }
    lib.update(extra)
    return lib


def by_name(plan):
    return {s["name"]: s for s in plan["songs"]}


class Scoring(unittest.TestCase):
    def test_artist_pick_is_sure_and_sorted_likes_are_dropped(self):
        plan = score.score(library([like("New Sand", "Sand Echo", bpm=123), like("h1", "Sand Echo"),
                                    like("x1", "Old Ferry")]))
        self.assertEqual(plan["already_sorted"], 2)          # h1 in a target, x1 in an excluded list
        pick = by_name(plan)["New Sand"]["picks"][0]
        self.assertEqual(pick["playlist"], f"spotify:playlist:{fid('p-house')}")
        self.assertTrue(pick["checked"])
        self.assertEqual(pick["basis"], "artist")

    def test_featured_artist_alone_is_thin_and_never_pre_ticked(self):
        plan = score.score(library([like("Guest Verse", "Someone New", "Gray Arrow")]))
        pick = by_name(plan)["Guest Verse"]["picks"][0]
        self.assertFalse(pick["checked"])
        self.assertLess(pick["confidence"], plan["settings"]["sure"])

    def test_near_tie_is_a_close_call_with_neither_ticked(self):
        plan = score.score(library([like("Lantern Light", "Kite Lantern")]))
        picks = by_name(plan)["Lantern Light"]["picks"]
        self.assertEqual([p["rank"] for p in picks], ["best", "alt"])
        self.assertFalse(any(p["checked"] for p in picks))

    def test_close_call_stays_unticked_even_when_both_sides_are_sure(self):
        lib = library([like("Both Ways", "Twin Star")])
        for p in lib["playlists"][:2]:
            p["tracks"] += [track(f"{p['name']}-tw{i}", "Twin Star") for i in range(3)]
        plan = score.score(lib)
        picks = by_name(plan)["Both Ways"]["picks"]
        self.assertEqual([p["rank"] for p in picks], ["best", "alt"])
        self.assertTrue(all(p["confidence"] >= plan["settings"]["sure"] for p in picks))
        self.assertFalse(any(p["checked"] for p in picks))

    def test_unknown_artist_gets_no_pick(self):
        plan = score.score(library([like("Stranger", "Nobody Yet")]))
        self.assertEqual(by_name(plan)["Stranger"]["picks"], [])

    def test_double_time_tempo_reads_as_the_same_tempo(self):
        nudge, reason = score.bpm_fit(62, {"median": 124, "q1": 122, "q3": 126})
        self.assertGreater(nudge, 0)
        self.assertIn("double-time", reason)

    def test_mirror_of_liked_songs_is_set_aside(self):
        likes = [like(f"m{i}", f"Artist {i}") for i in range(25)]
        lib = library(likes)
        lib["playlists"].append({"uri": fid("p-copy"), "name": "Everything",
                                 "tracks": [f"{fid('tm' + str(i))} {fid('aArtist ' + str(i))}" for i in range(25)]})
        plan = score.score(lib)
        self.assertNotIn(f"spotify:playlist:{fid('p-copy')}", [p["uri"] for p in plan["playlists"]])
        self.assertTrue(any(m.get("found") for m in plan["mirrors"]))

    def test_liked_songs_can_never_be_a_target(self):
        lib = library([like("a", "Sand Echo")])
        lib["playlists"].append({"uri": fid("liked"), "name": "Mine", "tracks": []})
        with self.assertRaises(score.Bad):
            score.score(lib)

    def test_same_library_same_plan_id(self):
        a = score.score(library([like("New Sand", "Sand Echo")]))
        b = score.score(library([like("New Sand", "Sand Echo")]))
        self.assertEqual(a["id"], b["id"])


class Bookmarks(unittest.TestCase):
    """next_bookmarks is the state machine behind 'no part of Liked Songs is skipped'."""
    L = [{"uri": f"spotify:track:{fid('b' + str(i))}"} for i in range(10)]
    EMPTY = {"newest": None, "oldest": None, "gaps": [], "end": False}

    def test_first_run_that_reaches_the_end(self):
        b = score.next_bookmarks("normal", self.EMPTY, True, self.L, self.L[:5], 0)
        self.assertEqual((b["newest"], b["oldest"], b["end"]), (self.L[0]["uri"], self.L[-1]["uri"], True))
        self.assertFalse(b["backlog"])

    def test_capped_normal_run_leaves_a_gap_back_to_the_old_newest(self):
        saved = {"newest": "spotify:track:" + fid("old"), "oldest": "spotify:track:" + fid("older"),
                 "gaps": [], "end": False}
        b = score.next_bookmarks("normal", saved, False, self.L, self.L[:5], 0)
        self.assertEqual(b["gaps"], [{"from": self.L[-1]["uri"], "to": saved["newest"]}])
        self.assertTrue(b["backlog"])

    def test_window_overflow_bookmarks_the_last_song_shown(self):
        b = score.next_bookmarks("normal", self.EMPTY, True, self.L, self.L[:5], 3)
        self.assertEqual(b["oldest"], self.L[4]["uri"])
        self.assertTrue(b["backlog"])

    def test_keep_going_closes_a_gap_when_done_and_narrows_it_when_not(self):
        gap = {"from": "spotify:track:" + fid("g1"), "to": "spotify:track:" + fid("g2")}
        saved = {"newest": "spotify:track:" + fid("n"), "oldest": "spotify:track:" + fid("o"),
                 "gaps": [gap], "end": False}
        done = score.next_bookmarks("keep_going", saved, True, self.L, self.L, 0)
        self.assertEqual(done["gaps"], [])
        part = score.next_bookmarks("keep_going", saved, False, self.L, self.L, 0)
        self.assertEqual(part["gaps"][0], {"from": self.L[-1]["uri"], "to": gap["to"]})

    def test_keep_going_without_a_gap_moves_oldest_and_can_reach_the_end(self):
        saved = {"newest": "spotify:track:" + fid("n"), "oldest": "spotify:track:" + fid("o"),
                 "gaps": [], "end": False}
        b = score.next_bookmarks("keep_going", saved, True, self.L, self.L, 0)
        self.assertEqual((b["oldest"], b["end"], b["backlog"]), (self.L[-1]["uri"], True, False))

    def test_keep_going_needs_something_to_resume_from(self):
        with self.assertRaises(score.Bad):
            score.load_saved({"mode": "keep_going", "saved": {}})


class Holdout(unittest.TestCase):
    def run_holdout(self, lib, *extra):
        f = Path(tempfile.mkdtemp()) / "library.json"
        f.write_text(json.dumps(lib))
        return subprocess.run([sys.executable, SKILL / "evals/holdout.py", f, *extra],
                              capture_output=True, text=True)

    def test_runs_on_object_tracks_without_artists_and_prints_no_names(self):
        lib = library([])
        lib["playlists"][0]["tracks"].append({"uri": fid("bare"), "artists": [], "bpm": 120})
        r = self.run_holdout(lib)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("held out", r.stdout)
        self.assertNotIn("Desert House", r.stdout)

    def test_min_tracks_and_mirrors_leave_playlists_out(self):
        lib = library([])
        lib["mirrors"] = [{"uri": fid("p-rap"), "name": "x"}]
        r = self.run_holdout(lib, "--min-tracks", "4")
        self.assertIn("from 1 playlists", r.stdout)       # rap is a mirror, slow has 3 songs


class Pipeline(unittest.TestCase):
    """score.py → validate_plan.py → render_board.py, as the skill runs them."""

    def run_script(self, *args):
        return subprocess.run([sys.executable, *args], capture_output=True, text=True)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.lib = self.dir / "library.json"
        self.plan = self.dir / "plan.json"
        lib = library([like("New Sand", "Sand Echo", bpm=123), like("Lantern Light", "Kite Lantern"),
                       like("</script><b>x", "Nobody Yet")])
        self.lib.write_text(json.dumps(lib))
        r = self.run_script(SKILL / "scripts/score.py", self.lib, self.plan)
        self.assertEqual(r.returncode, 0, r.stdout)

    def plan_json(self):
        return json.loads(self.plan.read_text())

    def validate(self):
        return self.run_script(SKILL / "scripts/validate_plan.py", self.plan, self.lib)

    def test_scored_plan_validates_and_renders_escaped(self):
        r = self.validate()
        self.assertEqual(r.returncode, 0, r.stdout)
        out = self.dir / "board.html"
        r = self.run_script(SKILL / "scripts/render_board.py", self.plan, out)
        self.assertEqual(r.returncode, 0, r.stdout)
        html = out.read_text()
        self.assertNotIn("</script><b>x", html)              # the song name stayed data
        self.assertIn("\\u003c/script\\u003e\\u003cb\\u003ex", html)

    def test_validator_rejects_a_low_judgment_pick_that_is_ticked(self):
        plan = self.plan_json()
        song = next(s for s in plan["songs"] if not s["picks"])
        song["picks"] = [{"playlist": plan["playlists"][0]["uri"], "confidence": 0.6, "basis": "judgment",
                          "checked": True, "rank": "best", "reasons": ["house, like the songs here"]}]
        self.plan.write_text(json.dumps(plan))
        self.assertNotEqual(self.validate().returncode, 0)

    def test_validator_rejects_a_ticked_close_call(self):
        plan = self.plan_json()
        song = next(s for s in plan["songs"] if len(s["picks"]) == 2)
        song["picks"][1]["checked"] = True
        self.plan.write_text(json.dumps(plan))
        self.assertNotEqual(self.validate().returncode, 0)

    def test_validator_rejects_a_song_that_was_never_read(self):
        plan = self.plan_json()
        plan["songs"][0]["uri"] = "spotify:track:" + fid("made-up")
        self.plan.write_text(json.dumps(plan))
        self.assertNotEqual(self.validate().returncode, 0)

    def test_editing_a_pick_changes_the_stamped_id(self):
        before = self.plan_json()["id"]
        plan = self.plan_json()
        next(s for s in plan["songs"] if s["picks"])["picks"][0]["checked"] = False
        self.plan.write_text(json.dumps(plan))
        self.assertEqual(self.validate().returncode, 0)
        self.assertNotEqual(self.plan_json()["id"], before)


if __name__ == "__main__":
    unittest.main()
