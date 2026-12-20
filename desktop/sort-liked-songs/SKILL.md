---
name: sort-liked-songs
description: >-
  Sorts a user's Spotify Liked Songs into the playlists they already made, through
  Claude's Spotify connector. Finds the newest likes that aren't in any of their
  playlists yet, proposes a home for each from their own sorting (a playlist that already
  holds the artist) or a labelled guess, and shows a review board. Adds only the moves
  they approve; songs stay liked, and undo is available. Use for "sort my liked songs",
  "organize my Spotify likes", "where do my new likes go", "file my hearts into my
  playlists", "clean up my liked songs". Not for building a new playlist from a mood or
  prompt, playback, unliking, deduplicating a playlist, or other music services.
license: MIT
compatibility: "Needs Claude's Spotify connector with playlist changes allowed, and code execution (Python 3, standard library only)."
metadata:
  side_effects: "true"
  trigger: "Sorting or organizing Spotify Liked Songs into existing playlists, or asking where new liked songs belong."
  tags: "spotify, music, playlists, liked-songs, playlist-organizer, liked-songs-organizer, organize, automation"
  author: "mostafa-drz"
  bundle: "everyday-assistant"
---

# Sort liked songs

You hit ♥ on a song in two seconds; finding the right playlist for it never happens. This
skill does that part. It reads your newest Liked Songs, keeps the ones that aren't in any
of your playlists yet, and proposes a home for each **from your own sorting**: a playlist
that already holds that artist is the strongest signal there is. It shows every proposed
move on one review board, with the reason and a confidence, and adds **only what you
approve**. Songs stay in Liked Songs; the skill never unlikes, deletes or reorders.

Needs the **Spotify connector** and **code execution**. No Spotify tools: say to connect
Spotify under claude.ai → Settings → Connectors, allowing playlist changes, and stop.
Tools present but no `get_collection_items` or `add_playlist_items`: say this connector
can't sort playlists and stop. `python3` can't run: say the scripts need code execution,
to turn it on in Settings, and stop; never score by hand. One reference, **read it every run**:
[`connector.md`](./references/connector.md) (how to read the library, the judgment
rubric, apply and undo). Data shape: [`evals/example-plan.json`](./evals/example-plan.json).
Defaults: [Configuration](#configuration).

Paths like `scripts/score.py` are relative to this skill's folder (`${CLAUDE_SKILL_DIR}`
in Claude Code). Write library.json, plan.json and board.html in a scratch folder (the
sandbox on claude.ai; a temp dir such as `$TMPDIR/sort-liked-songs/` in Claude Code),
never in the user's project: they hold playlist names and ids.

---

## The flow

```
Sort progress:
- [ ] 0. Settings: the chat, then the saved line, then Configuration
- [ ] 1. Playlists: own + editable, gathered in rounds; confirm once
- [ ] 2. Read: Liked Songs page 1, the playlists, then likes to the bookmark → library.json
- [ ] 3. Score: score.py → plan.json; judge the songs with no pick
- [ ] 4. Validate → render the board → stop and wait
- [ ] 5. Apply exactly the approved moves, verify, report with undo, then save bookmarks
```

### 0. Settings

Look for the line starting **"sort-liked-songs settings:"** (in memory; in Claude Code,
in `~/.claude/skills/sort-liked-songs/preferences.md`): targets, excluded playlists,
window, thresholds, the newest and oldest bookmarks. **What the user says in this chat
wins, then the saved line, then [Configuration](#configuration).** First run with no
saved line: one sentence on what will happen and that nothing changes without approval,
then go; don't run a setup wizard.

### 1. Playlists

Follow [`connector.md`](./references/connector.md#playlists): no single call lists every
playlist, so gather them in rounds of searches and catalog lookups until nothing new
turns up, then keep the ones the user **owns and can edit**, minus Liked Songs itself.
With saved targets, use those, and raise any new playlist the reads turn up as a
question, not silently. **First run**: show the list once (quick pick up to 8, a
numbered message beyond) with dated, scratch, empty and Liked-Songs-copy playlists
pre-unticked ("Road trip May 25", "Test", "My Playlist #12"); unticked ones become
excluded. **No playlists of their own**: say so and offer
[new-playlist ideas](./references/connector.md#new-playlist-ideas) instead of a board.

### 2. Read

Following [`connector.md`](./references/connector.md#reading), `page_size` 60 always:

1. **Liked Songs page 1.** If its newest song is the saved `newest` bookmark, nothing is
   new: say so in one line (mention **keep going** if older likes remain) and stop.
2. Every target and excluded playlist, up to 3 pages (180 tracks) each: the evidence
   and the membership check. Never read mirrors (copies of Liked Songs).
3. The rest of Liked Songs, newest first, to the `newest` bookmark or the scan cap. For
   **keep going**, skip step 1 and page to where the saved line says to resume (a gap
   first, else past `oldest`). Short pages are normal: licensing hides some tracks;
   count them as `hidden`. Keep a run near 1,000 tracks read in all.

Write `library.json` in the [compact shape](./references/connector.md#libraryjson):
playlist tracks as one-line strings, every like read as an object, plus `mode`, the
`saved` bookmarks and `reached` (did the read get to its stop point before the cap).
Never invent a URI; copy only ones the connector returned.

### 3. Score, then judge

1. `python3 scripts/score.py library.json plan.json`. It drops likes already in any of
   the user's playlists, keeps the newest 50 new ones, scores them by **artist
   evidence** (deterministic), marks close calls, and records the bookmarks. Pass on any
   NOTE it prints in one line.
2. For each song left **without a pick**, decide from the playlist names, the songs each
   already holds, and the music itself whether one playlist clearly fits, following the
   [judgment rubric](./references/connector.md#judgment). Add it with
   `basis: "judgment"`, within the [judgment caps](#configuration), and a reason the
   user can check ("Old Tehran Radio: a 1970s recording").
   Unsure stays unplaced. A wrong home is worse than no home.
3. Never lift an artist-based pick by judgment; you may **lower** one and say why
   (a Christmas song by an artist from the workout list).
4. When several unplaced songs clearly belong together and nothing fits them, add up to
   three [new-playlist ideas](./references/connector.md#new-playlist-ideas) to
   `suggestions`. Never created unless the user asks.

### 4. Validate, render, wait

1. `python3 scripts/validate_plan.py plan.json library.json`. Fix every ERROR and re-run.
   On success it stamps the final plan id; use that id from here on.
2. **With artifacts**: one HTML artifact, the contents of
   [`assets/board-template.html`](./assets/board-template.html) with its
   `<script id="plan-data">` contents replaced by the output of
   `python3 scripts/render_board.py plan.json --data`.
   **Without artifacts**: `python3 scripts/render_board.py plan.json board.html` and share
   the file, or list the moves in chat as `1a Song → Playlist (92%)`.
3. Two lines: how many moves are pre-ticked, split by basis ("9 pre-ticked: 7 from your
   sorting, 2 Claude's guesses (4, 11)"), and the one call most worth a look. Tell
   the user to tick or untick on the board and paste the **apply prompt**, say "apply"
   for the pre-ticked set, or "skip these". **Then stop.** Never apply in the same turn,
   and save no bookmark yet.

### 5. Apply, verify, report

Only after the user approves in the chat, and only the moves they named. The plan id
must match a board shown in this chat. A bare "apply" first repeats the moves in one
line, with the same split by basis. Then follow
[`connector.md` → Apply](./references/connector.md#apply) step by step: re-read, add
only what's missing, verify, report per playlist with a copyable **undo receipt**, then
save the plan's bookmarks ([saved state](./references/connector.md#saved-state)).
"skip these" saves the bookmarks and adds nothing. **"undo"** follows
[Undo](./references/connector.md#undo).

---

## Rules

- **Approval before any write.** The board and the chat show the plan; Spotify changes
  only after the user says so, and only for the moves they named.
- **Never destructive.** No unliking, no removing from playlists (except an undo the user
  asked for), no reordering, no editing playlist details, no new playlists unless the
  user asks for one.
- **Own playlists only.** Never add to a playlist the user doesn't own, even if editable.
- **Every pick has a reason the user can check.** Artist overlap counts real songs;
  judgment says what it's based on and is labelled "Claude's guess" on the board.
- **Unknown stays unplaced.** No fit is a fine answer.
- **Read-only until step 5.** Reading and scoring never touch the library.

## Conventions

**`help`**: one sentence on what this does, whether the Spotify connector is connected,
the current settings, and the things to say: "sort my likes", "keep going", "apply",
"skip these", "undo", "stop", "make playlist idea 1", `config`, `reset`.

**`config`**: change settings in one round, showing current values: target and
excluded playlists, window size, second playlist on or off. (The `sure`, `maybe`,
`second` and `close` thresholds change only when the user names one.) Save them as one
"sort-liked-songs settings:" line in the
[saved-state format](./references/connector.md#saved-state), replacing the old one: in memory on claude.ai
and Desktop, in `~/.claude/skills/sort-liked-songs/preferences.md` in Claude Code.

**`reset`**: says what will be forgotten, then removes the "sort-liked-songs settings:"
line (targets, bookmarks, any changed thresholds), going back to [Configuration](#configuration);
the next run starts from the newest likes again. It never touches Spotify or anything
else in memory.

**Tone**: like a friend with good ears tidying your record shelf. One line to open, the
board, two lines to close.

## Configuration

Defaults. Saved settings live in memory as one line, "sort-liked-songs settings: …".
**What you say in the chat beats saved settings, which beat these defaults.**

- window: up to 50 new songs per run; scan cap 300 likes per read; playlists read up to
  180 tracks each
- sure (pre-ticked): 0.60 · maybe (shown, unticked): 0.35
- second playlist: on, only at 0.72 or more ("clearly fits both")
- close call (left unticked): top two playlists within 0.10
- targets: confirmed once on the first run; dated, scratch and empty playlists start unticked
- language: the conversation's

Fixed, and the validator enforces them:
- at most two playlists per song, only playlists in the plan
- judgment picks capped at 0.75, labelled, and pre-ticked only at 0.70 or more
- a close call is never pre-ticked; Liked Songs is never a target
- every pick has at least one reason
- at most 200 songs per board
