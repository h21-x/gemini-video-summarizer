"""Temp-file cleanup after a batch, and the "newest first" view of the summaries."""
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

try:
    import msvcrt
except ImportError:  # macOS and Linux
    msvcrt = None
    import fcntl

NEWEST_DIR = "_Newest first"
_STAMP = re.compile(r"_(\d{8}_\d{6})$")
SUMMARY_TYPES = (".md", ".html", ".pdf", ".docx", ".txt")  # the first one present stands for the summary
_VIEW_NAME = re.compile(r"^\d{4}-\d{2}-\d{2} \d{4} - .+\.(md|html|pdf|docx|txt)$")


# -- cleanup -----------------------------------------------------------------

class RunLock:
    """Marks a batch as running, so another window or console never has its downloads deleted under it.
    The system releases the lock even if the program crashes."""

    def __init__(self, cache_dir: Path):
        folder = cache_dir / "running"
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{os.getpid()}_{uuid.uuid4().hex[:8]}.lock"
        self.handle = None

    def __enter__(self):
        self.handle = open(self.path, "w")
        self.handle.write("x")
        self.handle.flush()
        if msvcrt:
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return self

    def __exit__(self, *exc):
        if msvcrt:
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        self.handle.close()
        self.path.unlink(missing_ok=True)


def _others_running(cache_dir: Path) -> bool:
    busy = False
    for path in (cache_dir / "running").glob("*.lock"):
        try:
            if not msvcrt:  # here a locked file can still be deleted, so ask for the lock first
                with open(path, "r+") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path.unlink()  # on Windows this fails while the owning program holds the file open
        except OSError:
            busy = True
    return busy


def _size(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except OSError:
        return 0


def cleanup_temp(cache_dir: Path, temp_root: Path = None):
    """Deletes videos this tool downloaded and its leftover temp folders. Call it after the batch has released its
    RunLock. Your own video files and the text checkpoints (used to resume a failed long video) are never touched.
    Returns (items_removed, bytes_freed)."""
    if _others_running(cache_dir):
        return 0, 0
    targets = list((cache_dir / "downloads").glob("*"))
    # Temp folders are removed by each run itself; these are left by crashes. One hour old, to be safe.
    cutoff = time.time() - 3600
    for path in Path(temp_root or tempfile.gettempdir()).glob("gvs_*"):
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                targets.append(path)
        except OSError:
            pass
    # Resume files of long videos that were never finished.
    old = time.time() - 14 * 24 * 3600
    for path in (cache_dir / "checkpoints").glob("*.json"):
        try:
            if path.stat().st_mtime < old:
                targets.append(path)
        except OSError:
            pass
    count, freed = 0, 0
    for path in targets:
        size = _size(path)
        try:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        except OSError:
            continue
        count, freed = count + 1, freed + size
    return count, freed


# -- newest first -------------------------------------------------------------

def created_time(path: Path) -> float:
    """When the summary was made: from the date in its name, else the file's modified time."""
    m = _STAMP.search(path.stem)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d_%H%M%S").timestamp()
        except ValueError:
            pass
    return path.stat().st_mtime


def list_summaries(root: Path):
    """[(created, path)] of every summary under root, newest first: one per summary, whatever file types it was saved as."""
    found = []
    for folder in root.iterdir() if root.is_dir() else []:
        if folder.is_dir() and folder.name != NEWEST_DIR:
            best = {}
            for path in folder.iterdir():
                kind = path.suffix.lower()
                if kind in SUMMARY_TYPES and (kind == ".md" or _STAMP.search(path.stem)):
                    rank = SUMMARY_TYPES.index(kind)
                    if path.stem not in best or rank < best[path.stem][0]:
                        best[path.stem] = (rank, path)
            for _rank, path in best.values():
                try:
                    found.append((created_time(path), path))
                except OSError:
                    pass
    found.sort(key=lambda t: t[0], reverse=True)
    return found


def _view_name(created: float, path: Path, room: int) -> str:
    title = _STAMP.sub("", path.stem).replace("_", " ")
    head = datetime.fromtimestamp(created).strftime("%Y-%m-%d %H%M") + " - "
    body = f"{path.parent.name.replace('_', ' ')} - {title}"
    return head + body[:max(20, room - len(head) - 5)].rstrip() + path.suffix.lower()


def refresh_newest_view(root: Path) -> int:
    """Rebuilds root/"_Newest first": one entry per summary, named by date, so sorting by name shows the order in
    which they were made whatever channel they belong to. Entries are hard links (the same file, no extra space).
    Also sets each channel folder's "Date modified" to its newest summary."""
    items = list_summaries(root)
    if not items:
        return 0
    view = root / NEWEST_DIR
    view.mkdir(exist_ok=True)
    room = 250 - len(str(view.resolve())) - 1  # stay under Windows' 260-character path limit
    wanted = {}
    for created, path in items:
        name = _view_name(created, path, room)
        n = 2
        while name.lower() in wanted:
            plain = Path(_view_name(created, path, room))
            name = f"{plain.stem} ({n}){plain.suffix}"
            n += 1
        wanted[name.lower()] = (name, path)

    for old in [p for p in view.iterdir() if p.suffix.lower() in SUMMARY_TYPES]:
        target = wanted.get(old.name.lower())
        if target is None:
            if _VIEW_NAME.match(old.name):
                old.unlink()
        elif not os.path.samefile(old, target[1]):
            if old.stat().st_mtime > target[1].stat().st_mtime:
                wanted.pop(old.name.lower())  # edited here by hand: leave it alone
            else:
                old.unlink()
    for name, path in wanted.values():
        link = view / name
        if not link.exists():
            try:
                os.link(path, link)
            except OSError:
                shutil.copy2(path, link)  # drive without hard links (FAT/network)

    newest = {}
    for created, path in items:
        newest.setdefault(path.parent, created)
    for folder, created in newest.items():
        try:
            os.utime(folder, (created, created))
        except OSError:
            pass
    return len(items)
