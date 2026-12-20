# Reading, judging and writing with the Spotify connector

How this skill uses Claude's Spotify connector, what it can and can't see, and the rules
for the one step that writes. Measured on a real library in December 2026; where the
connector's behaviour is inferred rather than documented, it says so.

Contents: [What the connector gives](#what-the-connector-gives) ·
[Playlists](#playlists) · [Reading](#reading) · [What's new](#whats-new) ·
[library.json](#libraryjson) · [Judgment](#judgment) · [New-playlist ideas](#new-playlist-ideas) ·
[Apply](#apply) · [Undo](#undo) · [Saved state](#saved-state) ·
[Without code execution](#without-code-execution)

---

## What the connector gives

| need | tool | notes |
|---|---|---|
| find Liked Songs | `search` "my liked songs" | returns a playlist named **Liked Songs** owned by the user. Use that URI; never a look-alike such as "Liked Songs (copy)", and never hardcode one |
| list the user's playlists | `search`, `query_catalog` | **no single call lists them all**: search stops at 20 with no cursor. See [Playlists](#playlists) |
| read a playlist or Liked Songs | `get_collection_items` | `page_size` at most **60**; keep the same size when passing `next_cursor` |
| track fields | (in the items) | `uri`, `name`, `creators[]` (artist name + uri), `parent` (album), `bpm`, `playback.duration_ms`, `playback.content_ratings` (`EXPLICIT`) |
| add to a playlist | `add_playlist_items` | up to 100 URIs per call; appends unless `position` is given |
| remove from a playlist | `remove_playlist_items` | up to 100; removes **every** copy of each track. Undo only |
| make a playlist | `create_playlist` | only for a [new-playlist idea](#new-playlist-ideas) the user asked for |

**Not available anywhere**: the date a song was liked, genres, release year, language,
popularity, playlist descriptions, audio features. Genre, language and era come from
Claude's own knowledge of the artists and titles, and from what each playlist already
holds. Spotify retired audio features for new apps in November 2024, which is what broke
most older sorting tools; this skill doesn't need them.

## Playlists

Gather candidates in rounds until a round finds nothing new (at most three rounds):

1. `search` with `limit: 20`: "my playlists", "playlists I created", "my oldest
   playlists". Union the results by URI.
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
  name (and `score.py` sets aside any playlist holding 80% or more of the likes read);
- names that are a person ("For Sam"), unless the user says otherwise.

Small but thematic playlists stay ticked: "Old Tehran Radio" with one song is a fine
target, because its name says what belongs there. Unticked playlists become **excluded**:
not targets, but their songs still count as sorted. Mirrors are neither.

With up to 4 candidates, use the quick-pick tool. With 5 to 8, ask in two rounds of 4.
With more, one numbered message ("reply with the numbers to leave out, or 'ok'"), the
pre-unticked ones marked. Save the answer in the [saved state](#saved-state).

## Reading

- `page_size: 60` always. Follow `next_cursor` until it's absent. **A short page is
  normal**, not the end: tracks hidden for licensing take a slot but aren't returned. The
  response's `explanations` carries `RESULTS_FILTERED_LICENSING` with an `affected_count`;
  add those up as `hidden`, only on pages read in full. On one library, 30 of the first
  180 likes were hidden.
- **Liked Songs page 1 first.** If its newest song is the saved `newest` bookmark, nothing
  is new: say so in one line and stop, before reading any playlist.
- Then each target and excluded playlist: every page up to 600 tracks (10 calls). For a
  bigger one, read the first and last 2 pages and say in the closing line that its
  duplicate check is partial; apply re-reads it in full before adding anything.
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

**Normal run**: read newest first and stop at the saved `newest` bookmark or the scan cap
(default 300 likes), whichever comes first. `liked` in library.json holds every like
read above the bookmark; the script keeps the newest 50 new ones for the board and
counts the rest as `more_new`.

**keep going**: page down to the saved `oldest` bookmark without keeping those likes,
then read on, counting the scan cap from there. `liked` holds only the likes after the
bookmark.

**A bookmark that isn't found** (the song was unliked): normal run, read to the scan cap
and say the bookmark was lost; keep going, say so and offer a normal run instead. Either
way the membership check still keeps sorted songs off the board; only songs left
unplaced before can come back. The saved line keeps each bookmark's song name too, so
the message can say which one.

**Backlog**: when the read stops at the scan cap, say "at least N more likes aren't in a
playlist; say **keep going** for the next 50", never an exact total you didn't read.

## library.json

The agent writes this; `score.py` turns it into plan.json. Playlist tracks are compact
lines, `"<track id> <artist id>,<artist id> <bpm>"`, so a 500-song playlist is a few
kilobytes. Bare 22-character ids or full URIs both work.

```json
{"date": "2026-12-20",
 "liked_uri": "spotify:playlist:…",
 "hidden": 7,
 "settings": {"window": 50, "sure": 0.6, "maybe": 0.35, "second": 0.72, "second_on": true, "close": 0.1},
 "playlists": [{"uri": "spotify:playlist:…", "name": "Desert House",
                "tracks": ["3FvZPV0WN1fjWxlkm754SD 7i1Ak0eazvEl1VMtUQytdH 124", "…"]}],
 "excluded":  [{"uri": "spotify:playlist:…", "name": "Road trip May 25",
                "tracks": ["0xwkZlqjlnG8nfv8JK4xFI", "…"]}],
 "liked": [{"uri": "spotify:track:…", "name": "For the Music", "album": "For the Music",
            "bpm": 130, "explicit": false,
            "artists": [{"name": "Bart Skils", "uri": "spotify:artist:…"}]}]}
```

`liked` is newest first and holds every like read, sorted or not: the script filters,
counts `already_sorted`, applies the window, builds the links and records the
bookmarks. Saved settings go in `settings`; anything left out uses the defaults.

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
- **Confidence**: 0.65–0.75 when theme and the playlist's songs both agree; 0.45–0.6
  when only the name suggests it; below that, don't place it. Capped at 0.75: the
  user's own sorting is better evidence than a name.
- **Pre-tick** (`checked: true`) only at **0.70 or more**. Below that it's shown,
  unticked, for the user to decide. The validator enforces both limits.
- **Sibling playlists** (two lists with the same theme, such as "Persian Pop" and
  "Persian Love Stories"): judgment can't tell them apart from a name, so pick neither
  unless the songs they hold make the difference plain; otherwise make it a close call,
  both unticked, with `rank: "alt"` on the second.
- **Reason**: say what it's based on, checkable by the user: "Persian rap, like the 12
  songs already here", "house at 124 BPM; this list is house and Afro-house". Never
  claim a fact you're unsure of (a release year, a genre label for an artist you don't
  know). If you don't recognise the artist, say so and leave it unplaced.
- **Second playlist**: only when both are a clear fit (0.72 or more), e.g. a Persian
  house remix of a 1970s vocal for both "Desert House" and "Old Tehran Radio".
- **Lower, never raise**, an artist-based pick that's wrong for the playlist's mood (the
  artist's Christmas single in their workout list), with a reason.
- **A wrong home is worse than no home.** Unplaced songs stay liked and cost nothing.

## New-playlist ideas

When several unplaced songs clearly belong together and no target fits them (eight
melodic-house tracks and no house playlist), add up to **three** `suggestions` to
plan.json: a name, the song numbers (1-based, as on the board), and why. The board shows
them under the songs. Nothing is created unless the user asks ("make playlist idea 1"):
show the name and songs once and ask, then `create_playlist` (private), add the songs,
and report the link. Keep the new playlist's URI in the chat: undo for an idea means
removing those songs from it; the empty playlist stays, and the user deletes it in
Spotify if they want, since this skill never deletes.

## Apply

Only after the user approves in the chat. The approval names the moves: the board's
prompt (`sort-liked-songs: apply plan 2026-12-20-50-c9a3e4, moves 1a 2a 2b 4a … (n of m)`),
"apply" for the pre-ticked set, or edits in words ("apply, but not 7", "put 12 in Run
Club 170 instead").

- **The plan id must match a board shown in this chat.** If it doesn't, say so and ask;
  never guess. If the sandbox lost plan.json, rebuild it from the board's data block
  (the artifact you wrote), or say you can't and offer to re-run.
- **Edits in words** are checked like the board's moves: the song must be on the board,
  the playlist must be in `plan.playlists` (by name; ask when two names match or none
  does). A user's own choice is `basis: "user"`. Say the final list of moves in one line
  before adding.

1. Group the approved moves by playlist.
2. **Re-read each touched playlist in full** and drop any song it already holds. Report
   those as "already there".
3. `add_playlist_items` in batches of up to 100, appending (no `position`).
4. Re-read each touched playlist's last page and confirm every song is there. Report
   anything missing as failed; retry at most once.
5. Report, per playlist, with its link: added, already there, failed. Keep the exact list
   of added `(playlist, song)` pairs in the chat for undo.
6. Save the bookmarks (see [Saved state](#saved-state)).

Never call `remove_from_library`, `update_playlist_details`, `reorder_playlist_items`,
`save_to_library` or playback tools.

## Undo

"undo" works in the same chat as the apply, from the list of added pairs kept there.

1. Re-read each playlist on the list.
2. Remove with `remove_playlist_items` only songs this skill added in this chat. That
   call removes **every** copy of a song, so undo is exact only because apply never added
   a song that was already there. If a song now appears more than once (the user added it
   by hand since), say so and ask before removing.
3. Report what was removed. Liked Songs and other playlists are never touched.

In a later chat there's no list to undo from: say so, and point the user to the playlist
links in the earlier report.

## Saved state

One line, replaced after each apply or skip:

```
sort-liked-songs settings: targets=spotify:playlist:S0f1LTuxMOXmuiTWTLX0P6 (Sunday Slow Burn),
spotify:playlist:MJ3owNJhHS17yiTHLtFKsi (Desert House); exclude=spotify:playlist:VXJ39GFxuJpQbKQM4ih8Zc (Run Club 170);
window=50; newest=spotify:track:E5AlNPorWJnJ1qxmrQSpXn (Tuk Tuk); oldest=spotify:track:YpEVzdVd4Jc5j9Y7fBgmsE (The Box)
```

Full URIs; names in brackets only so the line reads and a lost bookmark can be named.

**When the bookmarks move**: only after the user applies a board or says to skip it
("skip these", "none of them"). A board that was shown and never answered moves nothing,
so its songs show up again next run. From the plan's `bookmarks`:

- normal run: `newest` = plan's newest. `oldest` = plan's oldest when none is saved yet,
  or when this board stopped before reaching the old `newest` (`more_new` > 0);
  otherwise it stays.
- keep going: `oldest` = plan's oldest; `newest` stays.

**Where it's kept**:

- claude.ai and Claude Desktop: memory, as that one line.
- Claude Code: `~/.claude/skills/sort-liked-songs/preferences.md`, the same line.
- Neither available: the skill still works from the newest likes and the membership
  check; say once that songs left unplaced will show up again next time.

A saved target that no longer comes back as editable (deleted, or no longer the user's)
is dropped with a one-line note.

## Without code execution

If the scripts can't run, say once that turning on code execution makes runs faster and
more reliable, then go on: the same reads, a board of at most **20** songs, artist
overlap scored by hand (a target that holds the song's main artist; two or more songs
there is "sure"), judgment under the same caps, the moves listed in chat as
`1a Song → Playlist (72%, your sorting)`, and the same approval before any write.
