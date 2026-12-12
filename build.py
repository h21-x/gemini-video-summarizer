"""Makes the two downloads in release/:
  ...-portable.zip  unzip and double-click the .exe; no Python needed
  ...-setup.zip     tiny; Install.bat sets it up using Python
Run with a Python that has requirements.txt and pyinstaller installed:  python build.py"""
import shutil
import subprocess
import sys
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


def main():
    shutil.rmtree(RELEASE, ignore_errors=True)
    WORK.mkdir(parents=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
                    "--icon", str(ROOT / "assets" / "app.ico"), "--distpath", str(RELEASE / "dist"),
                    "--workpath", str(WORK), "--specpath", str(WORK), "--paths", str(ROOT),
                    "--collect-all", "yt_dlp", "--collect-data", "tzdata", "--exclude-module", "PIL",
                    str(ROOT / "gemini_video_summarizer_gui.py")], check=True)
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


if __name__ == "__main__":
    main()
