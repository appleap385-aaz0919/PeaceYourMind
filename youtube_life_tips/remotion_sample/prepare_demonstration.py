"""Prepare a local, original photo demonstration with timed Edge TTS captions."""
import argparse
import asyncio
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOOLS = ROOT / "work/media-tools"
sys.path.insert(0, str(ROOT / "work/vendor"))
import edge_tts
from PIL import Image


def duration(path):
    return float(subprocess.check_output([str(TOOLS / "ffprobe.exe"), "-v", "error", "-show_entries",
                                        "format=duration", "-of", "csv=p=0", str(path)]))


async def prepare(out: Path, storyboard: Path):
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    public = HERE / "public/generated" / out.name
    public.mkdir(parents=True, exist_ok=True)
    shutil.copy2(storyboard, out / "storyboard.png")
    with Image.open(storyboard) as source:
        source = source.convert("RGB")
        print("Storyboard:", source.size, flush=True)
        for i in range(len(plan["scenes"])):
            col, row = i % 2, i // 2
            box = (col * source.width // 2 + 2, row * source.height // 4 + 2,
                   (col + 1) * source.width // 2 - 2, (row + 1) * source.height // 4 - 2)
            panel = source.crop(box)
            panel.save(public / f"photo-{i:02d}.jpg", quality=97)
            if plan.get("screen_reconstruction"):
                pixels = panel.load()
                cx, cy = panel.width // 2, panel.height // 2
                white = lambda x, y: min(pixels[x, y]) > 230 and max(pixels[x, y]) - min(pixels[x, y]) < 20
                x1 = x2 = cx
                y1 = y2 = cy
                while x1 > 0 and white(x1 - 1, cy): x1 -= 1
                while x2 < panel.width - 1 and white(x2 + 1, cy): x2 += 1
                while y1 > 0 and white(cx, y1 - 1): y1 -= 1
                while y2 < panel.height - 1 and white(cx, y2 + 1): y2 += 1
                if not (0.25 < (x2 - x1) / panel.width < 0.6 and 0.6 < (y2 - y1) / panel.height < 0.95):
                    raise RuntimeError(f"Scene {i + 1}: cannot locate the blank phone display")
                plan["scenes"][i]["screenBox"] = [(x1 + 1) / panel.width, (y1 + 1) / panel.height,
                                                   (x2 - x1 - 2) / panel.width, (y2 - y1 - 2) / panel.height]
    for src, dest in [("malgun.ttf", "Malgun.ttf"), ("malgunbd.ttf", "Malgun-Bold.ttf")]:
        shutil.copy2(Path("C:/Windows/Fonts") / src, public / dest)
    scenes = []
    cursor = 0
    groups_path = out / "caption-groups.json"
    reviewed_groups = json.loads(groups_path.read_text(encoding="utf-8")) if groups_path.exists() else None
    if reviewed_groups is not None and len(reviewed_groups) != len(plan["scenes"]):
        raise RuntimeError("Reviewed caption groups must match every scene")
    for i, scene in enumerate(plan["scenes"]):
        audio = public / f"voice-{i:02d}.mp3"
        boundary_path = out / f"voice-{i:02d}-boundaries.json"
        if not (audio.exists() and boundary_path.exists()):
            words = []
            print(f"Voice {i + 1}/{len(plan['scenes'])}", flush=True)
            with audio.open("wb") as stream:
                communicate = edge_tts.Communicate(scene["narration"], "ko-KR-InJoonNeural",
                                                  rate=plan.get("voice_rate", "+8%"), boundary="WordBoundary")
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        stream.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        words.append({"text": chunk["text"], "startMs": chunk["offset"] / 10000,
                                      "endMs": (chunk["offset"] + chunk["duration"]) / 10000})
            boundary_path.write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
        words = json.loads(boundary_path.read_text(encoding="utf-8"))
        frames = math.ceil((duration(audio) + 0.13) * 15)
        # Edge's timestamps are used only for timing; caption words remain the approved script.
        original_words = scene["narration"].split()
        normalize = lambda text: re.sub(r"[^\w]", "", text)
        if len(words) != len(original_words) or any(normalize(a["text"]) != normalize(b)
                                                   for a, b in zip(words, original_words)):
            raise RuntimeError(f"Scene {i + 1}: TTS word boundaries differ from approved narration")
        captions, group = [], []
        for j, original in enumerate(original_words):
            group.append((original, words[j]))
            chars = len(" ".join(x[0] for x in group))
            next_chars = len(original_words[j + 1]) + 1 if j + 1 < len(original_words) else 0
            if original.endswith((".", "?", "!")) or chars + next_chars > 28 or j == len(original_words) - 1:
                captions.append({"text": " ".join(x[0] for x in group), "startMs": group[0][1]["startMs"],
                                 "endMs": group[-1][1]["endMs"], "timestampMs": None, "confidence": None})
                group = []
        for j, caption in enumerate(captions):
            caption["endMs"] = captions[j + 1]["startMs"] if j + 1 < len(captions) else frames / 15 * 1000
        if reviewed_groups is not None:
            groups = reviewed_groups[i]
            if " ".join(groups).split() != original_words:
                raise RuntimeError(f"Scene {i + 1}: caption grouping changed the approved narration")
            captions, word_index = [], 0
            for text in groups:
                count = len(text.split())
                captions.append({"text": text, "startMs": words[word_index]["startMs"],
                                 "endMs": words[word_index + count - 1]["endMs"],
                                 "timestampMs": None, "confidence": None})
                word_index += count
            for j, caption in enumerate(captions):
                caption["endMs"] = captions[j + 1]["startMs"] if j + 1 < len(captions) else frames / 15 * 1000
        scenes.append({**scene, "start": cursor, "frames": frames,
                       "image": f"generated/{out.name}/photo-{i:02d}.jpg",
                       "audio": f"generated/{out.name}/voice-{i:02d}.mp3", "captions": captions})
        cursor += frames
    if not 65 <= cursor / 15 <= 90:
        raise RuntimeError(f"Natural narration length must be 65–90s, got {cursor / 15:.2f}s")
    metadata = {**plan, "scenes": scenes, "frames": cursor, "fps": 15, "width": 720, "height": 1280,
                "assetFolder": f"generated/{out.name}", "spokenScript": " ".join(s["narration"] for s in scenes),
                "captionTiming": "Edge TTS WordBoundary; approved narration preserved"}
    (out / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Concatenate with the exact frame-aligned scene padding used in Remotion.
    wavs = []
    for i, scene in enumerate(scenes):
        target = out / f"voice-{i:02d}.wav"
        subprocess.run([str(TOOLS / "ffmpeg.exe"), "-v", "error", "-y", "-i", str(public / f"voice-{i:02d}.mp3"),
                        "-af", f"apad,atrim=duration={scene['frames'] / 15}", "-ar", "16000", "-ac", "1",
                        "-c:a", "pcm_s16le", str(target)], check=True)
        wavs.append(target)
    listing = out / "audio-list.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in wavs), encoding="utf-8")
    subprocess.run([str(TOOLS / "ffmpeg.exe"), "-v", "error", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-c:a", "pcm_s16le", str(out / "narration.wav")], check=True)
    print(json.dumps({"seconds": cursor / 15, "frames": cursor, "scenes": len(scenes),
                      "caption_pages": sum(len(s["captions"]) for s in scenes)}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--storyboard", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(prepare(args.out.resolve(), args.storyboard.resolve()))
