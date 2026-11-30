"""Normalize and inspect the actual sample MP4; never upload it."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "work/vendor"))
from PIL import Image, ImageDraw, ImageFont


def finish(out):
    tools = ROOT / "work/media-tools"
    ffmpeg, ffprobe = str(tools / "ffmpeg.exe"), str(tools / "ffprobe.exe")
    metadata = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    stem = metadata.get("outputStem", "life-tip-duvet-roll")
    raw = out / f"{stem}-render.mp4"
    final = out / f"{stem}.mp4"
    measured = subprocess.run([ffmpeg, "-hide_banner", "-i", str(raw), "-vn", "-af",
                              "loudnorm=I=-16:LRA=11:TP=-1.5:print_format=json", "-f", "null", "-"],
                             capture_output=True, text=True, check=True)
    loudness = json.loads(re.findall(r"\{[^{}]+\}", measured.stderr)[-1])
    (out / "loudness-input.json").write_text(json.dumps(loudness, indent=2) + "\n", encoding="utf-8")
    settings = ":".join(["loudnorm=I=-16:LRA=11:TP=-1.5", f"measured_I={loudness['input_i']}",
                         f"measured_LRA={loudness['input_lra']}", f"measured_TP={loudness['input_tp']}",
                         f"measured_thresh={loudness['input_thresh']}", f"offset={loudness['target_offset']}", "linear=true"])
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(raw), "-map", "0:v:0", "-map", "0:a:0",
                    "-c:v", "copy", "-af", settings, "-ar", "48000", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(final)], check=True)
    probe = json.loads(subprocess.check_output([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(final)]))
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    if (video["width"], video["height"], video["r_frame_rate"]) != (720, 1280, "15/1"):
        raise RuntimeError("Invalid video dimensions or fps")
    if not 65 <= float(probe["format"]["duration"]) <= 90:
        raise RuntimeError("Invalid output duration")
    subprocess.run([ffmpeg, "-v", "error", "-xerror", "-threads", "1", "-i", str(final), "-f", "null", "-"], check=True)
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(final), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(out / "final-audio.wav")], check=True)
    metadata = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    samples = []
    for i, scene in enumerate(metadata["scenes"]):
        for j, caption in enumerate(scene["captions"]):
            t = scene["start"] / 15 + (caption["startMs"] + caption["endMs"]) / 2000
            samples.append((f"scene-{i + 1:02d}-caption-{j + 1:02d}", t, caption["text"]))
    frame_dir = out / "review-frames"
    frame_dir.mkdir(exist_ok=True)
    font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 17)
    paths = []
    for name, t, text in samples:
        dest = frame_dir / f"{name}.jpg"
        subprocess.run([ffmpeg, "-v", "error", "-y", "-threads", "1", "-ss", str(t), "-i", str(final),
                        "-frames:v", "1", "-threads", "1", "-q:v", "2", str(dest)], check=True)
        paths.append(dest)
    for batch in range((len(paths) + 11) // 12):
        items = paths[batch * 12:batch * 12 + 12]
        sheet = Image.new("RGB", (1440, 2010), "#dce5e9")
        draw = ImageDraw.Draw(sheet)
        for j, image_path in enumerate(items):
            x, y = (j % 4) * 360, (j // 4) * 670
            with Image.open(image_path) as im:
                sheet.paste(im.resize((360, 640)), (x, y))
            draw.text((x + 5, y + 644), image_path.stem, font=font, fill="#17232a")
        sheet.save(out / f"contact-sheet-{batch + 1}.jpg", quality=95)
    mid_sheet = Image.new("RGB", (1440, 1340), "#dce5e9")
    draw = ImageDraw.Draw(mid_sheet)
    for i, scene in enumerate(metadata["scenes"]):
        group = [p for p in paths if p.name.startswith(f"scene-{i + 1:02d}-")]
        selected = group[len(group) // 2]
        x, y = i % 4 * 360, i // 4 * 670
        with Image.open(selected) as im:
            mid_sheet.paste(im.resize((360, 640)), (x, y))
        draw.text((x + 5, y + 644), f"Scene {i + 1}", font=font, fill="#17232a")
    mid_sheet.save(out / "all-scenes.jpg", quality=95)
    # Sidecar captions keep approved wording, rather than ASR guesses.
    def stamp(ms):
        ms = round(ms)
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    entries = []
    for scene in metadata["scenes"]:
        for caption in scene["captions"]:
            start, end = (scene["start"] / 15 * 1000 + caption[k] for k in ("startMs", "endMs"))
            entries.append(f"{len(entries) + 1}\n{stamp(start)} --> {stamp(end)}\n{caption['text']}\n")
    (out / "captions.srt").write_text("\n".join(entries), encoding="utf-8")
    receipt = {"technical_checks": "pass", "width": 720, "height": 1280, "fps": 15,
               "duration_seconds": float(probe["format"]["duration"]), "audio_codec": audio["codec_name"],
               "decoded_entire_file": True, "sampled_caption_frames": len(paths),
               "sha256": hashlib.sha256(final.read_bytes()).hexdigest(), "uploaded": False}
    (out / "technical-review.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    finish(parser.parse_args().out.resolve())
