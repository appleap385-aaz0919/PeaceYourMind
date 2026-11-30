"""Install the optional sample/research tools within this project only."""
from pathlib import Path
import hashlib
import json
import shutil
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "work" / "media-tools"


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    print(f"Downloading {target.name}", flush=True)
    partial = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
    partial.replace(target)


def main() -> None:
    TOOLS.mkdir(parents=True, exist_ok=True)
    version = "2026.11.23"
    base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{version}/"
    download(base + "SHA2-256SUMS", TOOLS / "yt-dlp-SHA2-256SUMS")
    exe = TOOLS / "yt-dlp.exe"
    download(base + exe.name, exe)
    expected = next(line.split()[0] for line in (TOOLS / "yt-dlp-SHA2-256SUMS").read_text().splitlines()
                    if line.split()[-1].lstrip("*") == exe.name)
    if hashlib.sha256(exe.read_bytes()).hexdigest() != expected:
        raise RuntimeError("yt-dlp release checksum mismatch")
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        source = shutil.which(name)
        if not source:
            raise RuntimeError(f"Existing {name} installation is missing")
        target = TOOLS / name
        if not target.exists():
            shutil.copy2(source, target)
    archive = TOOLS / "whisper-bin-x64-b5907.zip"
    download("https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip", archive)
    destination = TOOLS / "whisper"
    with zipfile.ZipFile(archive) as source:
        for name in source.namelist():
            if not (destination / name).resolve().is_relative_to(destination.resolve()):
                raise RuntimeError("Unsafe archive path")
        source.extractall(destination)
    model = TOOLS / "models" / "ggml-small-q5_1.bin"
    download("https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin", model)
    records = {}
    for path in [exe, TOOLS / "ffmpeg.exe", TOOLS / "ffprobe.exe", archive, model]:
        records[str(path.relative_to(TOOLS))] = {
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    (TOOLS / "runtime-lock.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    print("Project-local tools ready; no PATH or user configuration changed.", flush=True)


if __name__ == "__main__":
    main()
