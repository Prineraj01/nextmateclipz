"""Download ffmpeg and ffprobe once for Windows if they are not already installed on the system.
Run with:  python -m studio.fetch_ffmpeg"""
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

from . import config

# Official Gyan.dev Windows essentials release (recommended by ffmpeg.org)
GYAN_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
# Fallback mirror from GitHub yt-dlp release builds
GITHUB_URL = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"


def main():
    bin_dir = config.DATA_DIR / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = bin_dir / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    ffprobe_exe = bin_dir / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")

    if ffmpeg_exe.is_file() and ffprobe_exe.is_file():
        print(f"ffmpeg and ffprobe already present in {bin_dir}.")
        return

    if sys.platform != "win32":
        print("On Linux/macOS, please install ffmpeg using your system package manager:")
        print("  Ubuntu/Debian: sudo apt update && sudo apt install -y ffmpeg")
        print("  Fedora/RHEL:   sudo dnf install -y ffmpeg")
        print("  Arch Linux:    sudo pacman -S ffmpeg")
        print("  macOS:         brew install ffmpeg")
        return

    print("Downloading ffmpeg and ffprobe for Windows...")
    tmp_zip = bin_dir / "ffmpeg_temp.zip"

    urls = [GYAN_URL, GITHUB_URL]
    download_ok = False

    for url in urls:
        try:
            print(f"Fetching from {url.split('/')[2]}...")
            req = urllib.request.Request(url, headers={"User-Agent": "NextMate-Clipz-Installer/1.0"})
            with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_zip, "wb") as f:
                total = int(resp.headers.get("content-length", 0))
                downloaded = 0
                while True:
                    chunk = resp.read(2 * 1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        pct = int(downloaded * 100 / total)
                        print(f"\rDownloading: {pct}% ({downloaded // (1024 * 1024)} MB)...", end="", flush=True)
            print("\nExtracting ffmpeg.exe and ffprobe.exe...")
            with zipfile.ZipFile(tmp_zip) as z:
                found = 0
                for member in z.namelist():
                    base = Path(member).name.lower()
                    if base in ("ffmpeg.exe", "ffprobe.exe"):
                        target = bin_dir / Path(member).name
                        with z.open(member) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        print(f"Extracted: {target.name} ({target.stat().st_size // (1024 * 1024)} MB)")
                        found += 1
                if found >= 2:
                    download_ok = True
                    break
        except Exception as e:
            print(f"\nMirror failed: {e}")
            tmp_zip.unlink(missing_ok=True)
            continue
        finally:
            tmp_zip.unlink(missing_ok=True)

    if download_ok:
        print(f"\nSUCCESS: ffmpeg and ffprobe are installed and ready in {bin_dir}!")
    else:
        print("\nCould not automatically download ffmpeg.")
        print("Please install ffmpeg manually on Windows using PowerShell:")
        print("  winget install Gyan.FFmpeg")
        print("Or download from https://ffmpeg.org/download.html and add it to your PATH.")


if __name__ == "__main__":
    main()
