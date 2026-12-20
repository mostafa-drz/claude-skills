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
   "mirrors":   [{"uri", "name"}],                      # copies of Liked Songs: ignored
   "liked":     [{"uri", "name", "album"?, "bpm"?, "explicit"?,
                  "artists": [{"name", "uri"}]}],       # newest first, every like read
   "mode": "normal" | "keep_going",                     # default normal
   "saved": {"newest", "oldest", "gaps": [{"from", "to"}], "end"},   # last saved bookmarks
   "reached": true}                                      # the read got to its stop point

Where the read starts and stops: a normal run starts at the top and stops at
saved.newest (or the end of Liked Songs on a first run); keep going starts after
saved.gaps[0].from and stops at its "to" when there is a gap, else starts after
saved.oldest and stops at the end. "reached" is false when the scan cap stopped it first.
The plan's "bookmarks" is the whole state to save after the user applies or skips the
board, so the agent never works out bookmark rules by hand.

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
        arts = [a if isinstance(a, str) else (a or {}).get("uri") for a in (t.get("artists") or [])
                if isinstance(a, (str, dict)) or a is None]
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
    spread = max(prof["q3"] - prof["q1"], 8.0)   # a tight playlist (124-126) shouldn't punish 120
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
    liked = library.get("liked")
    if not isinstance(liked, list):
        raise Bad("'liked' must be a list, newest first")
    songs = []
    for i, s in enumerate(liked):
        if not isinstance(s, dict) or not str(s.get("name", "")).strip():
            raise Bad(f"liked[{i}]: needs uri, name and artists")
        arts = s.get("artists")
        if not isinstance(arts, list) or not any(isinstance(a, dict) and a.get("uri") and
                                                 str(a.get("name", "")).strip() for a in arts):
            raise Bad(f"liked[{i}].artists: a list of {{name, uri}} with at least one named artist")
        bpm = s.get("bpm")
        songs.append({"uri": uri("track", s.get("uri")), "name": str(s["name"]).strip(),
                      "album": str(s.get("album") or ""), "explicit": bool(s.get("explicit")),
                      "bpm": float(bpm) if isinstance(bpm, (int, float)) and not isinstance(bpm, bool) and bpm > 0 else None,
                      "artists": [{"name": str(a.get("name", "")).strip(), "uri": uri("artist", a.get("uri"))}
                                  for a in arts if isinstance(a, dict) and a.get("uri") and str(a.get("name", "")).strip()]})
    mirrors = []
    for i, m in enumerate(library.get("mirrors") or []):
        if not isinstance(m, dict):
            raise Bad(f"mirrors[{i}]: {{uri, name}}")
        mirrors.append({"uri": uri("playlist", m.get("uri")), "name": str(m.get("name") or "").strip()})
    mirror_uris = {m["uri"] for m in mirrors}
    playlists = [p for p in playlists if p["uri"] not in mirror_uris]
    excluded = [p for p in excluded if p["uri"] not in mirror_uris]
    if not playlists:
        raise Bad("playlists: at least one target playlist that isn't a copy of Liked Songs")
    return settings, liked_uri, playlists, excluded, songs, mirrors


def track_or_none(v, where):
    return uri("track", v) if v else None


def load_saved(library):
    """The bookmarks saved after the last applied or skipped board."""
    mode = library.get("mode", "normal")
    if mode not in ("normal", "keep_going"):
        raise Bad("mode: normal or keep_going")
    raw = library.get("saved") or {}
    if not isinstance(raw, dict):
        raise Bad("saved: an object of bookmarks")
    gaps = []
    for i, g in enumerate(raw.get("gaps") or []):
        if not isinstance(g, dict) or not g.get("from") or not g.get("to"):
            raise Bad(f"saved.gaps[{i}]: {{from, to}}")
        gaps.append({"from": uri("track", g["from"]), "to": uri("track", g["to"])})
    saved = {"newest": track_or_none(raw.get("newest"), "saved.newest"),
             "oldest": track_or_none(raw.get("oldest"), "saved.oldest"),
             "gaps": gaps, "end": bool(raw.get("end"))}
    if mode == "keep_going" and not (saved["oldest"] or gaps):
        raise Bad("mode keep_going needs saved.oldest or a saved gap; run a normal sort first")
    return mode, saved, bool(library.get("reached"))


def next_bookmarks(mode, saved, reached, liked, window, more):
    """The bookmarks to save once this board is applied or skipped.

    Everything from the top of Liked Songs down to `oldest` has been on a board, except
    the `gaps`: stretches a normal run had to leave because it hit the scan cap or the
    window filled before reaching the last bookmark. keep going fills the newest gap
    first, then goes deeper. `end` means the bottom of Liked Songs has been reached."""
    covered = window[-1]["uri"] if more and window else (liked[-1]["uri"] if liked else None)
    done = reached and not more                    # this read covered everything to its stop
    nxt = {"newest": saved["newest"], "oldest": saved["oldest"],
           "gaps": [dict(g) for g in saved["gaps"]], "end": saved["end"]}
    if mode == "normal":
        if liked:
            nxt["newest"] = liked[0]["uri"]
        if saved["newest"] is None:                # first run
            nxt["oldest"] = covered
            nxt["end"] = done
        elif not done and covered:
            nxt["gaps"] = ([{"from": covered, "to": saved["newest"]}] + nxt["gaps"])[:3]
    elif nxt["gaps"]:
        if done:
            nxt["gaps"].pop(0)
        elif covered:
            nxt["gaps"][0]["from"] = covered
    else:
        if covered:
            nxt["oldest"] = covered
        nxt["end"] = done
    nxt["backlog"] = bool(nxt["gaps"]) or not nxt["end"] or bool(more)
    return nxt


def plan_id(plan):
    """Names this exact board: its date, its songs, and every pick on it with its tick.
    Re-scoring with other settings, or adding a judgment pick, gives a new id, so a
    board's saved ticks and its apply prompt can never be matched to a different board."""
    parts = [str(plan.get("settings"))]
    for s in plan.get("songs", []):
        parts.append(s.get("uri", ""))
        for p in s.get("picks") or []:
            if isinstance(p, dict):
                parts.append(f"{p.get('playlist')}/{p.get('rank')}/{p.get('checked')}/{p.get('basis')}")
    parts += [p.get("uri", "") for p in plan.get("playlists", []) if isinstance(p, dict)]
    digest = hashlib.sha1("|".join(parts).encode()).hexdigest()[:6]
    return f"{plan.get('date', '')}-{len(plan.get('songs', []))}-{digest}"


def score(library):
    settings, liked_uri, playlists, excluded, liked, mirrors = load(library)
    mode, saved, reached = load_saved(library)
    # A playlist that holds most of the likes read is a copy of Liked Songs (an old export,
    # a "Liked Songs Collection"), not a place the user sorted into. Counting it would make
    # every like look sorted, so it is set aside and named on the board.
    liked_set = {s["uri"] for s in liked}
    if len(liked_set) >= 20:
        for group in (playlists, excluded):
            for p in list(group):
                share = len(liked_set & {t["uri"] for t in p["tracks"]}) / len(liked_set)
                if share >= MIRROR:
                    mirrors.append({"uri": p["uri"], "name": p["name"], "share": round(share, 2), "found": True})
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
            # More shared songs, more certainty, with fast diminishing returns: one song is
            # suggestive, three is about as sure as artist evidence gets.
            strength = 1 - math.exp(-total / 1.0)                  # 1 song .63, 2 .86, 3 .95
            specific = max(n / spread[a["uri"]] for a, n in hits)  # 1.0 = only here
            # An artist spread across several playlists still counts, at a bit over half
            # weight; one found only here counts in full. Check changes with evals/holdout.py.
            base = strength * (0.55 + 0.45 * specific)
            # One shared song through a featured artist is thin: shown, not pre-ticked.
            thin = total == 1 and hits[0][0]["uri"] != artists[0]["uri"]
            nudge, bpm_reason = bpm_fit(song["bpm"], profiles[i])
            conf = max(0.0, min(0.97, base + nudge))
            if thin:                                   # after the nudge: tempo can't lift it
                conf = min(conf, settings["sure"] - 0.02)   # just under "sure": shown, never pre-ticked
            conf = round(conf, 2)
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

    more = len(fresh) - len(window)
    plan = {
        "id": "",
        "date": str(library.get("date", "")),
        "settings": settings,
        "liked_uri": liked_uri,
        "mode": mode,
        "playlists": [{"uri": p["uri"], "name": p["name"], "url": link(p["uri"]), "size": len(p["tracks"])}
                      for p in playlists],
        "songs": songs,
        "scanned": len(liked),
        "already_sorted": already,
        "hidden": hidden_count(library.get("hidden")),
        "more_new": more,
        # Saved only after the user applies or skips this board.
        "bookmarks": next_bookmarks(mode, saved, reached, liked, window, more),
        "mirrors": mirrors,
        "suggestions": [],
    }
    plan["id"] = plan_id(plan)
    return plan


def hidden_count(v):
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        raise Bad("hidden: a whole number")


def main(src, dst):
    try:
        library = json.loads(Path(src).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {src}: {exc}")
        return 1
    try:
        plan = score(library)
    except (Bad, KeyError, TypeError, ValueError, AttributeError) as exc:
        print(f"ERROR: library.json: {exc}. Fix it and run again.")
        return 1
    Path(dst).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    placed = sum(1 for s in plan["songs"] if s["picks"])
    sure = sum(1 for s in plan["songs"] if any(p["checked"] for p in s["picks"]))
    print(f"Wrote {dst}: plan {plan['id']}. {plan['scanned']} likes read, {plan['already_sorted']} already in a "
          f"playlist, {len(plan['songs'])} new on this board ({plan['more_new']} more new after it). "
          f"{placed} have an artist pick ({sure} pre-ticked); judge the other {len(plan['songs']) - placed}.")
    for m in (m for m in plan["mirrors"] if m.get("found")):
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
