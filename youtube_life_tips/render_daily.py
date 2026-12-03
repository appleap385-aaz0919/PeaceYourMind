"""Render one newly generated daily storyboard and Korean narration to a Short.

Layout (2026-11-30): each scene's portrait photo fills a 720x780 box under the heading, with a
blurred copy of the same photo behind it; the narration appears as speech-timed subtitle pages
below the photo; the photo moves with a slow zoom. The previous layout placed a 543x362 landscape
crop at 672x448, about a third of the frame, with a fixed four-line caption.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from life_schedule import release_key
from background_process import hidden_process_options
from editorial import MAX_SCENES, STORYBOARD_MIN_ASPECT, demo_storyboard_grid, validate_script
from video_limits import MIN_DURATION_SECONDS, MAX_DURATION_SECONDS, validate_duration
from reliability import atomic_json


ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work" / "daily"
VENDOR = ROOT / "work" / "vendor"
WIDTH, HEIGHT, FPS = 720, 1280, 15
PHOTO_TOP, PHOTO_HEIGHT = 236, 780
SUBTITLE_TOP, SUBTITLE_HEIGHT, SUBTITLE_LINE = 1024, 160, 54
TEXT_WIDTH = 632
SUBTITLE_MAX_LINES = 2
ZOOM_END = 1.04
CROSSFADE_SECONDS = 0.12
BACKGROUND = "#20281f"
VOICE = "ko-KR-InJoonNeural"


def run(args: list[str]) -> bytes:
    result = subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **hidden_process_options())
    return result.stdout


def media_duration(path: Path) -> float:
    value = run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ])
    return float(value.decode("ascii").strip())


def dimensions(path: Path) -> tuple[int, int]:
    result = run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", str(path),
    ])
    stream = json.loads(result)["streams"][0]
    return int(stream["width"]), int(stream["height"])


def has_audio(path: Path) -> bool:
    result = run([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_type", "-of", "json", str(path),
    ])
    return bool(json.loads(result).get("streams"))


def load_content(path: Path, requested_date: date) -> dict[str, Any]:
    content = json.loads(path.read_text(encoding="utf-8"))
    if content.get("date") != requested_date.isoformat():
        raise ValueError("content.json date must match the requested Korea date")
    scenes, sources = content.get("scenes"), content.get("sources")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("content.json must contain scenes matched to the script")
    if not isinstance(sources, list) or len(sources) < 2:
        raise ValueError("content.json must contain at least two verified sources")
    for index, scene in enumerate(scenes, start=1):
        if not scene.get("narration", "").strip() or not scene.get("caption", "").strip():
            raise ValueError(f"scene {index} needs narration and caption")
    if not content.get("topic") or not content.get("hook") or not content.get("title"):
        raise ValueError("content.json needs topic, hook, and title")
    if any(not item.get("title") or not item.get("url", "").startswith("https://") for item in sources):
        raise ValueError("each source must have a title and https URL")
    validate_script(content)
    return content


def words_path(voice_path: Path) -> Path:
    return voice_path.with_suffix(".words.json")


async def synthesize_segments(
    scenes: list[dict[str, str]], output_paths: list[Path], *, rate: str = "+8%"
) -> None:
    """Synthesize each scene and keep Edge TTS word timings beside its audio for subtitles."""
    if not VENDOR.is_dir():
        raise RuntimeError("local TTS package folder work/vendor is missing")
    sys.path.insert(0, str(VENDOR))
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("Edge TTS is not installed in work/vendor; daily run skipped") from exc
    for scene, output in zip(scenes, output_paths, strict=True):
        communicate = edge_tts.Communicate(scene["narration"], VOICE, rate=rate, pitch="+1Hz",
                                           boundary="WordBoundary")
        words = []
        with output.open("wb") as stream:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    stream.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    words.append({"text": chunk["text"], "start": chunk["offset"] / 10_000_000,
                                  "end": (chunk["offset"] + chunk["duration"]) / 10_000_000})
        words_path(output).write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")


def voice_signature(content: dict) -> str:
    value = {"narration": [scene["narration"] for scene in content["scenes"]],
             "rate": content.get("voice_rate", "+8%"), "voice": VOICE, "pitch": "+1Hz"}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def cached_voice_paths(content: dict, cache_dir: Path) -> list[Path] | None:
    manifest = cache_dir / "voice-cache.json"
    if not manifest.exists():
        return None
    cache = json.loads(manifest.read_text(encoding="utf-8"))
    paths = [cache_dir / f"voice-{index}.mp3" for index in range(len(content["scenes"]))]
    if (cache.get("narration_sha256") != voice_signature(content)
            or cache.get("file_sha256") != [hashlib.sha256(path.read_bytes()).hexdigest()
                                           if path.is_file() else None for path in paths]):
        return None
    return paths


def save_voice_cache(content: dict, cache_dir: Path, paths: list[Path]) -> None:
    atomic_json(cache_dir / "voice-cache.json", {
        "narration_sha256": voice_signature(content),
        "file_sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths],
    })


def split_storyboard(path: Path, columns: int = 2, rows: int = 2) -> list[Image.Image]:
    """Crop one generated sheet into its panels, following white row gutters when present."""
    if not path.is_file():
        raise FileNotFoundError(f"today's newly generated {path.name} is missing")
    sample_dir = (ROOT / "work" / "sample").resolve()
    if sample_dir in path.resolve().parents:
        raise ValueError("sample assets are not valid daily artwork")
    with Image.open(path) as opened:
        storyboard = opened.convert("RGB")
    width, height = storyboard.size
    if width < 768 or height < 1152 or height / width < STORYBOARD_MIN_ASPECT:
        raise ValueError("storyboard must be a high-resolution portrait grid")
    boundaries = [0]
    for row in range(1, rows):
        expected = row * height // rows
        search = max(12, height // rows // 5)
        step = max(1, width // 128)
        white_rows = []
        for y in range(max(1, expected - search), min(height - 1, expected + search)):
            samples = [storyboard.getpixel((x, y)) for x in range(0, width, step)]
            ratio = sum(min(pixel) >= 235 for pixel in samples) / len(samples)
            if ratio >= 0.9:
                white_rows.append(y)
        groups = []
        for y in white_rows:
            if not groups or y > groups[-1][-1] + 1:
                groups.append([y])
            else:
                groups[-1].append(y)
        seams = [group for group in groups if len(group) >= 3]
        if seams:
            seam = min(seams, key=lambda group: abs((group[0] + group[-1]) / 2 - expected))
            boundaries.append((seam[0] + seam[-1]) // 2)
        else:
            boundaries.append(expected)
    boundaries.append(height)
    gutter_x, gutter_y = max(4, round(width * 0.008)), max(4, round(height * 0.005))
    boxes = [(col * width // columns + (gutter_x if col else 0),
              boundaries[row] + (gutter_y if row else 0),
              (col + 1) * width // columns - (gutter_x if col < columns - 1 else 0),
              boundaries[row + 1] - (gutter_y if row < rows - 1 else 0))
             for row in range(rows) for col in range(columns)]
    return [trim_white_border(storyboard.crop(box)) for box in boxes]


def trim_white_border(panel: Image.Image, limit: float = 0.08) -> Image.Image:
    """Remove leftover gutter lines so a generated sheet's uneven white seams do not frame the photo."""
    width, height = panel.size

    def white(points) -> bool:
        samples = [panel.getpixel(point) for point in points]
        return sum(min(pixel) >= 245 for pixel in samples) >= 0.97 * len(samples)

    step_x, step_y = max(1, width // 120), max(1, height // 120)
    left, top, right, bottom = 0, 0, width, height
    while left < width * limit and white([(left, y) for y in range(0, height, step_y)]):
        left += 1
    while right > width * (1 - limit) and white([(right - 1, y) for y in range(0, height, step_y)]):
        right -= 1
    while top < height * limit and white([(x, top) for x in range(left, right, step_x)]):
        top += 1
    while bottom > height * (1 - limit) and white([(x, bottom - 1) for x in range(left, right, step_x)]):
        bottom -= 1
    return panel.crop((left, top, right, bottom)) if (left, top, right, bottom) != (0, 0, width, height) else panel


def scene_layers(panel: Image.Image) -> tuple[Image.Image, Image.Image, tuple[int, int]]:
    """Backdrop canvas, the fully visible photo, and its position inside the photo box.

    The photo is contained, never cropped, so hands, tools and results stay visible. A blurred,
    darkened copy of the same panel fills the rest of the full-width photo box.
    """
    box = (WIDTH, PHOTO_HEIGHT)
    backdrop = ImageOps.fit(panel, box, method=Image.Resampling.LANCZOS)
    backdrop = ImageEnhance.Brightness(backdrop.filter(ImageFilter.GaussianBlur(28))).enhance(0.42)
    canvas = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    canvas.paste(backdrop, (0, PHOTO_TOP))
    photo = ImageOps.contain(panel, box, method=Image.Resampling.LANCZOS)
    offset = ((WIDTH - photo.width) // 2, PHOTO_TOP + (PHOTO_HEIGHT - photo.height) // 2)
    return canvas, photo, offset


def place_photo(canvas: Image.Image, photo: Image.Image, offset: tuple[int, int], zoom: float = 1.0) -> Image.Image:
    frame = canvas.copy()
    if zoom > 1.0001:
        width, height = photo.size
        enlarged = photo.resize((round(width * zoom), round(height * zoom)), Image.Resampling.BICUBIC)
        left, top = (enlarged.width - width) // 2, (enlarged.height - height) // 2
        photo = enlarged.crop((left, top, left + width, top + height))
    frame.paste(photo, offset)
    return frame


def load_panels(path: Path, columns: int = 2, rows: int = 2) -> list[Image.Image]:
    """Scene backgrounds for one sheet: photo placed in the full-width box, no text yet."""
    return [place_photo(*scene_layers(panel)) for panel in split_storyboard(path, columns, rows)]


def scene_panels(day_dir: Path, content: dict[str, Any]) -> list[Image.Image]:
    """Raw scene photos from portrait 2x2 sheets, or from a legacy single storyboard."""
    scenes = content["scenes"]
    grid = content.get("storyboard_grid") or demo_storyboard_grid(len(scenes))
    if "sheets" in grid:
        panels: list[Image.Image] = []
        for sheet in range(1, grid["sheets"] + 1):
            panels.extend(split_storyboard(day_dir / f"storyboard-{sheet}.png", grid["columns"], grid["rows"]))
        return panels[:len(scenes)]
    panels = split_storyboard(day_dir / "storyboard.png", grid["columns"], grid["rows"])
    return [panels[scene.get("panel_index", index)] for index, scene in enumerate(scenes)]


def fonts() -> tuple[ImageFont.FreeTypeFont, ImageFont.FreeTypeFont, ImageFont.FreeTypeFont]:
    """Heading, subtitle and small label fonts."""
    regular, bold = Path("C:/Windows/Fonts/malgun.ttf"), Path("C:/Windows/Fonts/malgunbd.ttf")
    if not regular.is_file() or not bold.is_file():
        raise RuntimeError("Korean Malgun fonts are required for readable captions")
    return (
        ImageFont.truetype(str(bold), 43),
        ImageFont.truetype(str(bold), 38),
        ImageFont.truetype(str(regular), 24),
    )


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines():
        current = ""
        for word in paragraph.split():
            if draw.textlength(word, font=font) > max_width:
                raise ValueError(f"Text cannot fit without clipping: {word!r}")
            candidate = f"{current} {word}".strip()
            if current and draw.textlength(candidate, font=font) > max_width:
                lines.append(current)
                current = word
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines


def checked_text_lines(draw, text, font, width, max_lines, label):
    lines = wrap_text(draw, text, font, width)
    if not lines or len(lines) > max_lines:
        raise ValueError(f"{label} needs {len(lines)} lines; maximum is {max_lines}. Shorten the wording; never truncate it.")
    return lines


def fitted_text(draw, text, font, width, max_lines, min_size, label):
    """Reflow and modestly resize; retain every word and a readable minimum."""
    error = None
    for size in range(font.size, min_size - 1, -2):
        candidate = font.font_variant(size=size)
        for wording in (text, " ".join(text.split())):
            try:
                return checked_text_lines(draw, wording, candidate, width, max_lines, label), candidate
            except ValueError as exc:
                error = exc
    raise error


def display_heading(hook, heading, index):
    """Show the approved hook first, then each scene's heading."""
    return hook if index == 0 else heading or hook


def word_starts(tokens: list[str], words: list[dict] | None, duration: float) -> list[float]:
    """Start time of each narration token from Edge TTS word boundaries, else by text length."""
    def normalized(text: str) -> str:
        return re.sub(r"[\W_]+", "", text)

    if words:
        token_text = [normalized(token) for token in tokens]
        joined = "".join(token_text)
        owner = [index for index, text in enumerate(token_text) for _ in text]
        starts: list[float | None] = [None] * len(tokens)
        cursor = 0
        for word in words:
            text = normalized(str(word.get("text", "")))
            if not text:
                continue
            position = joined.find(text, cursor)
            if position < 0 or position - cursor > 12:
                continue
            token = owner[position]
            if starts[token] is None:
                starts[token] = max(0.0, float(word.get("start", 0.0)))
            cursor = position + len(text)
        if tokens and sum(value is not None for value in starts) >= 0.6 * len(tokens):
            previous = 0.0
            filled = []
            for value in starts:
                previous = value if value is not None and value >= previous else previous
                filled.append(previous)
            return filled
    lengths = [max(1, len(normalized(token))) for token in tokens]
    total = sum(lengths) or 1
    starts, cursor = [], 0.0
    for length in lengths:
        starts.append(cursor)
        cursor += duration * length / total
    return starts


# Where a subtitle page or line may end. Filling each page to the width split phrases such as
# "그 막에 덜 / 달라붙고요" and "조금씩 나오는 / 상태로" (2026-12-01), so breaks now prefer
# punctuation, then clause endings, and avoid separating a short modifier from the word it
# modifies.
SENTENCE_END = re.compile(r"[.?!…]['\"’”)]*$")
PAUSE_END = re.compile(r"[,;:…]['\"’”)]*$")
CLAUSE_ENDINGS = ("면서", "지만", "는데", "은데", "니까", "려면", "도록", "거나", "든지", "어도", "아도", "해도",
                  "다가", "고", "면", "서", "며")
MODIFIERS = {"덜", "더", "잘", "안", "못", "꼭", "좀", "꽤", "다", "또", "바로", "아주", "너무", "가장", "제일", "조금",
             "살짝", "같이", "함께", "먼저", "계속", "미리", "다시", "그", "이", "저", "그런", "이런", "저런", "어떤",
             "다른", "모든", "각", "새", "몇", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열",
             "반", "여러", "약", "첫", "헌", "맨", "온갖", "총", "매"}
PAGE_COST, SHORT_PAGE_COST, SHORT_PAGE_CHARS = 2.0, 3.0, 7
# A page break is a cut in time; its two lines are read together, so where a page ends matters more.
PAGE_BREAK_WEIGHT = 1.5
# 2026-12-02: breaks still split "반 / 센티", "새어 / 나와", "바느질 / 자국", "접어 올린 / 천", "씻을 ‖ 땐" and
# "열 수 / 있는". Korean phrases end in a particle or verb ending; a word without one leans on the next
# word, and some words never start a line. Measured on 1,187 past scene narrations before adoption
# (PRODUCTION_FAILURES.md). Known gap: nouns ending like -아 verb forms (철사, 도마) still count as verbs.
SINO_NUMBER = re.compile(r"[일이삼사오육칠팔구십백천만]{2,}")
PARTICLE_OR_ENDING = set("이가을를은는에서로와과도만의께랑나든요지터럼다씩쯤큼고면며게니데죠까자록듯채야라냐네래테")
EO_VOWELS = {0, 1, 4, 6, 9, 10, 14}  # ㅏ ㅐ ㅓ ㅕ ㅘ ㅙ ㅝ: 잘라, 꺼내, 새어, 붙여, 놔, 돼, 줘
NOT_EO = ("에서", "께서", "부터", "보다", "마다")
PARTICLES = r"(?:에서|에는|에도|에만|으로|로|에|은|는|이|가|을|를|도|만|까지|부터|마다|의|예요|이에요|죠|처럼)?"
# Dependent nouns ("씻을 땐", "쓰는 게", "3밀리미터 정도") and place nouns ("빨대 밖에서", "천 사이에").
DEPENDENT = re.compile(r"(?:것|거|건|걸|게|수|때|땐|데|뿐|듯|채|적|만큼|대로|정도|동안|중)" + PARTICLES)
PLACE = re.compile(r"(?:밖|안|위|아래|밑|옆|뒤|앞|속|사이|끝|쪽|가운데|주변|근처|대신|전|후)(?:쪽)?" + PARTICLES)
# One predicate: 새어 나와요, 눌러 주면, 넣어 두세요, 붙어 있어요.
AUXILIARY = re.compile(
    r"(?:주|드리|두|보|버리|나오|나가|내|있으|놓으)(?:세요|면|면서|려면|니까|도록)"
    r"|(?:주|드리|두|보|버리|나오|나가|내|있|놓)(?:고|는|지|기|게|지만)"
    r"|(?:줘|드려|둬|봐|버려|나와|나가|내|있어|놓아|놔)(?:요|야|도|서)?"
    r"|(?:준|줄|드린|둔|둘|본|볼|버린|버릴|나온|나올|낸|낼|있는|있을|놓은|놓을)")
EXIST = re.compile(r"(?:있|없)\w*")
NEGATION = re.compile(r"마(?:세요|요)|말(?:고|아요|아야|라|기)|않\w*|못(?:해|하|한)\w*")
BECOME = re.compile(r"(?:해|돼)(?:요|서|도|야)?|(?:했|됐)(?:어요|어|고|는데|지만)"
                    r"|(?:하|되)(?:면|고|는|지|게|도록|세요|면서|려면|니까|기)|된|될|합니다|됩니다")
HALF = re.compile(r"반(?:에서|이면|정도|쯤|만|은|이|을|씩|이나)?")
BARE_COST = 3.0


def plain_word(token: str) -> str:
    return re.sub(r"[,.?!…;:'\"’”)\]]+$", "", token)


def is_eo_form(word: str) -> bool:
    """An -어/-아 verb form such as 새어, 눌러, 꺼내; particles such as 에서 or 가 only look like one."""
    if not word or not "가" <= word[-1] <= "힣" or word.endswith(NOT_EO) or word.endswith(CLAUSE_ENDINGS):
        return False
    if len(word) > 1 and word.endswith("가"):
        return False
    code = ord(word[-1]) - 0xAC00
    return code % 28 == 0 and (code // 28) % 21 in EO_VOWELS


def leans_on_next(word: str) -> bool:
    """A noun, adverb or modifier form without a particle or verb ending."""
    if not word or not "가" <= word[-1] <= "힣":
        return False
    # The topic particle 는 follows only a vowel, so 입는, 있는, 녹는 are modifier forms.
    if word.endswith("는") and len(word) > 1 and "가" <= word[-2] <= "힣" and (ord(word[-2]) - 0xAC00) % 28:
        return True
    # Nouns such as 빨대, 냄새, 침대 end like the -애 verb forms 해, 꺼내, 보내.
    if len(word) > 1 and (ord(word[-1]) - 0xAC00) // 28 % 21 in (1, 10) and not word.endswith(("해", "돼", "내")):
        return word[-1] not in PARTICLE_OR_ENDING
    return word[-1] not in PARTICLE_OR_ENDING and not is_eo_form(word)


def binds(word: str, following: str) -> bool:
    """True when a break between these two words splits one phrase."""
    if DEPENDENT.fullmatch(following):
        return True
    # Nouns such as 도마 or 필터 end like -어 forms, so only a word with a particle or ending is free.
    open_word = word[-1] not in PARTICLE_OR_ENDING or leans_on_next(word) or word.endswith(("는", "은", "던"))
    if PLACE.fullmatch(following) and following != "안" and open_word:
        return True
    # "한 시간 / 반", "작은술로 / 반"; "물을 / 반 컵" stays free.
    if HALF.fullmatch(following) and not word.endswith(tuple("을를이가은는에")):
        return True
    return ((is_eo_form(word) and AUXILIARY.fullmatch(following) is not None)
            or (word.endswith("고") and following.startswith("있"))
            or (word == "수" and EXIST.fullmatch(following) is not None)
            or (word.endswith("지") and NEGATION.fullmatch(following) is not None)
            or (word.endswith(("게", "야")) and BECOME.fullmatch(following) is not None))


def break_cost(token: str, following: str | None = None) -> float:
    """Cost of ending a subtitle page or line after this word, before `following` when known."""
    if PAUSE_END.search(token) or SENTENCE_END.search(token):
        return 0.0
    word = plain_word(token)
    if not word:
        return 1.5
    if token in MODIFIERS or re.fullmatch(r"[\d~.,%]+", token) or SINO_NUMBER.fullmatch(word):
        return 6.0
    if following is not None and plain_word(following) and binds(word, plain_word(following)):
        return 6.0
    # "속에서" ends in the place particle 에서, not the clause ending 서.
    if len(token) > 1 and token.endswith(CLAUSE_ENDINGS) and not token.endswith("에서"):
        return 0.5
    return BARE_COST if leans_on_next(word) else 1.5


def sentence_spans(tokens: list[str]) -> list[tuple[int, int]]:
    """Token ranges of each sentence; a one-word sentence joins its neighbour as before."""
    spans, start = [], 0
    for index, token in enumerate(tokens):
        if SENTENCE_END.search(token) and index + 1 - start >= 2:
            spans.append((start, index + 1))
            start = index + 1
    if start < len(tokens):
        if spans and len(tokens) - start < 2:
            spans[-1] = (spans[-1][0], len(tokens))
        else:
            spans.append((start, len(tokens)))
    return spans


def split_sentence(tokens: list[str], start: int, end: int,
                   draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont) -> list[list[int]]:
    """Fewest well-placed pages of at most two lines for one sentence (dynamic programming)."""
    best: dict[int, tuple[float, list[int]]] = {start: (0.0, [])}
    for stop in range(start + 1, end + 1):
        for begin in range(max(start, stop - 24), stop):
            if begin not in best:
                continue
            text = " ".join(tokens[begin:stop])
            lines = best_lines(text, draw, font)
            if lines is None:
                continue
            # A small under-fill term breaks ties toward evenly filled pages. The page's own line break
            # counts too; a page whose only fitting break is "새어 / 나와" splits elsewhere (2026-12-02).
            fill = min(1.0, draw.textlength(text, font=font) / (SUBTITLE_MAX_LINES * TEXT_WIDTH))
            cost = best[begin][0] + PAGE_COST + 0.5 * (1 - fill) ** 2 + lines[0]
            if len(text.replace(" ", "")) < SHORT_PAGE_CHARS:
                cost += SHORT_PAGE_COST
            if stop < end:
                cost += PAGE_BREAK_WEIGHT * break_cost(tokens[stop - 1], tokens[stop])
            if stop not in best or cost < best[stop][0]:
                best[stop] = (cost, best[begin][1] + [stop])
    cuts = best[end][1]
    return [list(range(a, b)) for a, b in zip([start, *cuts[:-1]], cuts)]


def best_lines(text: str, draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont) -> tuple[float, list[str]] | None:
    """Cost and text of the best one- or two-line layout, or None when the text needs more lines."""
    if draw.textlength(text, font=font) <= TEXT_WIDTH:
        return 0.0, [text]
    tokens = text.split()
    options = []
    for cut in range(1, len(tokens)):
        first, second = " ".join(tokens[:cut]), " ".join(tokens[cut:])
        widths = draw.textlength(first, font=font), draw.textlength(second, font=font)
        if max(widths) <= TEXT_WIDTH:
            options.append((break_cost(tokens[cut - 1], tokens[cut]) + 2 * abs(widths[0] - widths[1]) / TEXT_WIDTH,
                            [first, second]))
    return min(options, key=lambda option: option[0]) if options else None


def subtitle_lines(text: str, draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont) -> list[str] | None:
    """Two balanced lines broken at the best boundary, or None when the text needs more.

    Text with explicit line breaks keeps them and goes to fitted_text instead.
    """
    if "\n" in text:
        return None
    layout = best_lines(text, draw, font)
    return layout[1] if layout else None


def subtitle_pages(narration: str, words: list[dict] | None, duration: float,
                   draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont) -> list[dict[str, Any]]:
    """Split the exact narration into pages of at most two lines, timed to the voice."""
    tokens = narration.split()
    starts = word_starts(tokens, words, duration)
    groups = [group for start, end in sentence_spans(tokens) for group in split_sentence(tokens, start, end, draw, font)]
    pages = []
    for number, group in enumerate(groups):
        start = 0.0 if number == 0 else starts[group[0]]
        end = duration if number == len(groups) - 1 else starts[groups[number + 1][0]]
        pages.append({"text": " ".join(tokens[i] for i in group), "start": round(start, 3), "end": round(max(end, start), 3)})
    return pages


def validate_layout(content):
    draw = ImageDraw.Draw(Image.new("RGB", (WIDTH, HEIGHT)))
    hook_font, subtitle_font, _ = fonts()
    fitted_text(draw, content["hook"], hook_font, 630, 2, 36, "hook")
    for i, scene in enumerate(content["scenes"]):
        fitted_text(draw, display_heading(content["hook"], scene.get("heading"), i), hook_font, TEXT_WIDTH, 2, 36, f"scene {i + 1} heading")
        # Subtitles show the narration itself; every word must fit one subtitle line.
        wrap_text(draw, scene.get("narration", ""), subtitle_font, TEXT_WIDTH)
    scene_count = len(content["scenes"])
    grid = content.get("storyboard_grid") or demo_storyboard_grid(scene_count)
    if any(type(grid.get(key)) is not int or grid[key] < 1 for key in ("columns", "rows")):
        raise ValueError("storyboard_grid dimensions must be positive integers")
    if "sheets" in grid:
        if scene_count > MAX_SCENES:
            raise ValueError(f"use at most {MAX_SCENES} scenes; split the explanation less finely")
        if grid != demo_storyboard_grid(scene_count):
            raise ValueError("storyboard_grid must use portrait 2x2 sheets with one panel per scene")
    elif grid["columns"] not in (2, 3) or grid["rows"] != math.ceil(scene_count / grid["columns"]):
        raise ValueError("storyboard_grid must have two or three columns and one panel per scene")
    for i, scene in enumerate(content["scenes"]):
        index = scene.get("panel_index", i)
        if type(index) is not int or index != i:
            raise ValueError("Every scene must use its own row-major storyboard panel")


def draw_header(image: Image.Image, hook: str, heading: str | None, index: int, scene_count: int,
                hook_font: ImageFont.FreeTypeFont, small_font: ImageFont.FreeTypeFont) -> None:
    draw = ImageDraw.Draw(image)
    draw.text((44, 48), "살림 한 수", font=small_font, fill="#b9cdb0")
    draw.text((WIDTH - 44, 51), "AI 재현", font=small_font, fill="#bec8b9", anchor="ra")
    heading_lines, fitted = fitted_text(draw, display_heading(hook, heading, index), hook_font, TEXT_WIDTH, 2, 36, "heading")
    for line_index, line in enumerate(heading_lines):
        draw.text((44, 112 + line_index * 57), line, font=fitted, fill="#f9f6ee")
    draw.text((44, 1194), f"{index + 1:02d} / {scene_count}", font=small_font, fill="#a5b39f")
    draw.rectangle((44, 1237, WIDTH - 44, 1241), fill="#495143")


def subtitle_strip(text: str, subtitle_font: ImageFont.FreeTypeFont) -> Image.Image:
    strip = Image.new("RGB", (WIDTH, SUBTITLE_HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(strip)
    if text.strip():
        lines, fitted = subtitle_lines(text, draw, subtitle_font), subtitle_font
        if lines is None:
            lines, fitted = fitted_text(draw, text, subtitle_font, TEXT_WIDTH, SUBTITLE_MAX_LINES, 32, "subtitle")
        y = SUBTITLE_HEIGHT // 2 - (len(lines) - 1) * SUBTITLE_LINE // 2
        for line in lines:
            draw.text((WIDTH // 2, y), line, font=fitted, fill="#f9f6ee", anchor="mm")
            y += SUBTITLE_LINE
    return strip


def overlay_for_scene(
    scene_image: Image.Image,
    caption: str,
    hook: str,
    index: int,
    hook_font: ImageFont.FreeTypeFont,
    caption_font: ImageFont.FreeTypeFont,
    small_font: ImageFont.FreeTypeFont,
    scene_count: int = 4,
    heading: str | None = None,
) -> Image.Image:
    """One still frame: header, the given subtitle page, counter and progress track."""
    image = scene_image.copy().convert("RGB")
    draw_header(image, hook, heading, index, scene_count, hook_font, small_font)
    image.paste(subtitle_strip(caption, caption_font), (0, SUBTITLE_TOP))
    return image


def crossfade(outgoing: Image.Image, incoming: Image.Image, alpha: float) -> Image.Image:
    """Dissolve only the photo box between scenes.

    Blending whole frames put the outgoing and incoming subtitles and headings on top of each other
    for the length of the fade (2026-12-02 pm final review), so text regions switch at once.
    """
    box = (0, PHOTO_TOP, WIDTH, PHOTO_TOP + PHOTO_HEIGHT)
    frame = incoming.copy()
    frame.paste(Image.blend(outgoing.crop(box), incoming.crop(box), alpha), box[:2])
    return frame


def render_video(day_dir: Path, content: dict[str, Any], voice_paths: list[Path], output: Path) -> None:
    validate_script(content)
    validate_layout(content)
    lengths = [media_duration(path) for path in voice_paths]
    starts: list[float] = []
    cursor = 0.0
    for length in lengths:
        starts.append(cursor)
        cursor += length
    total = cursor
    validate_duration(total)

    voice = day_dir / "narration.mp3"
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for path in voice_paths:
        args.extend(["-i", str(path)])
    filters, labels = [], []
    for i in range(len(voice_paths)):
        filters.append(f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a{i}]")
        labels.append(f"[a{i}]")
    # Concatenate, then normalize speech loudness for phone playback without changing duration.
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[out]")
    args.extend([
        "-filter_complex", ";".join(filters), "-map", "[out]", "-threads", "1",
        "-c:a", "libmp3lame", "-q:a", "4", str(voice),
    ])
    run(args)

    scenes = content["scenes"]
    scene_count = len(scenes)
    panels = scene_panels(day_dir, content)
    hook_font, subtitle_font, small_font = fonts()
    draw = ImageDraw.Draw(Image.new("RGB", (WIDTH, HEIGHT)))
    layers, pages, strips = [], [], []
    for index, (scene, panel, voice_path, length) in enumerate(zip(scenes, panels, voice_paths, lengths, strict=True)):
        canvas, photo, offset = scene_layers(panel)
        draw_header(canvas, content["hook"], scene.get("heading"), index, scene_count, hook_font, small_font)
        layers.append((canvas, photo, offset))
        timing = json.loads(words_path(voice_path).read_text(encoding="utf-8")) if words_path(voice_path).is_file() else None
        scene_pages = subtitle_pages(scene["narration"], timing, length, draw, subtitle_font)
        pages.append(scene_pages)
        strips.append([subtitle_strip(page["text"], subtitle_font) for page in scene_pages])

    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = subprocess.Popen(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-threads", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}",
            "-r", str(FPS), "-i", "-", "-i", str(voice), "-t", f"{total:.3f}", "-shortest",
            "-c:v", "libx264", "-preset", "faster", "-threads", "1", "-crf", "21",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output),
        ],
        stdin=subprocess.PIPE,
        **hidden_process_options(),
    )
    assert ffmpeg.stdin is not None
    previous_frame = None
    current_scene = -1
    try:
        for frame_number in range(math.ceil(total * FPS)):
            t = frame_number / FPS
            scene_index = max(i for i, start in enumerate(starts) if start <= t)
            if scene_index != current_scene:
                current_scene = scene_index
                outgoing = previous_frame
            local = t - starts[scene_index]
            canvas, photo, offset = layers[scene_index]
            zoom = 1 + (ZOOM_END - 1) * min(1.0, local / max(lengths[scene_index], 0.001))
            frame = place_photo(canvas, photo, offset, zoom)
            page_index = max(i for i, page in enumerate(pages[scene_index]) if page["start"] <= local + 1e-6) \
                if pages[scene_index] else None
            if page_index is not None:
                frame.paste(strips[scene_index][page_index], (0, SUBTITLE_TOP))
            if scene_index > 0 and outgoing is not None and local < CROSSFADE_SECONDS:
                frame = crossfade(outgoing, frame, max(0.0, min(1.0, local / CROSSFADE_SECONDS)))
            ImageDraw.Draw(frame).rectangle((44, 1237, 44 + round(632 * t / total), 1241), fill="#b9cdb0")
            ffmpeg.stdin.write(frame.tobytes())
            previous_frame = frame
    finally:
        ffmpeg.stdin.close()
    if ffmpeg.wait() != 0:
        raise RuntimeError("FFmpeg could not encode today's video")

    actual_width, actual_height = dimensions(output)
    actual_duration = media_duration(output)
    if (actual_width != WIDTH or actual_height != HEIGHT
            or not MIN_DURATION_SECONDS <= actual_duration <= MAX_DURATION_SECONDS
            or not has_audio(output)):
        raise RuntimeError("render validation failed: incorrect dimensions/duration or missing audio")
    # Probe results alone cannot detect damaged frames later in a completed file.
    run(["ffmpeg", "-hide_banner", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"])
    title = content["title"].strip()
    if "#Shorts" not in title:
        title += " #Shorts"
    description = content.get("description", "오늘 바로 써볼 수 있는 생활꿀팁을 전해드립니다.").strip()
    grid = content.get("storyboard_grid") or demo_storyboard_grid(scene_count)
    metadata = {
        "date": content["date"], "slot": content.get("slot", "am"),
        "release_key": release_key(content["date"], content.get("slot", "am")),
        "topic": content["topic"], "title": title,
        "season": content.get("season"), "topic_strategy": content.get("topic_strategy"),
        "fallback_reason": content.get("fallback_reason"),
        "description": description, "duration_seconds": round(actual_duration, 2),
        "width": actual_width, "height": actual_height, "voice": VOICE,
        "voice_rate": content.get("voice_rate", "+8%"),
        "narration_seconds": [round(value, 2) for value in lengths], "sources": content["sources"],
        "render_style": "photoreal_demo_v2",
        "storyboard_sheets": ([f"storyboard-{n}.png" for n in range(1, grid["sheets"] + 1)]
                              if "sheets" in grid else ["storyboard.png"]),
        "subtitle_timing": ["edge_word_boundary" if words_path(path).is_file() else "proportional"
                            for path in voice_paths],
        "full_decode_verified": True,
        "screen_text": {"hook": content["hook"],
                        "headings": [display_heading(content["hook"], scene.get("heading"), i) for i, scene in enumerate(scenes)],
                        "subtitles": [[page["text"] for page in scene_pages] for scene_pages in pages],
                        "captions": [scene["caption"] for scene in scenes], "ai_label": "AI 재현"},
    }
    (day_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metadata, ensure_ascii=True, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="Asia/Seoul date in YYYY-MM-DD; defaults to today")
    parser.add_argument("--slot", choices=("am", "pm", "manual"), default="am")
    parser.add_argument("--day-dir", type=Path, help="project work directory for a manually selected plan")
    parser.add_argument("--voice-cache", type=Path, help="reuse the exact narration measured during editorial review")
    args = parser.parse_args()
    today = date.fromisoformat(args.date) if args.date else datetime.now(ZoneInfo("Asia/Seoul")).date()
    day_dir = args.day_dir.resolve() if args.day_dir else WORK / release_key(today, args.slot)
    if (ROOT / "work").resolve() not in day_dir.resolve().parents:
        raise ValueError("render output must remain inside this project's work folder")
    if args.voice_cache and (ROOT / "work").resolve() not in args.voice_cache.resolve().parents:
        raise ValueError("reviewed narration cache must remain inside this project's work folder")
    content = load_content(day_dir / "content.json", today)
    if content.get("slot", "am") != args.slot:
        raise ValueError("content slot does not match the requested release")
    validate_layout(content)
    voice_paths = cached_voice_paths(content, args.voice_cache) if args.voice_cache else None
    if voice_paths is None:
        if args.voice_cache:
            raise ValueError("reviewed narration cache is missing or differs from content; remeasure before rendering")
        voice_paths = [day_dir / f"voice_{index + 1}.mp3" for index in range(len(content["scenes"]))]
        asyncio.run(synthesize_segments(content["scenes"], voice_paths, rate=content.get("voice_rate", "+8%")))
    render_video(day_dir, content, voice_paths, day_dir / f"life-tip-{today.isoformat()}.mp4")


if __name__ == "__main__":
    main()
