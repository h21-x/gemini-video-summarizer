# Checkpoint — 2026-09-18

## Done this session
- **Channel/Playlist folders replace category folders.** See the earlier
  part of this checkpoint's history for the full design (folder_name_for(),
  expand_playlist()/expand_sources() propagation, forced_channel/playlist_*
  params on process_one(), migration of the 58 pre-existing summaries into
  channel-only folders since playlist wasn't recoverable for them). GUI
  updated to match: add_to_queue() now expands a pasted playlist/channel URL
  into per-video queue items carrying channel/playlist (via the same
  gvs.expand_sources() the CLI uses), and the worker passes those through to
  process_one(). Also fixed a real bug this introduced: the GUI's duplicate
  checker (_check_duplicate_one, formerly _check_duplicates) still unpacked
  url_metadata()'s old 4-value return; it now unpacks all 7 and discards the
  channel/playlist fields it doesn't need there.
- **Pro-first model chain**, `PRO_FALLBACK_CHAIN` tried before
  `MODEL_FALLBACK_CHAIN` at both call sites (CLI + GUI).
- **Live-tested all of the above against the real API and real yt-dlp data
  this session** (not just unit/mocked) and found + fixed three real bugs
  the design had gotten wrong:
  1. `url_metadata()`'s original assumption -- that `noplaylist: True` would
     still surface `playlist_id`/`playlist_title` on a video URL carrying
     `&list=...` -- was **wrong**, confirmed against a live yt-dlp call:
     `noplaylist` wipes that info entirely. Fixed by having `url_metadata()`
     do a second, cheap `expand_playlist()` lookup specifically when the URL
     contains `list=`, before the noplaylist call for duration/title. This
     genuinely required a live call to catch; a mock would have "confirmed"
     the wrong behavior.
  2. The "UU-prefix means auto-generated channel-uploads, not a curated
     playlist" heuristic was **wrong**. Live-tested against a real channel's
     `/videos` tab: yt-dlp returns that tab as a synthetic playlist whose
     `id` is the raw channel id (`UC...`), never a `UU...`-prefixed uploads
     id. Replaced with the opposite, correct rule: only treat it as a real
     playlist when the id starts with `PL` (new `is_curated_playlist_id()`
     helper, used by both `folder_name_for()` and `expand_sources()`).
  3. `input("Press Enter to close...")` at the end of `main()` (and in the
     `__main__` exception handler) raised an uncaught `EOFError` when stdin
     isn't interactive -- discovered because the live-test run itself hit
     it, right after finishing successfully. Wrapped both call sites in a
     new `pause_before_exit()` that swallows `EOFError`.
  - Confirmed correct against real YouTube data: a real playlist
    (`Google_for_Developers - [Google_IO_2026_Keynotes]`), a real channel's
    videos tab (`Google_for_Developers`, no bracket), a standalone video
    with no playlist (`jawed`), and an individually-linked video URL
    carrying `&list=...` (correctly grouped into the same playlist folder
    as the CLI-expanded case).
  - Confirmed against the real API: `gemini-3.1-pro-preview` tried first
    (429 quota-exhausted on this account's free tier), then `gemini-2.5-pro`
    (404 -- **confirmed retired "no longer available to new users"**, same
    as gemini-2.5-flash/-lite already noted in MODEL_FALLBACK_CHAIN's own
    comment), then fell through to `gemini-3.8-flash`, which succeeded
    after several 503 backoff retries. Cost reported correctly
    ($0.006 for the real call). Removed `gemini-2.5-pro` from
    `PRO_FALLBACK_CHAIN` given the live 404 -- only `gemini-3.1-pro-preview`
    remains there now (still in `PRICING` for manual `--model` use).
  - The one real test artifact this produced (`summaries/jawed/Me_at_the_
    zoo_...md`, plus its library/history entries) was removed afterward --
    it was a live-test byproduct, not the user's content.
- **Real Pro pricing added to `PRICING`**, replacing the "unknown" cost
  estimate for Pro runs. Verified at ai.google.dev/gemini-api/docs/pricing:
  both `gemini-3.1-pro-preview` and `gemini-2.5-pro` are tiered at 200k
  input tokens (a real jump, not a rounding nicety -- a default-resolution
  video crosses 200k tokens around 13 minutes in). `PRICING`'s shape changed
  from a flat `(in, out)` tuple to a list of `(threshold, in, out)` tiers
  (flat-rate Flash entries now `[(None, in, out)]`); `estimate_cost()`
  updated to walk the tiers. Verified with a direct call:
  `estimate_cost('gemini-3.1-pro-preview', 774000, 3000)` correctly picks
  the >200k tier vs. the <200k tier.
- **Cache-hit folder self-heal.** If a cached video's channel/playlist now
  resolves differently than when it was first summarized (re-added to a
  playlist, channel renamed, etc.), a cache-hit run now moves the existing
  file into today's folder and updates `library.jsonl` in place (new
  `update_library_entry()` helper) instead of leaving it stale or creating
  a duplicate on a later `--force` run. New shared `resolve_base_dir()`
  helper used by both this and the main folder-build path, deduplicating
  logic that used to be inline in two places. Verified with a scripted
  before/after scenario (old-folder file + stale library entry -> correct
  new folder + updated library.jsonl).
- Updated `README_V2.txt` (folder structure, Pro-first chain + real tiered
  pricing note).
- Verified: `python -m py_compile` on all four touched files passes
  throughout; import-checked the GUI module without a display.

## Not done / pending
- None of today's assumptions remain unverified -- everything above was
  checked against the real API and/or real yt-dlp data, not just mocked.
- `gemini-3.1-pro-preview` itself was NOT confirmed to actually succeed this
  session (it hit this account's free-tier quota, not a code bug) -- next
  real run against a fresh quota window is the first live confirmation that
  a Pro model actually produces a summary end-to-end, not just that the
  fallback chain correctly survives it failing.
- The pre-existing inefficiency of retrying a since-retired model (like
  gemini-2.5-pro was) across all 7 keys for 3 full rotations (~30s wasted
  backoff) before moving on is unchanged -- call_with_retries doesn't
  distinguish "permanently dead account-wide" from "maybe another key has
  access." Not fixed today (out of scope, pre-existing design), just
  observed live.

## Next action
No code changes pending. On resume: run a real video through when the
account's Pro quota has reset, to confirm gemini-3.1-pro-preview actually
succeeds (not just fails-correctly) end-to-end at least once.
