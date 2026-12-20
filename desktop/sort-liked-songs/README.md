# sort-liked-songs

Your Spotify Liked Songs, sorted into the playlists you already made. An
[Agent Skill](https://agentskills.io) for Claude that reads your new likes, finds where
each one belongs, shows you every move with the reason, and adds only what you approve.

![The review board: 12 new likes, 5 sure and 3 to check, each with its playlist, a confidence and the reason](../../docs/images/sort-liked-songs-board.png)

> **Status: draft (v0).** The scoring, validation and board are tested locally, and the
> whole flow ran end to end on a real library of about 1,300 likes through Claude's
> Spotify connector: read, score, board, then four approved songs added to three
> playlists and checked in place. Undo was tested on a scratch playlist (add, then
> remove). The scenarios in [`evals/evals.json`](./evals/evals.json) are the acceptance
> test for each change.
> Not affiliated with or endorsed by Spotify.

## The problem

Hitting ♥ takes a second. Filing the song into the right playlist never happens, so
Liked Songs grows into a pile of hundreds or thousands while your playlists stay small.
Spotify can add a selection to one playlist, but deciding where each song belongs is
still on you, and its Genre and Mood filters only change the view.

| what usually goes wrong | how this skill handles it |
|---|---|
| Sorting tools make **new** genre or month playlists you didn't ask for | It fills the playlists **you** made. New-playlist ideas are suggestions only |
| Genre tags are coarse or missing, and audio features were cut off for new apps in 2024 | The strongest evidence is your own sorting: a playlist that already holds the artist. Claude judges the rest from what each playlist holds, and labels it a guess |
| Tools change your library straight away | A review board first. Nothing changes until you paste the apply prompt or say "apply" |
| Running it again adds duplicates | Each playlist is re-read in full before adding, and songs it already holds are skipped. Likes already in the playlists it reads (yours) are left off the board |
| No way back | Songs stay in Liked Songs. In the same chat, "undo" removes exactly what it added |
| Needs a developer app, API key, or Premium for a script | Uses Claude's Spotify connector: connect once, nothing to set up |

## How it works

```
your playlists ──► read every track (the evidence + duplicate check)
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
              re-read, add (skip duplicates) ──► verify ──► report + undo
```

**Measured on one real library.** The test: take each song that's already in one of the
owner's themed playlists, hide it, and ask the scorer where it goes. Of 92 songs, the
scorer placed 39 and left the rest for judgment; it pre-ticked 36, and 33 of those were
the playlist the owner had chosen (about 9 in 10). Two near-ties came out as unticked
close calls. That checks the artist step only, on one person's small playlists; Claude's
judgment step isn't scored by it. On the same library, shared artists placed just 18 of
118 unsorted likes, because playlists of 10 to 30 songs are thin evidence, so most of
the work there is judgment, which is why those picks are labelled and capped.

## What you get

- **A review board**: how many new likes have a home, a bar per playlist, and every song
  with its proposed playlist, a confidence, *your sorting* or *Claude's guess*, and the
  reasons. Filter to *sure*, *check these* or *no home*. Light and dark, phone first.
- **One apply prompt**: tick what you want, copy, paste in the chat. Or just say
  "apply", or edit in words ("apply, but put 12 in Run Club 170").
- **A report** per playlist with links (added, already there, failed) and **undo** in
  the same chat.
- **New-playlist ideas** when your likes form a group nothing fits ("15 melodic techno
  tracks"). Created only if you ask.
- **Bookmarks**, saved once you apply or skip a board, so next time it starts where it
  stopped, and **keep going** to work through a backlog 50 at a time.

## Install

**claude.ai / Claude Desktop** (Pro, Max, Team or Enterprise; the general steps, with
pictures, are in [the desktop guide](../README.md#install-a-skill)):

1. Get `sort-liked-songs.zip`: from the
   [latest release](https://github.com/mostafa-drz/claude-skills/releases/latest) once
   it's published there, or build it with `make dist` (it lands in `dist/`).
2. Turn on **code execution** in Settings → Capabilities.
3. Upload the zip where your app lists skills (**Customize → Skills**, or Settings →
   Capabilities → Skills in older versions).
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
| [`evals/`](./evals) | scenarios and a sample plan (made-up playlists) |

Standard-library Python only. MIT.
