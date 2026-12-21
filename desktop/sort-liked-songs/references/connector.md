# Reading, judging and writing with the Spotify connector

How this skill uses Claude's Spotify connector, what it can and can't see, and the rules
for the one step that writes. Measured on a real library in December 2026; where the
connector's behaviour is inferred rather than documented, it says so.

Contents: [What the connector gives](#what-the-connector-gives) ·
[Playlists](#playlists) · [Reading](#reading) · [What's new](#whats-new) ·
[library.json](#libraryjson) · [Judgment](#judgment) · [New-playlist ideas](#new-playlist-ideas) ·
[Apply](#apply) · [Undo](#undo) · [Saved state](#saved-state)

---

## What the connector gives

These are the Spotify connector's tools, written bare below. Claude may show them as
`Spotify:get_collection_items`, or `mcp__Spotify__get_collection_items` in Claude Code.

| need | tool | notes |
|---|---|---|
| find Liked Songs | `search` "my liked songs" | returns a playlist named **Liked Songs** owned by the user. Use that URI; never a look-alike such as "Liked Songs (copy)", and never hardcode one |
| list the user's playlists | `search`, `query_catalog` | **no single call lists them all**: search stops at 20 with no cursor. See [Playlists](#playlists) |
| read a playlist or Liked Songs | `get_collection_items` | `page_size` at most **60**; keep the same size when passing `next_cursor`. Use the items only when `status` is `READY` |
| track fields | (in the items) | `uri`, `name`, `creators[]` (artist name + uri), `parent` (album), `bpm`, `playback.duration_ms`, `playback.content_ratings` (`EXPLICIT`) |
| add to a playlist | `add_playlist_items` | up to 100 URIs per call; appends unless `position` is given |
| remove from a playlist | `remove_playlist_items` | up to 100; removes **every** copy of each track. Undo only |
| make a playlist | `create_playlist` | only for a [new-playlist idea](#new-playlist-ideas) the user asked for; never `generate_playlist` |

**Not available anywhere**: the date a song was liked, genres, release year, language,
popularity, playlist descriptions, audio features. Genre, language and era come from
Claude's own knowledge of the artists and titles, and from what each playlist already
holds. Spotify retired audio features for new apps in November 2024, which is what broke
most older sorting tools; this skill doesn't need them.

## Playlists

Gather candidates in rounds until a round finds nothing new (at most three rounds):

1. `search` with `limit: 20`: "my playlists", "playlists I created", "my oldest
   playlists". Union the results by URI. `search` and `query_catalog` both **require**
   `language`: the user's locale as a BCP 47 tag ("en-US", "fa-IR"); write the search
   words in the user's language.
2. `query_catalog` with `entity_types: ["COLLECTION"]` for each distinctive word in the
   playlist names found so far, plus generic words ("mix", "vibes", "chill", "party",
   "workout", "favourites") and the obvious themes of the newest likes. On one library
   this found 33 owned playlists where search found 16.
3. Any playlist links the user pasted.

Keep a playlist when `can_edit_items` is `true` **and** `library_status` is
`NOT_SAVEABLE` (that's how the user's own playlists read; followed ones are `SAVED` and
not editable). Drop Liked Songs itself: it is editable too. Don't compare creator names
across tools: `search` shows the display name, `get_entity` the account handle.

**None left**: say the user has no playlists of their own to sort into, in one or two
lines, and offer [new-playlist ideas](#new-playlist-ideas) from the newest likes. No board.

**First run, or when the user says "playlists changed"**: show the list once so the user
confirms the targets, pre-ticked except:

- empty playlists;
- dated or one-off names: a month or a year in the name ("Road trip May 25",
  "Party 14 Feb", "2023"), "Test", "My Playlist #N", "New Playlist";
- copies of Liked Songs: "Liked", "Likes", "Collection", "Backup" or "Export" in the
  name. These are **mirrors**, not excluded: ask once, then list them under `mirrors`
  in library.json and the saved line, and never read them again. `score.py` also sets
  aside any playlist holding 80% or more of 20+ likes read;
- names that are a person ("For Sam"), unless the user says otherwise;
- playlists Spotify fills and refreshes for the user (AI or Prompted Playlists), when
  recognisable: a refresh would replace the songs added.

Small but thematic playlists stay ticked: "Old Tehran Radio" with one song is a fine
target, because its name says what belongs there. Other unticked playlists become
**excluded**: not targets, but their songs still count as sorted. Mirrors are neither.

With up to 4 candidates, use the quick-pick tool. With 5 to 8, ask in two rounds of 4.
With more, one numbered message ("reply with the numbers to leave out, or 'ok'"), the
pre-unticked ones marked. Save the answer in the [saved state](#saved-state).

## Reading

- `page_size: 60` always. Follow `next_cursor` until it's absent. **A short page is
  normal**, not the end: tracks hidden for licensing take a slot but aren't returned. The
  response's `explanations` carries `RESULTS_FILTERED_LICENSING` with an `affected_count`;
  add those up as `hidden`, only on pages read in full. On one library, 30 of the first
  180 likes were hidden.
- **`status`**: use a response's items only when it is `READY`. `GENERATION_IN_PROGRESS`
  means Spotify is still building that playlist: retry a few times as the tool asks
  (2, 4, 8 seconds), then skip it this run with a one-line note that its songs aren't
  checked this time. `FAILED`: say so and leave it out.
- **Normal run: Liked Songs page 1 first.** If its newest song is the saved `newest`
  bookmark, nothing is new on top: say so in one line, add "say **keep going** for older
  likes" when the saved line has `backlog=yes`, and stop before reading any playlist.
  keep going skips this check.
- Then each target and excluded playlist, **at most 3 pages (180 tracks)** each: that's
  plenty of evidence, and it keeps a run near 20 to 30 calls. For a bigger playlist, read
  its first and last page and say in the closing line that its duplicate check is
  partial; apply re-reads every touched playlist in full before adding anything.
- **Budget**: everything a read returns lands in the conversation, about 0.8 KB per
  track. Keep a run to roughly 1,000 tracks read in total (playlists plus likes). With
  many big playlists, read fewer pages of the largest ones rather than skipping any.
- Then the rest of Liked Songs, newest first: **page 1 is the newest likes**. That's
  inferred from the content (recent releases first, old catalogue last), not documented,
  so the bookmark is a convenience; the membership check is the real guard.
- Don't echo raw responses back into the conversation. Pull out the fields
  [library.json](#libraryjson) needs and move on. A full read of a 1,300-song Liked Songs
  is about 22 calls and over a megabyte of output; this skill reads only as far as it needs.

## What's new

A like is **new** when it is in none of the user's own playlists (targets **and**
excluded ones: the user already placed it). `score.py` does that check; the agent only
decides how far to read.

**Normal run**: read newest first and stop at the saved `newest` bookmark (on a first
run, the end of Liked Songs) or the scan cap (default 300 likes), whichever comes first.
`liked` in library.json holds every like read above the bookmark; the script keeps the
newest 50 new ones for the board and counts the rest as `more_new`.

**keep going**: when the saved line has a gap, page down to the gap's `from` song and
read from just after it to its `to` song; otherwise page past the saved `oldest` and
read on toward the end. Count the scan cap from the start point. `liked` holds only the
likes read after the start point.

Either way, set `"reached": true` in library.json when the read got to its stop point
(the bookmark, the gap's end, or the end of Liked Songs) and `false` when the scan cap
stopped it first, and copy the saved bookmarks into `saved`. `score.py` then works out
exactly what to save next, gaps included, so no part of Liked Songs is skipped.

**A bookmark that isn't found** (the song was unliked): normal run, read to the scan cap
and say the bookmark was lost; keep going, say so and offer a normal run instead. Either
way the membership check still keeps sorted songs off the board; only songs left
unplaced before can come back. The saved line keeps each bookmark's song name too, so
the message can say which one.

**Backlog**: when `bookmarks.backlog` is true, say "older likes still aren't in a
playlist; say **keep going** for the next 50", with a number only when it was counted
(`more_new`, or "at least N" for likes read but not shown), never a guessed total.

## library.json

The agent writes this; `score.py` turns it into plan.json. Playlist tracks are compact
lines, `"<track id> <artist id>,<artist id> <bpm>"`, so a 180-track playlist is a few
kilobytes. Bare 22-character ids or full URIs both work, in both scripts.

```json
{"date": "2026-12-20",
 "liked_uri": "spotify:playlist:…",
 "hidden": 7,
 "settings": {"window": 50, "sure": 0.6, "maybe": 0.35, "second": 0.72, "second_on": true, "close": 0.1},
 "playlists": [{"uri": "spotify:playlist:…", "name": "Desert House",
                "tracks": ["3FvZPV0WN1fjWxlkm754SD 7i1Ak0eazvEl1VMtUQytdH 124", "…"]}],
 "excluded":  [{"uri": "spotify:playlist:…", "name": "Road trip May 25",
                "tracks": ["0xwkZlqjlnG8nfv8JK4xFI", "…"]}],
 "mirrors":   [{"uri": "spotify:playlist:…", "name": "Liked Songs Backup"}],
 "mode": "normal",
 "saved": {"newest": "spotify:track:…", "oldest": "spotify:track:…", "gaps": [], "end": false},
 "reached": true,
 "liked": [{"uri": "spotify:track:…", "name": "For the Music", "album": "For the Music",
            "bpm": 130, "explicit": false,
            "artists": [{"name": "Bart Skils", "uri": "spotify:artist:…"}]}]}
```

`liked` is newest first and holds every like read, sorted or not: the script filters,
counts `already_sorted`, applies the window, builds the links and works out the next
bookmarks. Saved settings go in `settings`, saved bookmarks in `saved` (empty on a
first run); anything left out uses the defaults. A like needs at least one artist with
a name and URI.

## Judgment

`score.py` places a song only when the user's own sorting says so: a target playlist
already holds one of its artists. On a library where most likes are unsorted, that's a
minority. For the rest, Claude decides, and labels it a judgment.

For each song without a pick, look at every target's **name** and the **songs it
holds** (artists, titles, tempo), then ask: would the user, seeing this song in that
playlist, think "yes, obviously"?

- **Place it** when the playlist's theme plainly covers it: language or scene ("Late Train
  Rap" ← a Tehran rap track), genre and tempo ("Desert House" ← a
  124 BPM Afro-house track), era ("Old Tehran Radio" ← a 1970s recording).
- **Confidence**: toward the cap when theme and the playlist's songs both agree; well
  below it (0.45–0.6) when only the name suggests it; lower than that, don't place it.
  The cap, and the line for pre-ticking, are in SKILL.md
  [Configuration](../SKILL.md#configuration); the validator enforces both. The user's
  own sorting is better evidence than a name.
- **Sibling playlists** (two lists with the same theme, such as "Persian Pop" and
  "Persian Love Stories"): judgment can't tell them apart from a name, so pick neither
  unless the songs they hold make the difference plain; otherwise make it a close call,
  both unticked, with `rank: "alt"` on the second.
- **Reason**: say what it's based on, checkable by the user: "Persian rap, like the 12
  songs already here", "house at 124 BPM; this list is house and Afro-house". Never
  claim a fact you're unsure of (a release year, a genre label for an artist you don't
  know). If you don't recognise the artist, say so and leave it unplaced.
- **Second playlist**: only when both are a clear fit (at `second` or more), e.g. a Persian
  house remix of a 1970s vocal for both "Desert House" and "Old Tehran Radio".
- **Lower, never raise**, an artist-based pick that's wrong for the playlist's mood (the
  artist's Christmas single in their workout list), with a reason.
- **A wrong home is worse than no home.** Unplaced songs stay liked and cost nothing.

## New-playlist ideas

When several unplaced songs clearly belong together and no target fits them (eight
melodic-house tracks and no house playlist), add up to **three** `suggestions` to
plan.json: a name, the song numbers (1-based, as on the board), and why. The board shows
them under the songs. Nothing is created unless the user asks ("make playlist idea 1"):
show the name and songs once and ask, then `create_playlist` (private), add the songs
with `add_playlist_items`, and report the link with an undo receipt in the same
format as [Apply](#apply). Never `generate_playlist`: it picks its own songs. Keep the new playlist's URI in the chat: undo for an idea means
removing those songs from it; the empty playlist stays, and the user deletes it in
Spotify if they want, since this skill never deletes.

## Apply

Only after the user approves in the chat. The approval names the moves: the board's
prompt (`sort-liked-songs: apply plan 2026-12-20-50-c9a3e4, moves 1a 2a 2b 4a … (n of m)`),
"apply" for the pre-ticked set, or edits in words ("apply, but not 7", "put 12 in Run
Club 170 instead").

- **The plan id must match a board shown in this chat.** `validate_plan.py` stamps the id
  from the final picks, so a re-scored or re-judged board always has a new one. If it
  doesn't match, say so and ask; never guess. If the sandbox lost plan.json, rebuild it
  from the board's data block (the artifact you wrote), or say you can't and offer to
  re-run.
- **Both sides of a close call** (`4a` and `4b` where one has `rank: "alt"`): ask which
  one; never add both.
- **Edits in words** are checked like the board's moves: the song must be on the board,
  the playlist must be in `plan.playlists` (by name; ask when two names match or none
  does). A user's own choice is `basis: "user"`. Say the final list of moves in one line
  before adding.

1. Group the approved moves by playlist. Keep the current settings line in the chat as
   it is now (undo puts it back).
2. **Re-read each touched playlist in full**, note its length, and drop any song it
   already holds. Report those as "already there".
3. `add_playlist_items` in batches of up to 100, appending (no `position`).
4. Confirm: read the playlist again **from the page that held its old length through to
   the end** (the added songs can cross a page boundary), and check every song is there.
   Before retrying a song that looks missing, re-read the whole playlist; retry at most
   once, and never add a song that's already there.
5. Report, per playlist, with its link: added, already there, failed. End with one
   copyable **undo receipt** listing only what was actually added (never the "already
   there" songs), playlist ids then track ids:
   `sort-liked-songs: undo plan 2026-12-20-50-c9a3e4: MJ3owNJhHS17yiTHLtFKsi 4m6ZcA8bx4KSVaRDLMVCEq 5qfVF4HMBWMAKn6D9FnW1n; MiA6n5PeGNSadnvQNvSwv5 0cpiYuUIyDrgt1iPXRWbYb`
6. Save the bookmarks (see [Saved state](#saved-state)).

**"stop"**, or an apply cut short: start no new add. Re-read each touched playlist from
its old length, and build the receipt only from the approved songs found there; report
and give it. The moves not yet added need the user to approve them again. If they do,
the next receipt for that plan id also carries the earlier pairs, so one undo covers
both. Save no bookmarks for a partial apply.

**Never call `set_playlist_items_speed`**, even though `add_playlist_items` suggests
it: the speed is saved on the playlist for everyone who plays it.

**If the first add is refused** with "requires additional permissions" (the connector
was granted read access only): nothing changed. Say so, ask the user to reconnect
Spotify at claude.ai → Settings → Connectors allowing playlist changes, then say when
it's done. Try once more after that (on one run the new permission worked in the same
chat); if it's still refused, ask them to start a new chat. Save no bookmarks until an
add succeeds, and don't offer any other way to write.

Never call `remove_from_library`, `update_playlist_details`, `reorder_playlist_items`,
`set_playlist_items_speed`, `generate_playlist`, `save_to_library` or playback tools.

## Undo

"undo" works from an **undo receipt**: in the same chat, the last apply's receipt; in
any later chat, a receipt the user pastes. "undo plan <id>" or "undo all" reaches
further in the same chat, after saying which plans that covers.

1. Re-read each playlist on the list.
2. Remove with `remove_playlist_items` only the `(playlist, song)` pairs on the receipt
   being undone, which lists only what an apply actually added. That call removes **every** copy of a song, so undo is exact only because apply never added
   a song that was already there. If a song now appears more than once (the user added it
   by hand since), say so and ask before removing.
3. From a pasted receipt, show what would be removed and ask once first.
4. Report what was removed. Liked Songs and other playlists are never touched.
5. In the same chat, put back the settings line kept from before that apply, so the
   undone songs come up as new again next time. From a pasted receipt there is no old
   line: say the removed songs stay liked and won't come back on a board by themselves.

With no receipt in a later chat: say so, and point the user to the playlist links in the
earlier report.

## Saved state

One line, replaced after each apply or skip:

```
sort-liked-songs settings: targets=spotify:playlist:S0f1LTuxMOXmuiTWTLX0P6 (Sunday Slow Burn),
spotify:playlist:MJ3owNJhHS17yiTHLtFKsi (Desert House); exclude=spotify:playlist:VXJ39GFxuJpQbKQM4ih8Zc (Run Club 170);
mirrors=; window=50; sure=0.60; maybe=0.35; second=0.72; second_on=yes; close=0.10;
newest=spotify:track:E5AlNPorWJnJ1qxmrQSpXn (Tuk Tuk); oldest=spotify:track:YpEVzdVd4Jc5j9Y7fBgmsE (The Box);
gaps=; end=no; backlog=yes
```

Full URIs; names in brackets only so the line reads and a lost bookmark can be named.
A gap is written `from>to` (two track URIs), several separated by commas. Keys left out
use the defaults.

**When the bookmarks move**: only after the user applies a board or says to skip it
("skip these", "none of them"). A board that was shown and never answered moves nothing,
so its songs show up again next run. Then copy the plan's `bookmarks` into the line as
they are (`newest`, `oldest`, `gaps`, `end`, `backlog`): `score.py` already applied the
rules for normal runs, keep going, gaps and the end of the library.

**Where it's kept**:

- claude.ai and Claude Desktop: memory, as that one line.
- Claude Code: `~/.claude/skills/sort-liked-songs/preferences.md`, the same line.
- Neither available: the skill still works from the newest likes and the membership
  check; say once that songs left unplaced will show up again next time.

A saved target that no longer comes back as editable (deleted, or no longer the user's)
is dropped with a one-line note.
