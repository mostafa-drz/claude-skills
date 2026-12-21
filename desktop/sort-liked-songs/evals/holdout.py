#!/usr/bin/env python3
"""Leave-one-out check of the artist step on your own library.

Usage:  python3 evals/holdout.py library.json [--min-tracks N]

Takes a library.json the skill wrote (its "playlists", "mirrors" and "liked"). For every song
already in one of those playlists, it hides that song, asks score.py where it goes, and
checks the answer against the playlist the owner chose. Playlists in "mirrors", and any
that score.py would set aside as a copy of Liked Songs, are left out; --min-tracks N
also leaves out playlists with fewer than N songs. Prints aggregates only, never a
song or playlist name, so the output is safe to share. The skill never runs this.

What it measures: the artist step alone (score.py). Claude's judgment picks need a
person or a blind judge to check; see README "Measured".
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import score  # noqa: E402


def wilson(k, n, z=1.96):
    """95% interval for k out of n, as whole percentages."""
    if not n:
        return (0, 0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round((c - m) / d * 100), round((c + m) / d * 100))


def main(path, min_tracks=1):
    lib = json.loads(Path(path).read_text(encoding="utf-8"))
    mirrors = {score.uri("playlist", m["uri"]) for m in lib.get("mirrors") or [] if isinstance(m, dict)}
    liked = {score.uri("track", s["uri"]) for s in lib.get("liked") or [] if isinstance(s, dict) and s.get("uri")}
    raw = []
    for p in lib.get("playlists", []):
        tracks = p.get("tracks") or []
        if len(tracks) < max(min_tracks, 1) or score.uri("playlist", p["uri"]) in mirrors:
            continue
        ids = {score.parse_track(t, "track")["uri"] for t in tracks}
        if len(liked) >= 20 and len(liked & ids) / len(liked) >= score.MIRROR:
            continue                                  # score.py would treat it as a copy
        raw.append(p)
    parsed = [{"uri": score.uri("playlist", p["uri"]), "name": f"p{i}",
               "tracks": [score.parse_track(t, "track") for t in p["tracks"]]} for i, p in enumerate(raw)]
    home = {}
    for p in parsed:
        for t in p["tracks"]:
            home.setdefault(t["uri"], set()).add(p["uri"])

    n = placed = top_right = close = ticked = ticked_right = 0
    bands = {}                                        # confidence band -> [right, total]
    seen = set()
    for p in parsed:
        for t in p["tracks"]:
            if t["uri"] in seen or not t["artists"]:
                continue
            seen.add(t["uri"])
            n += 1
            others = [{"uri": q["uri"], "name": q["name"],
                       "tracks": [{"uri": x["uri"], "artists": x["artists"], "bpm": x["bpm"]}
                                  for x in q["tracks"] if x["uri"] != t["uri"]]} for q in parsed]
            song = {"uri": t["uri"], "name": "held-out",
                    "artists": [{"name": a, "uri": a} for a in t["artists"]], "bpm": t["bpm"]}
            picks = score.score({"date": "2000-01-01", "playlists": others, "liked": [song]})["songs"][0]["picks"]
            if not picks:
                continue
            placed += 1
            right = picks[0]["playlist"] in home[t["uri"]]
            top_right += right
            band = f"{int(picks[0]['confidence'] * 10) / 10:.1f}"
            bands.setdefault(band, [0, 0])
            bands[band][0] += right
            bands[band][1] += 1
            close += any(x["rank"] == "alt" for x in picks)
            on = [x for x in picks if x["checked"]]
            if on:
                ticked += 1
                ticked_right += any(x["playlist"] in home[t["uri"]] for x in on)

    lo, hi = wilson(ticked_right, ticked)
    clo, chi = wilson(placed, n)
    print(f"held out {n} songs from {len(parsed)} playlists")
    print(f"placed by artist: {placed} ({placed / max(n, 1):.0%}, 95% CI {clo}-{chi}%); "
          f"top pick right {top_right}; close calls {close}")
    print(f"pre-ticked: {ticked}, right {ticked_right} -> precision {ticked_right / max(ticked, 1):.0%} "
          f"(95% CI {lo}-{hi}%)")
    print("by confidence band (top pick right / placed):")
    for b in sorted(bands, reverse=True):
        r, t = bands[b]
        print(f"  {b}-{float(b) + 0.1:.1f}: {r}/{t}")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    n = 1
    if len(args) == 3 and args[1] == "--min-tracks" and args[2].isdigit():
        n = int(args[2])
    elif len(args) != 1:
        print(__doc__.strip().splitlines()[2])
        raise SystemExit(2)
    raise SystemExit(main(args[0], n))
