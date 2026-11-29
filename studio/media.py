"""Getting video in: link download, probing, audio extraction, loudness."""
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_ffmpeg_path: str = ""
_ffprobe_path: str = ""


def _add_to_path(dir_path):
    try:
        p = str(Path(dir_path).resolve())
        curr = os.environ.get("PATH", "")
        if p.lower() not in curr.lower():
            os.environ["PATH"] = f"{p}{os.pathsep}{curr}"
    except Exception:
        pass


def find_binary(name: str) -> str:
    """Find the full path to an executable like ffmpeg or ffprobe, searching PATH, common Windows folders, and project bins."""
    exe_name = f"{name}.exe" if sys.platform == "win32" and not name.endswith(".exe") else name

    # 1. Direct which search
    which_path = shutil.which(name) or shutil.which(exe_name)
    if which_path and Path(which_path).is_file():
        p = Path(which_path).resolve()
        _add_to_path(p.parent)
        return str(p)

    # 2. Check explicit environment variables
    env_keys = [f"NextMate Clipz_{name.upper()}_PATH", f"{name.upper()}_PATH", "FFMPEG_DIR", "NextMate Clipz_FFMPEG_DIR"]
    for k in env_keys:
        val = os.environ.get(k, "").strip()
        if val:
            p = Path(val)
            if p.is_file():
                _add_to_path(p.parent)
                return str(p.resolve())
            if (p / exe_name).is_file():
                _add_to_path(p)
                return str((p / exe_name).resolve())

    # 3. Project-local directories
    local_dirs = [
        config.DATA_DIR / "bin",
        config.DATA_DIR,
        config.ROOT / "bin",
        config.ROOT,
        Path(sys.prefix) / "Scripts",
        Path(sys.prefix) / "bin",
    ]

    # 4. Windows-specific standard installation locations
    if sys.platform == "win32":
        local_app_data = Path(os.environ.get("LOCALAPPDATA", "C:/Users/Default/AppData/Local"))
        user_profile = Path(os.environ.get("USERPROFILE", "C:/Users/Default"))
        program_data = Path(os.environ.get("ProgramData", "C:/ProgramData"))
        prog_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))

        local_dirs.extend([
            local_app_data / "Microsoft" / "WinGet" / "Links",
            program_data / "chocolatey" / "bin",
            user_profile / "scoop" / "shims",
            user_profile / "scoop" / "apps" / "ffmpeg" / "current" / "bin",
            Path("C:/ffmpeg/bin"),
            Path("C:/ffmpeg"),
            prog_files / "ffmpeg" / "bin",
            prog_files / "ffmpeg",
            prog_files_x86 / "ffmpeg" / "bin",
        ])

        winget_pkg = local_app_data / "Microsoft" / "WinGet" / "Packages"
        if winget_pkg.is_dir():
            try:
                for candidate in winget_pkg.glob(f"**/{exe_name}"):
                    if candidate.is_file():
                        _add_to_path(candidate.parent)
                        return str(candidate.resolve())
            except Exception:
                pass

    for d in local_dirs:
        try:
            candidate = d / exe_name
            if candidate.is_file():
                _add_to_path(d)
                return str(candidate.resolve())
        except Exception:
            pass

    # 5. Check if imageio_ffmpeg is installed in python
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            img_exe = imageio_ffmpeg.get_ffmpeg_exe()
            if img_exe and Path(img_exe).is_file():
                _add_to_path(Path(img_exe).parent)
                return str(Path(img_exe).resolve())
        except Exception:
            pass

    return name


def ffmpeg_exe() -> str:
    global _ffmpeg_path
    if not _ffmpeg_path or not Path(_ffmpeg_path).is_file():
        _ffmpeg_path = find_binary("ffmpeg")
    return _ffmpeg_path


def ffprobe_exe() -> str:
    global _ffprobe_path
    if not _ffprobe_path or not Path(_ffprobe_path).is_file():
        _ffprobe_path = find_binary("ffprobe")
    return _ffprobe_path


def has_ffmpeg() -> bool:
    f, p = ffmpeg_exe(), ffprobe_exe()
    return bool(f and Path(f).is_file() and p and Path(p).is_file())


def check_ffmpeg_startup():
    """Warn in server logs if ffmpeg or ffprobe is not installed."""
    if not has_ffmpeg():
        print("\n" + "=" * 76)
        print(" [WARNING] ffmpeg or ffprobe was NOT found on this system!")
        print(" NextMate Clipz requires ffmpeg to process, download, cut and caption videos.")
        print(" On other computers, missing ffmpeg causes: [WinError 2] The system cannot find the file specified")
        print("\n TO FIX THIS ON WINDOWS:")
        print("   Option 1: Run 'python -m studio.fetch_ffmpeg' in your terminal")
        print("   Option 2: Run 'winget install Gyan.FFmpeg' in PowerShell")
        print("   Option 3: Download from https://ffmpeg.org and add its bin folder to PATH")
        print("=" * 76 + "\n")


# ---------------------------------------------------------------- when YouTube refuses this server
# YouTube sometimes refuses a server's downloads altogether ("sign in to confirm you're not a bot"). It is a
# refusal of the server, not of one video, so once it happens YouTube links are turned away at once for a few
# minutes, with a clear message, instead of each one waiting to fail. Then the next link simply tries again.
YT_PAUSE = 600
_yt_refused_until = 0.0
YT_BLOCKED = ("YouTube isn't letting NextMate Clipz download videos right now. Upload the video file instead, or use a "
              "Twitch or Kick link. YouTube links will be tried again in a few minutes.")
_BOT_CHECK = re.compile(r"not a bot|confirm you.?re not|sign in to confirm(?! your age)", re.I)


class YouTubeBlocked(RuntimeError):
    pass


def is_youtube(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host in ("youtube.com", "youtu.be") or host.endswith((".youtube.com", ".youtu.be"))


def youtube_paused() -> bool:
    return time.time() < _yt_refused_until


def check_youtube(url: str):
    """Raise YouTubeBlocked straight away if YouTube is refusing this server right now."""
    if is_youtube(url) and youtube_paused():
        raise YouTubeBlocked(YT_BLOCKED)


def note_refusal(url: str, err) -> bool:
    """If this error is YouTube refusing the server, pause YouTube links for a while. True if it was."""
    global _yt_refused_until
    if is_youtube(url) and _BOT_CHECK.search(str(err)):
        _yt_refused_until = time.time() + YT_PAUSE
        return True
    return False


@contextlib.contextmanager
def _youtube_guard(url):
    check_youtube(url)
    try:
        yield
    except YouTubeBlocked:
        raise
    except Exception as e:  # noqa: BLE001
        if note_refusal(url, e):
            raise YouTubeBlocked(YT_BLOCKED) from None
        raise


def site_allowed(url: str) -> bool:
    """Links are fetched by the server, so only known video sites are accepted (never arbitrary addresses)."""
    from urllib.parse import urlparse
    try:
        u = urlparse(url.strip())
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and any(host == s or host.endswith("." + s) for s in config.ALLOWED_SITES)


def run(cmd, cwd=None, timeout=3600):
    cmd = list(cmd)
    first = str(cmd[0]).lower()
    if first == "ffmpeg" or first.endswith("ffmpeg.exe"):
        cmd[0] = ffmpeg_exe()
    elif first == "ffprobe" or first.endswith("ffprobe.exe"):
        cmd[0] = ffprobe_exe()

    bin_name = Path(str(cmd[0])).name
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW, timeout=timeout)
    except FileNotFoundError as e:
        raise RuntimeError(
            f"'{bin_name}' is required but was not found on this computer. "
            f"NextMate Clipz requires ffmpeg and ffprobe to process video. "
            f"To fix this, run 'python -m studio.fetch_ffmpeg' or 'winget install Gyan.FFmpeg' in PowerShell "
            f"and restart NextMate Clipz."
        ) from e
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{bin_name} took too long and was stopped.")
    if p.returncode != 0:
        raise RuntimeError(f"{bin_name} failed: {p.stderr[-1500:]}")
    return p.stdout


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def _ydl(opts):
    import yt_dlp
    extra = {}
    f_exe = ffmpeg_exe()
    if Path(f_exe).is_file():
        extra["ffmpeg_location"] = str(Path(f_exe).parent)
    # a channel or playlist link is answered as "a list" straight away, never walked video by video
    return yt_dlp.YoutubeDL({"noplaylist": True, "quiet": True, "no_warnings": True, "logger": _Quiet(),
                             "extract_flat": "in_playlist", "playlistend": 1, "socket_timeout": 20,
                             "concurrent_fragment_downloads": 4, **extra, **opts})


def _video_format(height):
    return f"bv*[height<={height}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={height}]+ba/b[height<={height}]/b"


def _biggest(job_dir: Path, stem: str) -> Path:
    files = sorted((p for p in job_dir.glob(stem + ".*") if p.suffix not in (".part", ".ytdl")),
                   key=lambda p: p.stat().st_size, reverse=True)
    if not files:
        raise RuntimeError("Download finished but no file was produced.")
    return files[0]


def info(url: str) -> dict:
    """Title, channel and length, without downloading anything."""
    with _youtube_guard(url), _ydl({}) as ydl:
        i = ydl.extract_info(url, download=False)
    return {"title": i.get("title") or "", "uploader": i.get("uploader") or i.get("channel") or "",
            "duration": float(i.get("duration") or 0), "is_live": bool(i.get("is_live")),
            "thumbnail": i.get("thumbnail") or "", "kind": i.get("_type") or "video"}


def youtube_words(url: str):
    """YouTube's own transcript of a video, word by word: ([{'w', 's', 'e'}, ...], language), or None if the video
    has none. Only the transcript in the language that was spoken is used, never a translation."""
    if not is_youtube(url):
        return None
    import json
    with _youtube_guard(url), _ydl({}) as ydl:
        i = ydl.extract_info(url, download=False)
        auto = i.get("automatic_captions") or {}
        key = next((k for k in auto if k.endswith("-orig")), None)
        if not key and i.get("language") in auto:
            key = i["language"]
        track = next((f for f in auto.get(key) or [] if f.get("ext") == "json3" and f.get("url")), None) if key else None
        if not track:
            return None
        raw = ydl.urlopen(track["url"]).read(40_000_000)
    return _caption_words(json.loads(raw)), key.replace("-orig", "")


def youtube_english_words(url: str):
    """YouTube's English captions of a video spoken in another language: ones a person wrote if there are any,
    otherwise YouTube's own translation of its transcript. Word list like youtube_words, or None."""
    if not is_youtube(url):
        return None
    import json
    with _youtube_guard(url), _ydl({}) as ydl:
        i = ydl.extract_info(url, download=False)
        tracks = []
        for group in (i.get("subtitles") or {}, i.get("automatic_captions") or {}):
            for k in ("en", "en-US", "en-GB"):
                tracks.append(next((f for f in group.get(k) or [] if f.get("ext") == "json3" and f.get("url")), None))
        track = next((t for t in tracks if t), None)
        if not track:
            return None
        raw = ydl.urlopen(track["url"]).read(40_000_000)
    words = _caption_words(json.loads(raw))
    return words or None


def _caption_words(data: dict) -> list:
    out = []
    for ev in data.get("events") or []:
        segs = [x for x in ev.get("segs") or [] if (x.get("utf8") or "").strip()]
        if not segs:
            continue
        t0, dur = float(ev.get("tStartMs") or 0), float(ev.get("dDurationMs") or 0)
        timed = len(segs) > 1 or "tOffsetMs" in segs[0]
        for x in segs:
            parts = x["utf8"].split()
            for n, w in enumerate(parts):
                if re.fullmatch(r"[\[(].*[\])]", w) or w in ("[", "]", "__"):
                    continue                      # [Music], [Applause], and words YouTube blanked out
                # a line with no word timings: its words are spread evenly over the time the line was on screen
                at = t0 + float(x.get("tOffsetMs") or 0) if timed else t0 + dur * n / max(1, len(parts))
                out.append({"w": w, "s": round(at / 1000, 2)})
    out.sort(key=lambda w: w["s"])
    for n, w in enumerate(out):
        nxt = out[n + 1]["s"] if n + 1 < len(out) else w["s"] + 0.4
        w["e"] = round(max(w["s"] + 0.08, min(nxt, w["s"] + 0.6)), 2)
    return out


_PREVIEWS: dict = {}


def preview(url: str) -> dict:
    """What the user will get from a link, checked before any work starts. The thumbnail comes back inline
    (the page may only load images from this site). Cached, so retyping a link costs nothing."""
    url = url.strip()
    if url in _PREVIEWS:
        return _PREVIEWS[url]
    i = info(url)
    if i["kind"] != "video" or not i["title"]:
        raise ValueError("That link is a channel or playlist, not a single video.")
    thumb = ""
    t = i.get("thumbnail") or ""
    if t.startswith("https://"):
        import base64
        import urllib.request
        try:
            req = urllib.request.Request(t, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip()
                data = r.read(600_000 + 1)
            if ctype in ("image/jpeg", "image/png", "image/webp") and len(data) <= 600_000:
                thumb = f"data:{ctype};base64," + base64.b64encode(data).decode()
        except Exception:
            thumb = ""
    out = {"title": i["title"][:200], "uploader": i["uploader"][:120], "duration": i["duration"],
           "is_live": i["is_live"], "thumb": thumb}
    if len(_PREVIEWS) > 300:
        _PREVIEWS.pop(next(iter(_PREVIEWS)))
    _PREVIEWS[url] = out
    return out


def save_thumb(job_dir: Path, url: str = "", video: Path = None) -> bool:
    """A small picture for the video list: the link's own thumbnail, or a frame from an uploaded file."""
    import base64
    out = Path(job_dir) / "clips" / "thumb.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if url:
            p = _PREVIEWS.get(url.strip()) or preview(url)
            if not p.get("thumb"):
                return False
            out.write_bytes(base64.b64decode(p["thumb"].split(",", 1)[1]))
            return True
        if video:
            d = probe(video).get("duration") or 0
            run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{min(3.0, d / 3):.2f}", "-i", str(video),
                 "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(out)])
            return out.is_file()
    except Exception:
        return False
    return False


def download_audio(url: str, job_dir: Path, on_progress=None) -> Path:
    """Audio only: a few seconds even for long videos, and all the AI needs to pick clips."""
    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if on_progress and d.get("status") == "downloading" and total:
            on_progress(d.get("downloaded_bytes", 0) / total)

    with _youtube_guard(url), _ydl({"format": "ba[ext=m4a]/ba/worst", "outtmpl": str(job_dir / "audio_src.%(ext)s"),
               "progress_hooks": [hook]}) as ydl:
        ydl.download([url])
    return _biggest(job_dir, "audio_src")


def download(url: str, job_dir: Path, height=720) -> Path:
    """The whole video. Used for shorter videos, where this is quicker than fetching pieces."""
    with _youtube_guard(url), _ydl({"format": _video_format(height), "merge_output_format": "mp4",
                                    "outtmpl": str(job_dir / "source.%(ext)s")}) as ydl:
        ydl.download([url])
    return _biggest(job_dir, "source")


def download_section(url: str, out_dir: Path, stem: str, start: float, end: float, height=720) -> Path:
    """Just one stretch of the video. The cut lands on a keyframe, so find_offset() pins the true start."""
    from yt_dlp.utils import download_range_func
    out_dir.mkdir(parents=True, exist_ok=True)
    with _youtube_guard(url), _ydl({"format": _video_format(height), "merge_output_format": "mp4",
               "outtmpl": str(out_dir / (stem + ".%(ext)s")),
               "download_ranges": download_range_func(None, [(max(0.0, start), end)])}) as ydl:
        ydl.download([url])
    return _biggest(out_dir, stem)


def find_offset(full: np.ndarray, part: np.ndarray, expected: float, search=20.0) -> float:
    """Where in the full audio (seconds) a downloaded piece really begins, by matching the sound itself."""
    n = min(len(part), 30 * 16000)
    a0 = max(0, int((expected - search) * 16000))
    hay = full[a0: int((expected + search) * 16000) + n].astype(np.float32)
    needle = part[:n].astype(np.float32)
    if n < 16000 or len(hay) < n or float(np.abs(needle).mean()) < 20:
        return expected  # too short or silent to match: trust the requested time
    size = 1 << (len(hay) + n).bit_length()
    corr = np.fft.irfft(np.fft.rfft(hay, size) * np.conj(np.fft.rfft(needle, size)), size)[: len(hay) - n + 1]
    return (a0 + int(np.argmax(corr))) / 16000


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise RuntimeError("This file has no video track.")
    if not any(s["codec_type"] == "audio" for s in data["streams"]):
        raise RuntimeError("This file has no audio track, so there is nothing to transcribe.")
    w, h = int(v["width"]), int(v["height"])
    if w * h > 3840 * 2160 or w < 16 or h < 16:
        raise RuntimeError("This video's resolution isn't supported (4K is the largest).")
    rot = str((v.get("side_data_list") or [{}])[0].get("rotation", "0"))
    if rot.lstrip("-") in ("90", "270"):
        w, h = h, w
    return {"width": w, "height": h, "duration": float(data["format"]["duration"])}


def extract_audio(src: Path, wav: Path):
    # first_pts=0 pads any gap before the audio starts, so second 0 of the wav is second 0 of the file
    # -t: never more audio than the longest video allowed, whatever the file claims about itself
    run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-t", str(int(config.MAX_VIDEO_HOURS * 3600) + 60),
         "-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_s16le", str(wav)])


def load_audio(wav: Path) -> np.ndarray:
    data, sr = sf.read(str(wav), dtype="int16")
    assert sr == 16000
    return data


def loudness_per_second(audio: np.ndarray) -> np.ndarray:
    """RMS level in dB for each second of audio."""
    n = len(audio) // 16000
    if n == 0:
        return np.zeros(1, dtype=np.float32)
    x = audio[: n * 16000].reshape(n, 16000).astype(np.float32) / 32768.0
    rms = np.sqrt((x ** 2).mean(axis=1) + 1e-10)
    return (20 * np.log10(rms)).astype(np.float32)
