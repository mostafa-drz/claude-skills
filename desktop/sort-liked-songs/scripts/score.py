#!/usr/bin/env python3
"""Score newly liked songs against the user's own playlists and draft plan.json.

Usage:  python3 scripts/score.py library.json plan.json

Standard library only, deterministic: the same library always gives the same plan.

library.json is what the agent read from the Spotify connector. Playlist tracks are
compact lines, so the agent writes as little as possible; bare 22-character ids are
fine everywhere a URI is asked for:

  {"date": "2026-12-20",
   "liked_uri": "spotify:playlist:…",                 # the user's Liked Songs; never a target
   "hidden": 7,                                         # licensing-hidden, on pages read in full
   "settings": {"window": 50, "sure": 0.6, "maybe": 0.35, "second": 0.72,
                "second_on": true, "close": 0.1},       # all optional
   "playlists": [{"uri", "name",
                  "tracks": ["<track id> <artist id>,<artist id> <bpm>", …]}],   # targets
   "excluded":  [{"uri", "name", "tracks": ["<track id>", …]}],                # membership only
   "liked":     [{"uri", "name", "album"?, "bpm"?, "explicit"?,
                  "artists": [{"name", "uri"}]}]}       # newest first, every like read

The script does the bookkeeping the agent shouldn't do by hand: it drops likes already in
any target or excluded playlist (counted as already_sorted), keeps the newest `window`
of the rest, builds the links, and records the bookmarks for this board.

The evidence is the user's own sorting. A playlist "wants" a song when it already holds
that song's artists, weighted by how specific the artist is to that playlist. One shared
song that is only a featured artist is thin, so it is shown but not pre-ticked. BPM only
nudges. Two playlists within `close` of each other are a close call: both are shown,
neither ticked. Songs with no artist evidence get no pick here; the agent may add a
judgment pick, which validate_plan.py caps and labels.
"""
import hashlib
import json
import math
import re
import statistics
import sys
from pathlib import Path

DEFAULTS = {"window": 50, "sure": 0.6, "maybe": 0.35, "second": 0.72, "second_on": True, "close": 0.1}
MIRROR = 0.8   # share of the likes read that makes a playlist a copy of Liked Songs
ID_RE = re.compile(r"[A-Za-z0-9]{22}")


class Bad(Exception):
    pass


def uri(kind, value):
    """'spotify:<kind>:<id>' from a bare id or a full URI; Bad on anything else."""
    v = str(value or "").strip()
    if ID_RE.fullmatch(v):
        return f"spotify:{kind}:{v}"
    if re.fullmatch(rf"spotify:{kind}:[A-Za-z0-9]{{22}}", v):
        return v
    raise Bad(f"not a {kind} id: {v[:60]!r}")


def link(u):
    _, kind, i = u.split(":")
    return f"https://open.spotify.com/{kind}/{i}"


def parse_track(t, where):
    """A playlist track as a compact line or an object."""
    if isinstance(t, str):
        parts = t.split()
        if not parts:
            raise Bad(f"{where}: empty track line")
        artists = [uri("artist", a) for a in parts[1].split(",") if a] if len(parts) > 1 else []
        bpm = None
        if len(parts) > 2:
            try:
                bpm = float(parts[2])
            except ValueError:
                bpm = None
        return {"uri": uri("track", parts[0]), "artists": artists, "bpm": bpm}
    if isinstance(t, dict):
        arts = [a if isinstance(a, str) else (a or {}).get("uri") for a in t.get("artists", [])]
        bpm = t.get("bpm")
        return {"uri": uri("track", t.get("uri")), "artists": [uri("artist", a) for a in arts if a],
                "bpm": float(bpm) if isinstance(bpm, (int, float)) and not isinstance(bpm, bool) else None}
    raise Bad(f"{where}: a track line or object")


def bpm_profile(tracks):
    values = sorted(t["bpm"] for t in tracks if t["bpm"] and t["bpm"] > 0)
    if len(values) < 6:
        return None
    q = statistics.quantiles(values, n=4)
    return {"median": statistics.median(values), "q1": q[0], "q3": q[2]}


def bpm_fit(bpm, prof):
    """+0.05 inside the playlist's middle half, -0.1 far outside it, 0 otherwise.
    Half- and double-time readings count as the same tempo, and the reason says so."""
    if not prof or not isinstance(bpm, (int, float)) or bpm <= 0:
        return 0.0, None
    spread = max(prof["q3"] - prof["q1"], 8.0)
    best, felt = min((abs(b - prof["median"]), b) for b in (bpm, bpm * 2, bpm / 2))
    shown = (f"{round(bpm)} BPM" if felt == bpm else
             f"{round(bpm)} BPM ({round(felt)} {'double' if felt > bpm else 'half'}-time)")
    if prof["q1"] - 2 <= felt <= prof["q3"] + 2 or best <= spread / 2:
        return 0.05, f"tempo {shown} sits in this playlist's usual range"
    if best > 2 * spread:
        return -0.1, f"tempo {shown} is far from this playlist's usual {round(prof['median'])}"
    return 0.0, None


def load(library):
    if not isinstance(library, dict):
        raise Bad("library.json must be an object")
    settings = dict(DEFAULTS)
    raw = library.get("settings") or {}
    if not isinstance(raw, dict):
        raise Bad("settings: an object")
    for k, v in raw.items():
        if k in DEFAULTS:
            if isinstance(DEFAULTS[k], bool):
                settings[k] = bool(v)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                settings[k] = int(v) if k == "window" else float(v)
            else:
                raise Bad(f"settings.{k}: a number")
    liked_uri = uri("playlist", library["liked_uri"]) if library.get("liked_uri") else None
    playlists, excluded = [], []
    for key, out in (("playlists", playlists), ("excluded", excluded)):
        items = library.get(key, [] if key == "excluded" else None)
        if not isinstance(items, list):
            raise Bad(f"'{key}' must be a list")
        for i, p in enumerate(items):
            if not isinstance(p, dict) or not str(p.get("name", "")).strip():
                raise Bad(f"{key}[{i}]: needs uri, name and tracks")
            pu = uri("playlist", p.get("uri"))
            if pu == liked_uri or str(p["name"]).strip().lower() == "liked songs":
                raise Bad(f"{key}[{i}]: Liked Songs is the source, never a playlist here")
            tracks = p.get("tracks", [])
            if not isinstance(tracks, list):
                raise Bad(f"{key}[{i}].tracks: a list")
            out.append({"uri": pu, "name": str(p["name"]).strip(),
                        "tracks": [parse_track(t, f"{key}[{i}].tracks[{j}]") for j, t in enumerate(tracks)]})
    if not playlists:
        raise Bad("playlists: at least one target playlist")
    liked = library.get("liked")
    if not isinstance(liked, list):
        raise Bad("'liked' must be a list, newest first")
    songs = []
    for i, s in enumerate(liked):
        if not isinstance(s, dict) or not str(s.get("name", "")).strip():
            raise Bad(f"liked[{i}]: needs uri, name and artists")
        arts = s.get("artists")
        if not isinstance(arts, list):
            raise Bad(f"liked[{i}].artists: a list of {{name, uri}}")
        bpm = s.get("bpm")
        songs.append({"uri": uri("track", s.get("uri")), "name": str(s["name"]).strip(),
                      "album": str(s.get("album") or ""), "explicit": bool(s.get("explicit")),
                      "bpm": float(bpm) if isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and bpm > 0 else None,
                      "artists": [{"name": str(a.get("name", "")), "uri": uri("artist", a.get("uri"))}
                                  for a in arts if isinstance(a, dict) and a.get("uri")]})
    return settings, liked_uri, playlists, excluded, songs


def score(library):
    settings, liked_uri, playlists, excluded, liked = load(library)
    # A playlist that holds most of the likes read is a copy of Liked Songs (an old export,
    # a "Liked Songs Collection"), not a place the user sorted into. Counting it would make
    # every like look sorted, so it is set aside and named on the board.
    liked_set = {s["uri"] for s in liked}
    mirrors = []
    if len(liked_set) >= 20:
        for group in (playlists, excluded):
            for p in list(group):
                share = len(liked_set & {t["uri"] for t in p["tracks"]}) / len(liked_set)
                if share >= MIRROR:
                    mirrors.append({"uri": p["uri"], "name": p["name"], "share": round(share, 2)})
                    group.remove(p)
    placed = {t["uri"] for p in playlists + excluded for t in p["tracks"]}
    seen, fresh = set(), []
    for s in liked:
        if s["uri"] not in placed and s["uri"] not in seen:
            seen.add(s["uri"])
            fresh.append(s)
    already = sum(1 for s in liked if s["uri"] in placed)
    window = fresh[: settings["window"]]

    counts = []
    for p in playlists:
        c = {}
        for t in p["tracks"]:
            for a in set(t["artists"]):
                c[a] = c.get(a, 0) + 1
        counts.append(c)
    spread = {}
    for c in counts:
        for a, n in c.items():
            spread[a] = spread.get(a, 0) + n
    profiles = [bpm_profile(p["tracks"]) for p in playlists]

    songs = []
    for song in window:
        artists = song["artists"]
        candidates = []
        for i, p in enumerate(playlists):
            hits = [(a, counts[i][a["uri"]]) for a in artists if a["uri"] in counts[i]]
            if not hits:
                continue
            total = sum(n for _, n in hits)
            strength = 1 - math.exp(-total / 1.0)                  # 1 song .63, 2 .86, 3 .95
            specific = max(n / spread[a["uri"]] for a, n in hits)  # 1.0 = only here
            base = strength * (0.55 + 0.45 * specific)
            # One shared song through a featured artist is thin: shown, not pre-ticked.
            thin = total == 1 and hits[0][0]["uri"] != artists[0]["uri"]
            if thin:
                base = min(base, settings["sure"] - 0.02)
            nudge, bpm_reason = bpm_fit(song["bpm"], profiles[i])
            conf = round(max(0.0, min(0.97, base + nudge)), 2)
            reasons = [
                f"{a['name']} is already here ({n} {'song' if n == 1 else 'songs'})"
                + ("" if spread[a["uri"]] == n else f", {spread[a['uri']] - n} elsewhere")
                for a, n in sorted(hits, key=lambda h: -h[1])
            ]
            if thin:
                reasons.append("only one shared song, through a featured artist")
            if bpm_reason:
                reasons.append(bpm_reason)
            candidates.append({"playlist": p["uri"], "confidence": conf, "basis": "artist", "reasons": reasons})
        candidates.sort(key=lambda c: (-c["confidence"], c["playlist"]))

        picks = []
        if candidates and candidates[0]["confidence"] >= settings["maybe"]:
            top = candidates[0]
            rival = candidates[1] if len(candidates) > 1 and candidates[1]["confidence"] >= settings["maybe"] else None
            if rival and top["confidence"] - rival["confidence"] < settings["close"]:
                # A near-tie between two playlists is the user's call: show both, tick neither.
                note = "close call between two of your playlists, so neither is ticked"
                top.update(checked=False, rank="best", reasons=top["reasons"] + [note])
                rival.update(checked=False, rank="alt", reasons=rival["reasons"] + [note])
                picks = [top, rival]
            else:
                top.update(checked=top["confidence"] >= settings["sure"], rank="best")
                picks = [top]
                if settings["second_on"] and rival and rival["confidence"] >= settings["second"]:
                    rival.update(checked=rival["confidence"] >= settings["sure"], rank="also")
                    picks.append(rival)
        chosen = {p["playlist"] for p in picks}
        songs.append({
            "uri": song["uri"], "name": song["name"], "url": link(song["uri"]),
            "artists": [a["name"] for a in artists], "album": song["album"],
            "bpm": song["bpm"], "explicit": song["explicit"], "picks": picks,
            "others": [{"playlist": c["playlist"], "confidence": c["confidence"]}
                       for c in candidates if c["playlist"] not in chosen][:2],
        })

    date = str(library.get("date", ""))
    digest = hashlib.sha1("|".join([s["uri"] for s in songs] + [p["uri"] for p in playlists]).encode()).hexdigest()[:6]
    more = len(fresh) - len(window)
    return {
        "id": f"{date}-{len(songs)}-{digest}",
        "date": date,
        "settings": settings,
        "liked_uri": liked_uri,
        "playlists": [{"uri": p["uri"], "name": p["name"], "url": link(p["uri"]), "size": len(p["tracks"])}
                      for p in playlists],
        "songs": songs,
        "scanned": len(liked),
        "already_sorted": already,
        "hidden": int(library.get("hidden") or 0),
        "more_new": more,
        # Saved only after the user applies or skips this board. "oldest" is the last like
        # this board covers: the last song on it when the window cut the list, else the
        # last like read, so "keep going" resumes exactly where this board stopped.
        "bookmarks": {"newest": liked[0]["uri"] if liked else None,
                      "oldest": (window[-1]["uri"] if more and window else (liked[-1]["uri"] if liked else None))},
        "mirrors": mirrors,
        "suggestions": [],
    }


def main(src, dst):
    try:
        library = json.loads(Path(src).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {src}: {exc}")
        return 1
    try:
        plan = score(library)
    except (Bad, KeyError) as exc:
        print(f"ERROR: library.json: {exc}. Fix it and run again.")
        return 1
    Path(dst).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    placed = sum(1 for s in plan["songs"] if s["picks"])
    sure = sum(1 for s in plan["songs"] if any(p["checked"] for p in s["picks"]))
    print(f"Wrote {dst}: plan {plan['id']}. {plan['scanned']} likes read, {plan['already_sorted']} already in a "
          f"playlist, {len(plan['songs'])} new on this board ({plan['more_new']} more new after it). "
          f"{placed} have an artist pick ({sure} pre-ticked); judge the other {len(plan['songs']) - placed}.")
    for m in plan["mirrors"]:
        print(f"NOTE: {m['name']} holds {round(m['share'] * 100)}% of the likes read, so it was treated as a copy of "
              "Liked Songs and ignored. Tell the user in one line.")
    if not plan["playlists"]:
        print("NOTE: no target playlists left; say so and offer new-playlist ideas instead of a board.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python3 scripts/score.py library.json plan.json")
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
