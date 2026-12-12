"""One-time migration: moves existing summaries out of the old
summaries/<Category>/[Category]_Title_stamp.md layout into the new
summaries/<Channel>/Title_stamp.md (or summaries/<Channel> - [<Playlist>]/
when a real playlist is known) layout that gemini_video_summarizer_v2.py now
writes going forward, and strips the old "[Category]_" filename prefix.

Playlist membership CANNOT be recovered for these pre-existing entries:
library.jsonl only ever stored the list-stripped "watch?v=ID" URL, and
YouTube exposes no way to look up "what playlist was this video originally
opened from" after the fact. So every migrated entry lands in a channel-only
folder -- see the "Unsorted" section of the printed summary for any whose
channel couldn't be resolved either (deleted/private video, etc.).

Dry-run by default: prints the full move plan and touches nothing. Re-run
with --apply to actually move files and update library.jsonl/history_log.jsonl.
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import gemini_video_summarizer_v2 as gvs

CATEGORY_PREFIX_RE = re.compile(r"^\[[^\]]+\]_")


def strip_category_prefix(filename: str) -> str:
    return CATEGORY_PREFIX_RE.sub("", filename)


def unique_path(path: Path, taken: set) -> Path:
    if str(path) not in taken:
        taken.add(str(path))
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while True:
        candidate = path.with_name(f"{stem}_{n}{suffix}")
        if str(candidate) not in taken:
            taken.add(str(candidate))
            return candidate
        n += 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--apply", action="store_true", help="Actually move files and rewrite library/history (default: dry-run only).")
    args = p.parse_args()

    script_dir = Path(__file__).resolve().parent
    config = gvs.load_config(script_dir)
    cache_dir = Path(config.get("cache_dir") or gvs.DEFAULT_CACHE_DIR)
    out_dir = Path(config.get("out_dir")).resolve() if config.get("out_dir") else script_dir
    summaries_root = out_dir / "summaries"

    entries = gvs.load_library(cache_dir)
    if not entries:
        print("No entries in library.jsonl -- nothing to migrate.")
        return 0

    print(f"Resolving channel for {len(entries)} saved summar{'y' if len(entries) == 1 else 'ies'}...")
    moves = []          # (library_index, old_path, new_path)
    missing_files = []  # entries whose recorded output_path no longer exists on disk
    unresolved = []     # entries whose channel could not be determined -> Unsorted
    taken_paths = set()

    for i, entry in enumerate(entries):
        old_path = Path(entry.get("output_path") or "")
        if not old_path.is_file():
            missing_files.append(entry)
            continue

        _, _, _, _, channel, playlist_title, playlist_id = gvs.url_metadata(entry.get("source") or "")
        folder = gvs.folder_name_for(channel, playlist_title, playlist_id, True)
        if channel is None:
            unresolved.append(entry)

        new_name = strip_category_prefix(old_path.name)
        new_path = unique_path(summaries_root / folder / new_name, taken_paths)
        moves.append((i, old_path, new_path))

    print("\nPlanned moves:")
    for _, old_path, new_path in moves:
        print(f"  {old_path} -> {new_path}")
    if missing_files:
        print(f"\n{len(missing_files)} entr{'y' if len(missing_files) == 1 else 'ies'} skipped (recorded file no longer on disk):")
        for e in missing_files:
            print(f"  {e.get('title')!r} -> {e.get('output_path')}")
    if unresolved:
        print(f"\n{len(unresolved)} entr{'y' if len(unresolved) == 1 else 'ies'} could not resolve a channel -> filed under \"Unsorted\":")
        for e in unresolved:
            print(f"  {e.get('title')!r} ({e.get('source')})")
    print(f"\nNote: playlist grouping is not recoverable for any pre-existing entry (see this script's docstring) -- "
          f"all {len(moves)} moved entries land in a channel-only folder, even ones originally watched inside a playlist.")

    if not args.apply:
        print("\nDry-run only -- no files were moved. Re-run with --apply to perform these moves.")
        return 0

    if not moves:
        print("\nNothing to move.")
        return 0

    # Safety net: back up the JSONL state before rewriting it.
    lib_path = gvs.library_path(cache_dir)
    hist_path = gvs.history_log_path(cache_dir)
    shutil.copy2(lib_path, lib_path.with_suffix(".jsonl.bak"))
    if hist_path.exists():
        shutil.copy2(hist_path, hist_path.with_suffix(".jsonl.bak"))

    path_rewrite = {}  # old output_path string -> new output_path string
    for i, old_path, new_path in moves:
        new_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_path), str(new_path))
        path_rewrite[str(old_path)] = str(new_path)
        entries[i]["output_path"] = str(new_path)

    with open(lib_path, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    history = gvs.load_history(cache_dir)
    for e in history:
        op = e.get("output_path")
        if op in path_rewrite:
            e["output_path"] = path_rewrite[op]
    with open(hist_path, "w", encoding="utf-8") as f:
        for e in history:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    gvs.regenerate_history_md(cache_dir, script_dir)

    # Clean up old category folders left empty by the moves.
    for cat in gvs.CATEGORIES:
        old_dir = summaries_root / gvs.sanitize_filename(cat, "Other")
        try:
            if old_dir.is_dir() and not any(old_dir.iterdir()):
                old_dir.rmdir()
                print(f"Removed empty folder: {old_dir}")
        except OSError:
            pass

    print(f"\nDone. Moved {len(moves)} file(s). library.jsonl/history_log.jsonl and HISTORY.md updated.")
    print(f"Backups saved as {lib_path.with_suffix('.jsonl.bak').name} / {hist_path.with_suffix('.jsonl.bak').name} in {cache_dir}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
