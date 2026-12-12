"""Makes the downloads in release/ for the system it runs on:
  Windows  ...-portable.zip (unzip and double-click the .exe) and ...-setup.zip (tiny, uses Python)
  macOS    ...-macos-<chip>.zip (unzip and open the .app)
  Linux    ...-linux.tar.gz
Run with a Python that has requirements.txt and pyinstaller installed:  python build.py"""
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "Gemini Video Summarizer"
RELEASE, WORK = ROOT / "release", ROOT / "release" / "build"
SHARED = ["LICENSE", "assets", "templates", "config.example.json", "Make shortcuts.bat", "README_V2.txt"]


def zip_tree(target: Path, pairs):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for src, arc in pairs:
            z.write(src, arc)
    print(f"{target.name}: {target.stat().st_size / 1e6:.1f} MB")


def pyinstaller(*extra):
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
                    "--distpath", str(RELEASE / "dist"), "--workpath", str(WORK), "--specpath", str(WORK),
                    "--paths", str(ROOT), "--collect-all", "yt_dlp", "--collect-data", "tzdata",
                    "--exclude-module", "PIL", *extra, str(ROOT / "gemini_video_summarizer_gui.py")], check=True)


def data_args():
    return [a for d in ("assets", "templates") for a in ("--add-data", f"{ROOT / d}{os.pathsep}{d}")]


def windows():
    pyinstaller("--icon", str(ROOT / "assets" / "app.ico"))
    app = RELEASE / "dist" / NAME
    for item in SHARED:
        src = ROOT / item
        shutil.copytree(src, app / item) if src.is_dir() else shutil.copy2(src, app / item)
    zip_tree(RELEASE / "GeminiVideoSummarizer-portable.zip",
             [(p, Path(NAME) / p.relative_to(app)) for p in app.rglob("*") if p.is_file()])
    # only files that are in git, so personal files can never slip in
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, text=True).stdout.split("\0")
    zip_tree(RELEASE / "GeminiVideoSummarizer-setup.zip",
             [(ROOT / f, Path(NAME) / f) for f in tracked
              if f and not f.startswith(("tests/", "docs/", "CHECKPOINT", "build.py", "migrate_", ".git"))])


def macos():
    pyinstaller("--icon", str(ROOT / "assets" / "app.icns"), *data_args())
    chip = "apple-silicon" if platform.machine() == "arm64" else "intel"
    target = RELEASE / f"GeminiVideoSummarizer-macos-{chip}.zip"
    # ditto keeps the links and permissions inside the .app
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(RELEASE / "dist" / f"{NAME}.app"), str(target)], check=True)


def linux():
    pyinstaller(*data_args())
    app = RELEASE / "dist" / NAME
    shutil.copy2(ROOT / "LICENSE", app / "LICENSE")
    shutil.copy2(ROOT / "make-shortcut.sh", app / "make-shortcut.sh")
    (app / "make-shortcut.sh").chmod(0o755)
    with tarfile.open(RELEASE / "GeminiVideoSummarizer-linux.tar.gz", "w:gz") as tar:
        tar.add(app, arcname=NAME)


def main():
    shutil.rmtree(RELEASE, ignore_errors=True)
    WORK.mkdir(parents=True)
    {"win32": windows, "darwin": macos}.get(sys.platform, linux)()


if __name__ == "__main__":
    main()
