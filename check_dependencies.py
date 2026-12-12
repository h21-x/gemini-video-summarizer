import os, sys, shutil, subprocess, importlib.util

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

def header(t):
    print("\n" + "=" * 60)
    print(t)
    print("=" * 60)

def ok(label, detail=""):
    print(f"[ OK ] {label}" + (f" - {detail}" if detail else ""))

def fail(label, detail=""):
    print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))

results = {}

header("Python")
print("Executable:", sys.executable)
print("Version:", sys.version.replace("\n", " "))
if sys.version_info >= (3, 10):
    ok("Python version >= 3.10")
    results["python"] = True
else:
    fail("Python version < 3.10", "the script may not work correctly")
    results["python"] = False

header("pip")
try:
    out = subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True, text=True, check=True)
    ok("pip available", out.stdout.strip())
    results["pip"] = True
except Exception as e:
    fail("pip not available", str(e))
    results["pip"] = False

header("Python packages")

def check_pkg(module_name, pip_name, min_hint=None):
    try:
        spec = importlib.util.find_spec(module_name)
    except ModuleNotFoundError:
        spec = None
    if spec is None:
        fail(f"{pip_name} NOT installed", f"install with: py -m pip install -U {pip_name}")
        return False
    try:
        mod = importlib.import_module(module_name)
        ver = getattr(mod, "__version__", None)
        if ver is None:
            try:
                import importlib.metadata as md
                ver = md.version(pip_name)
            except Exception:
                ver = "unknown version"
        ok(f"{pip_name} importable", f"version {ver}")
        return True
    except Exception as e:
        fail(f"{pip_name} found but failed to import", str(e))
        return False

results["google-genai"] = check_pkg("google.genai", "google-genai")
results["yt-dlp"] = check_pkg("yt_dlp", "yt-dlp")

header("ffmpeg / ffprobe (needed only for videos longer than ~3 hours)")

def check_binary(name):
    path = shutil.which(name)
    if not path:
        fail(f"{name} NOT found on PATH", "install with: winget install ffmpeg  (or from ffmpeg.org)")
        return False
    try:
        out = subprocess.run([name, "-version"], capture_output=True, text=True, timeout=10)
        first_line = out.stdout.splitlines()[0] if out.stdout else "(no output)"
        ok(f"{name} runs", f"{path} - {first_line}")
        return True
    except Exception as e:
        fail(f"{name} found at {path} but failed to execute", str(e))
        return False

results["ffmpeg"] = check_binary("ffmpeg")
results["ffprobe"] = check_binary("ffprobe")

if results["ffmpeg"]:
    header("ffmpeg silencedetect filter (used for smart chunking)")
    try:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
             "-t", "1", "-af", "silencedetect=noise=-30dB:d=0.5", "-f", "null", "-"],
            capture_output=True, text=True, timeout=15,
        )
        if "silence_start" in out.stderr:
            ok("silencedetect filter works", "detected silence in a synthetic 1s test clip")
            results["silencedetect"] = True
        else:
            fail("silencedetect ran but produced no output", out.stderr[-500:])
            results["silencedetect"] = False
    except Exception as e:
        fail("Could not run silencedetect test", str(e))
        results["silencedetect"] = False
else:
    results["silencedetect"] = False
    print("Skipped (ffmpeg not available).")

header("GEMINI_API_KEY environment variable")
key = os.environ.get("GEMINI_API_KEY")
if key:
    ok("GEMINI_API_KEY is set", f"length {len(key)} chars (value not shown)")
    results["api_key"] = True
else:
    fail("GEMINI_API_KEY is NOT set", 'run: setx GEMINI_API_KEY "YOUR_API_KEY"  then reopen the terminal')
    results["api_key"] = False

header("SUMMARY")
labels = {
    "python": "Python 3.10+",
    "pip": "pip",
    "google-genai": "google-genai package",
    "yt-dlp": "yt-dlp package",
    "ffmpeg": "ffmpeg binary",
    "ffprobe": "ffprobe binary",
    "silencedetect": "ffmpeg silencedetect filter",
    "api_key": "GEMINI_API_KEY set",
}
for k, label in labels.items():
    print(("[ OK ] " if results.get(k) else "[FAIL] ") + label)

core_needed = ["python", "pip", "google-genai", "yt-dlp", "api_key"]
core_ok = all(results.get(k) for k in core_needed)
long_video_ok = results.get("ffmpeg") and results.get("ffprobe") and results.get("silencedetect")

print()
if core_ok:
    print("Core summarizer (short/medium videos, YouTube links): READY")
else:
    print("Core summarizer: NOT READY - fix the [FAIL] items above marked python/pip/google-genai/yt-dlp/api_key")

if long_video_ok:
    print("Long-video chunking (>~3h videos): READY")
else:
    print("Long-video chunking (>~3h videos): NOT READY - install ffmpeg (winget install ffmpeg)")

input("\nPress Enter to close...")
