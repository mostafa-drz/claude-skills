#!/usr/bin/env python3
"""Validate plan.json before the board is rendered or anything is applied.

Usage:  python3 scripts/validate_plan.py plan.json [library.json]

With library.json, it also checks that every song and playlist came from what was read,
so no URI on the board can be made up.

On success it stamps the plan id from the final picks (score.py's plan_id), so adding or
changing a judgment pick gives the board a new id and old ticks or prompts can't match it.

Standard library only. Exits 1 on any error, 0 otherwise; warnings never fail the run.
Every message names the field and the fix, so the agent can correct the data and re-run.

The limits are the skill's promises: a song goes to at most two playlists, and only to
playlists the user owns and the plan lists; every pick says why; a guess from a playlist's
name ("judgment") is labelled as one and capped below what the user's own sorting earns.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score import Bad, plan_id, uri as norm  # noqa: E402  one id and URI rule for both scripts

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TRACK_RE = re.compile(r"^spotify:track:[A-Za-z0-9]{22}$")
PLAYLIST_RE = re.compile(r"^spotify:playlist:[A-Za-z0-9]{22}$")
BASES = ("artist", "judgment", "user")
JUDGMENT_CAP = 0.75
JUDGMENT_TICK = 0.70   # a guess from a playlist's name is pre-ticked only at this or above
RANKS = ("best", "also", "alt")
MAX_SONGS = 200


def text(v):
    return v.strip() if isinstance(v, str) else ""


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def library_uris(path):
    """Track and playlist URIs that library.json read, or None if it can't be used."""
    try:
        lib = json.loads(Path(path).read_text(encoding="utf-8"))
        liked = {norm("track", t["uri"]) for t in lib.get("liked", []) if isinstance(t, dict) and t.get("uri")}
        pls = {norm("playlist", p["uri"]) for p in lib.get("playlists", []) if isinstance(p, dict) and p.get("uri")}
        lu = norm("playlist", lib["liked_uri"]) if lib.get("liked_uri") else None
        return liked, pls, lu
    except (OSError, ValueError, AttributeError, TypeError, KeyError, Bad) as exc:
        print(f"ERROR: cannot read {path}: {exc}")
        return None


def main(path, library=None):
    errors, warnings = [], []
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {path}: {exc}")
        return 1
    if not isinstance(doc, dict):
        print("ERROR: plan.json must be a JSON object")
        return 1

    if not DATE_RE.match(text(doc.get("date"))):
        errors.append("date: YYYY-MM-DD, the day the library was read")
    if not text(doc.get("id")):
        errors.append("id: the plan id score.py wrote; the apply prompt quotes it")
    settings = doc.get("settings") if isinstance(doc.get("settings"), dict) else {}
    for key in ("sure", "maybe", "second"):
        if not (num(settings.get(key)) and 0 < settings[key] < 1):
            errors.append(f"settings.{key}: a number between 0 and 1")
    if num(settings.get("sure")) and num(settings.get("maybe")) and settings["maybe"] > settings["sure"]:
        errors.append("settings: maybe must not be above sure")

    playlists = doc.get("playlists")
    names = {}
    if not isinstance(playlists, list) or not playlists:
        errors.append("playlists: the non-empty list of playlists songs may go to")
        playlists = []
    for i, p in enumerate(playlists):
        uri = text(p.get("uri")) if isinstance(p, dict) else ""
        if not PLAYLIST_RE.match(uri):
            errors.append(f"playlists[{i}].uri: a spotify:playlist: URI from the connector, never made up")
            continue
        if uri in names:
            errors.append(f"playlists[{i}]: {uri} listed twice")
        if not text(p.get("name")):
            errors.append(f"playlists[{i}].name: required")
        names[uri] = text(p.get("name"))
    liked_uri = text(doc.get("liked_uri"))
    if liked_uri and liked_uri in names:
        errors.append("playlists: Liked Songs is listed as a target. Songs are sorted out of it, never into it")
    lib = library_uris(library) if library else None
    if library and lib is None:
        return 1
    if lib:
        lib_liked, lib_pls, lib_liked_uri = lib
        for uri in names:
            if uri not in lib_pls:
                errors.append(f"playlists: {uri} is not in {library}. Only playlists that were read")
        if lib_liked_uri and lib_liked_uri in names:
            errors.append("playlists: Liked Songs is listed as a target")

    songs = doc.get("songs")
    if not isinstance(songs, list):
        errors.append("songs: a list (it may be empty when nothing is new)")
        songs = []
    if len(songs) > MAX_SONGS:
        errors.append(f"songs: {len(songs)} songs; review boards stay at {MAX_SONGS} or fewer. Sort in rounds")
    seen = set()
    for i, s in enumerate(songs):
        where = f"songs[{i}]"
        if not isinstance(s, dict):
            errors.append(f"{where}: an object")
            continue
        uri = text(s.get("uri"))
        if not TRACK_RE.match(uri):
            errors.append(f"{where}.uri: a spotify:track: URI from the connector")
        elif uri in seen:
            errors.append(f"{where}: {uri} appears twice. One row per song")
        seen.add(uri)
        if lib and uri and uri not in lib[0]:
            errors.append(f"{where}.uri: {uri} is not among the likes in {library}")
        if not text(s.get("name")):
            errors.append(f"{where}.name: required")
        artists = s.get("artists")
        if not isinstance(artists, list) or not artists or not all(text(a) for a in artists):
            errors.append(f"{where}.artists: a list of artist names")
        picks = s.get("picks")
        if not isinstance(picks, list) or len(picks) > 2:
            errors.append(f"{where}.picks: a list of 0-2 picks (best fit, then an optional second)")
            continue
        targets = set()
        for k, pick in enumerate(picks):
            pw = f"{where}.picks[{k}]"
            if not isinstance(pick, dict):
                errors.append(f"{pw}: an object")
                continue
            target = text(pick.get("playlist"))
            if target not in names:
                errors.append(f"{pw}.playlist: {target or '(empty)'} is not in playlists. Picks go only to listed playlists")
            if target in targets:
                errors.append(f"{pw}: the same playlist twice")
            targets.add(target)
            rank = pick.get("rank", "best" if k == 0 else "also")
            if rank not in RANKS:
                errors.append(f"{pw}.rank: one of {', '.join(RANKS)}")
            conf = pick.get("confidence")
            if not (num(conf) and 0 <= conf <= 1):
                errors.append(f"{pw}.confidence: a number from 0 to 1")
                conf = 0
            basis = pick.get("basis")
            if basis not in BASES:
                errors.append(f"{pw}.basis: one of {', '.join(BASES)}")
            if basis == "judgment" and conf > JUDGMENT_CAP:
                errors.append(f"{pw}: a judgment pick is capped at {JUDGMENT_CAP}; the user's own sorting is stronger evidence than a playlist's name")
            reasons = pick.get("reasons")
            if not isinstance(reasons, list) or not reasons or not all(text(r) for r in reasons):
                errors.append(f"{pw}.reasons: at least one plain reason the user can check")
            elif any(len(text(r)) > 160 for r in reasons):
                errors.append(f"{pw}.reasons: one line each, 160 chars at most")
            checked = pick.get("checked")
            if not isinstance(checked, bool):
                errors.append(f"{pw}.checked: true or false, whether the board pre-ticks it")
                checked = False
            elif checked and num(settings.get("sure")) and conf < settings["sure"] and basis != "user":
                warnings.append(f"{pw}: pre-ticked below the 'sure' threshold ({conf} < {settings['sure']})")
            if checked and basis == "judgment" and conf < JUDGMENT_TICK:
                errors.append(f"{pw}: a judgment pick is pre-ticked only at {JUDGMENT_TICK} or more. Untick it and let the user choose")
            if rank == "alt" and checked:
                errors.append(f"{pw}: a close call is never pre-ticked; the user picks between the two")
            if k == 1 and rank != "alt" and num(settings.get("second")) and conf < settings["second"] and basis != "user":
                errors.append(f"{pw}: a second playlist needs {settings['second']} or more; it must clearly fit both. A close call between two playlists has rank 'alt' and is unticked")
            if k == 0 and checked and len(picks) > 1 and isinstance(picks[1], dict) and picks[1].get("rank") == "alt":
                errors.append(f"{pw}: half of a close call; neither side is pre-ticked")
            if k == 1 and isinstance(picks[0], dict) and num(picks[0].get("confidence")) and conf > picks[0]["confidence"]:
                errors.append(f"{where}.picks: order best first")
        others = s.get("others", []) or []
        if not isinstance(others, list):
            errors.append(f"{where}.others: a list")
            others = []
        for o in others:
            if not isinstance(o, dict) or text(o.get("playlist")) not in names:
                errors.append(f"{where}.others: each needs a playlist from playlists")

    suggestions = doc.get("suggestions", [])
    if not isinstance(suggestions, list) or len(suggestions) > 3:
        errors.append("suggestions: optional list of at most 3 new-playlist ideas")
        suggestions = []
    for i, sg in enumerate(suggestions):
        sw = f"suggestions[{i}]"
        if not isinstance(sg, dict) or not text(sg.get("name")) or not text(sg.get("why")):
            errors.append(f"{sw}: needs a name and a why")
            continue
        idx = sg.get("songs")
        if not isinstance(idx, list) or len(idx) < 3 or not all(isinstance(n, int) and 1 <= n <= len(songs) for n in idx):
            errors.append(f"{sw}.songs: 3 or more song numbers (1-based, as on the board)")
        elif any(isinstance(songs[n - 1], dict) and songs[n - 1].get("picks") for n in idx):
            warnings.append(f"{sw}: includes songs that already have a pick; ideas are for songs with no home")
    marks = doc.get("bookmarks")
    if marks is not None:
        if not isinstance(marks, dict) or not all(TRACK_RE.match(text(marks.get(k))) for k in ("newest", "oldest") if marks.get(k)):
            errors.append("bookmarks: {newest, oldest}, each a spotify:track: URI (score.py writes it)")
    for key in ("scanned", "already_sorted", "hidden", "more_new"):
        if key in doc and not (isinstance(doc[key], int) and doc[key] >= 0):
            errors.append(f"{key}: a whole number, 0 or more")

    if songs and not any(s.get("picks") for s in songs if isinstance(s, dict)):
        warnings.append("no song has a pick. Check the playlists list isn't missing the user's main playlists")

    for w in warnings:
        print(f"WARNING: {w}")
    for e in errors:
        print(f"ERROR: {e}")
    if errors:
        print(f"{len(errors)} error(s). Fix plan.json and run again.")
        return 1
    placed = sum(1 for s in songs if s.get("picks"))
    stamped = plan_id(doc)
    if doc.get("id") != stamped:
        doc["id"] = stamped
        Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OK: {len(songs)} songs, {placed} with a pick, {len(names)} playlists. Plan id {stamped}.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        print("Usage: python3 scripts/validate_plan.py plan.json [library.json]")
        raise SystemExit(2)
    raise SystemExit(main(*sys.argv[1:]))
