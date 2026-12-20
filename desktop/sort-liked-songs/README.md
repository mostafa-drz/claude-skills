# Sort Spotify Liked Songs into your own playlists, with Claude

**sort-liked-songs** is an [Agent Skill](https://agentskills.io) for Claude. It reads your
new likes, finds where each one belongs among the playlists you already made, shows you
every move with the reason, and adds only what you approve.

![The review board: 12 new likes, 5 sure and 3 to check, each with its playlist, a confidence and the reason](./assets/board-preview.png)

> **Tested, December 2026.** The whole flow ran on a real library of about 1,300 likes
> through Claude's Spotify connector: read, score, board, then four approved songs added
> to three playlists and checked in place, with undo tested on a scratch playlist. The
> scripts have regression tests (`make test`), and the scenarios in
> [`evals/evals.json`](./evals/evals.json) are the acceptance test for each change.
> Not affiliated with or endorsed by Spotify.

## The problem

Hitting ♥ takes a second. Filing the song into the right playlist never happens, so
Liked Songs grows into a pile of hundreds or thousands while your playlists stay small.
Spotify can add a selection to one playlist, and in some markets it turns filtered likes
into a new playlist, but it doesn't file likes into the playlists you made.

| what usually goes wrong | how this skill handles it |
|---|---|
| Sorting tools make **new** genre or month playlists you didn't ask for | It fills the playlists **you** made. New-playlist ideas are suggestions only |
| Genre tags are coarse or missing, and audio features were cut off for new apps in 2024 | The strongest evidence is your own sorting: a playlist that already holds the artist. Claude judges the rest from what each playlist holds, and labels it a guess |
| Tools change your library straight away | A review board first. Nothing changes until you paste the apply prompt or say "apply" |
| Running it again adds duplicates | Each playlist is re-read in full before adding, and songs it already holds are skipped. Likes already in your playlists are left off the board (for playlists over 180 songs, only the first and last pages are checked) |
| No way back | Songs stay in Liked Songs. Every apply ends with an undo receipt; paste it in any chat to take those songs back out |
| Scripts need a developer app and API key (and, as of 2026, the owner's Premium) | Uses Claude's Spotify connector: connect once, nothing to set up |

## How it works

```
your playlists ──► read up to 180 tracks each (the evidence + duplicate check)
Liked Songs ─────► newest first, to last run's bookmark; 50 new songs per board
                              │
             score.py: artist overlap, weighted by how specific
             the artist is to each playlist; tempo only nudges
                              │
             Claude judges the songs with no artist evidence:
             theme, scene, era, tempo; capped at 75%, labelled,
             pre-ticked only at 70% or more
                              │
        validate_plan.py ──► review board ──► you tick, then "apply"
                                                     │
              re-read, add (skip duplicates) ──► verify ──► report + undo receipt
```

**Why it works this way.** Preview before apply, because a wrong song in a playlist you
care about is worse than no song. Every pick carries a reason you can check and says
whether it comes from *your sorting* or is *Claude's guess*. Guesses are capped, close
calls are never ticked for you, and the board has no "tick everything" button. The
apply prompt names a plan id hashed from the exact picks, so a stale or edited board
can't be applied by mistake.

## Measured

The test ([`evals/holdout.py`](./evals/holdout.py), run it on your own library): take
each song that's already in one of the owner's playlists, hide it, and ask the scorer
where it goes. On one real library with 12 target playlists:

- 102 songs held out; the scorer placed 46 by artist (45%, 95% CI 36–55%) and left the
  rest for Claude's judgment.
- It pre-ticked 42, and 35 of those were a playlist the owner had chosen: **83%**
  (95% CI 69–92%). Three near-ties came out as unticked close calls.
- Leaving out the four playlists with fewer than 5 songs (`--min-tracks 5`) raised that
  to 36 of 40 (90%, CI 77–96%): thin playlists are thin evidence.

That checks the artist step only, on one person's library. Claude's judgment step isn't
scored by it, and on the same library shared artists placed just 18 of 118 unsorted
likes, so most of the work there is judgment. That's why those picks are labelled,
capped and left for you to tick.

## What you get

- **A review board**: how many new likes have a home, a bar per playlist, and every song
  with its proposed playlist, a confidence, *your sorting* or *Claude's guess*, and the
  reasons. Filter to *sure*, *check these* or *no home*. Light and dark, phone first.
- **One apply prompt**: tick what you want, copy, paste in the chat. Or say "apply", or
  edit in words ("apply, but put 12 in Run Club 170"). "stop" halts mid-apply.
- **A report** per playlist with links (added, already there, failed) and an **undo
  receipt**.
- **New-playlist ideas** when your likes form a group nothing fits ("15 melodic techno
  tracks"). Created only if you ask.
- **Bookmarks**, saved once you apply or skip a board, so next time it starts where it
  stopped, and **keep going** to work through a backlog 50 at a time.

## What it reads, stores and sends

- **Reads** your Liked Songs and your own playlists, only through Claude's Spotify
  connector.
- **Writes** only the moves you approve, as additions to playlists you own. It removes
  songs only when you ask for an undo. It never unlikes, reorders, renames, or changes
  playback settings.
- **Stores** one settings line in Claude's memory (in Claude Code,
  `~/.claude/skills/sort-liked-songs/preferences.md`): your target and excluded
  playlists, with their names and ids, and the bookmarks. `reset` forgets it.
- **Temporary files** (`library.json`, `plan.json`, `board.html`) stay in the sandbox or
  a temp folder.
- **Sends** nothing anywhere else. The board makes no network calls.

## Install

Needs Claude with the **Spotify connector** (offered on Claude Free, Pro and Max) and
**code execution**. Skills work on every Claude plan. On Team and Enterprise, an owner
may need to allow skills and code execution first.

**claude.ai / Claude Desktop** (the general steps, with pictures, are in
[the desktop guide](../README.md#install-a-skill)):

1. Get `sort-liked-songs.zip`: from the
   [latest release](https://github.com/mostafa-drz/claude-skills/releases/latest) once
   it's published there, or build it with `make dist` (it lands in `dist/`).
2. Turn on **code execution** in your settings.
3. Upload the zip: **Customize → Skills → + → Upload a skill**, or, if your sidebar
   shows Plugins, **Plugins → Add → Upload**.
4. Connect **Spotify** under Settings → Connectors, allowing it to change playlists.

**Claude Code**: `npx skills add mostafa-drz/claude-skills -s sort-liked-songs`, or the
whole bundle with `/plugin install everyday-assistant --marketplace mostafa-drz/claude-skills`.
It needs the Spotify connector available in that session.

Then: *"sort my liked songs"*.

## Files

| file | what it is |
|---|---|
| [`SKILL.md`](./SKILL.md) | the flow Claude follows |
| [`references/connector.md`](./references/connector.md) | what the connector can and can't see, the judgment rubric, apply and undo rules |
| [`scripts/score.py`](./scripts/score.py) | finds the new likes, then deterministic artist and tempo scoring |
| [`scripts/validate_plan.py`](./scripts/validate_plan.py) | the rules every plan must pass, checked against what was read |
| [`scripts/render_board.py`](./scripts/render_board.py) + [`assets/board-template.html`](./assets/board-template.html) | the review board |
| [`evals/`](./evals) | scenarios, trigger queries, regression tests, the holdout check, and a sample plan (made-up playlists) |

Standard-library Python only. MIT.
