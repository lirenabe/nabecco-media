#!/usr/bin/env python3
"""Shared helpers for nabecco anime news videos (TTS, script, stills, captions)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import xml.sax.saxutils
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parents[1]
DATA = REPO / "data" / "video"
ENV_PATH = REPO / ".env"
TTS_READINGS_PATH = REPO / "dict" / "tts-akita-municipalities.yml"

def _require_bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"{name} not found in PATH (brew install ffmpeg)")
    return path


FFMPEG = _require_bin("ffmpeg")
FFPROBE = _require_bin("ffprobe")

VOICE_NAME = "ja-JP-Neural2-B"
VOICE_LANG = "ja-JP"
# Confirmed pairing: Neural2-B (female) + Neural2-D (male).
VOICE_FEMALE = "ja-JP-Neural2-B"
VOICE_MALE = "ja-JP-Neural2-D"
FPS = 25
GAP_SEC = 0.85  # pause between sections
INNER_GAP_SEC = 0.45  # pause between inner topics in weekly roundups
INNER_SPLIT_HEADINGS = {"今週の秋田", "イベント情報"}
# On-screen headings and the first spoken line of each fixed section.
# require_weekly_script rejects renames before TTS. Pickup bodies stay free.
WEEKLY_SECTION_LEADS = {
    "オープニング": "なべっこニュースです。",
    "ヘッドライン": "まず、きょうのヘッドラインを3つお伝えします。",
    "今週の秋田": "続いて、今週の秋田です。",
    "イベント情報": "イベント情報です。",
    "エンディング": "以上、なべっこニュースでした。",
}
WEEKLY_PICKUP_ORDINALS = ("ひとつめ。", "ふたつめ。", "みっつめ。")

# Japanese-capable fonts (first existing wins). Override with NABECCO_VIDEO_FONT.
_FONT_CANDIDATES = (
    # macOS
    "/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    # Linux (Noto / IPAex — package names vary by distro)
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    # Windows
    "C:/Windows/Fonts/msgothic.ttc",
    "C:/Windows/Fonts/meiryo.ttc",
    "C:/Windows/Fonts/YuGothM.ttc",
)


def _env_value(key: str) -> str | None:
    if not ENV_PATH.is_file():
        return None
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == key:
            val = v.strip().strip('"').strip("'")
            return val or None
    return None


def resolve_font() -> str:
    override = _env_value("NABECCO_VIDEO_FONT")
    if override:
        p = Path(override)
        if not p.is_file():
            raise SystemExit(f"NABECCO_VIDEO_FONT not found: {override}")
        return str(p)
    for cand in _FONT_CANDIDATES:
        if Path(cand).is_file():
            return cand
    raise SystemExit(
        "No Japanese font found. Install a CJK font or set NABECCO_VIDEO_FONT "
        "in .env to a .ttf/.ttc/.otf path."
    )


FONT = resolve_font()


@dataclass
class Section:
    heading: str
    body: str

    @property
    def speak_text(self) -> str:
        return self.body.strip()


def load_api_key() -> str:
    for line in ENV_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == "GOOGLE_TTS_API_KEY":
            key = v.strip().strip('"').strip("'")
            if not key:
                raise SystemExit("GOOGLE_TTS_API_KEY is empty in .env")
            return key
    raise SystemExit("GOOGLE_TTS_API_KEY not found in .env")


def parse_script(path: Path) -> list[Section]:
    raw = path.read_text(encoding="utf-8").strip()
    chunks = re.split(r"\n---\n", raw)
    sections: list[Section] = []
    for chunk in chunks:
        lines = [ln.rstrip() for ln in chunk.strip().splitlines()]
        if not lines:
            continue
        heading = "なべっこニュース"
        body_lines = lines
        if lines[0].startswith("# "):
            heading = lines[0][2:].strip()
            body_lines = lines[1:]
        body = "\n".join(body_lines).strip()
        if body:
            sections.append(Section(heading=heading, body=body))
    if not sections:
        raise SystemExit(f"no sections in {path}")
    return sections


def require_weekly_script(sections: list[Section]) -> None:
    """Stop before TTS when a weekly script renames a fixed heading or its lead line.

    Voice alternation and the events still are keyed on these exact strings.
    """
    headings = [section.heading for section in sections]
    problems: list[str] = []
    if len(headings) < 6:
        problems.append(
            "need オープニング, ヘッドライン, ヘッドライン1–3, 今週の秋田, "
            f"イベント情報, エンディング (got {len(headings)} sections)"
        )
    else:
        picks = headings[2:-3]
        if headings[0] != "オープニング":
            problems.append(f"first heading must be オープニング (got {headings[0]})")
        if headings[1] != "ヘッドライン":
            problems.append(f"second heading must be ヘッドライン (got {headings[1]})")
        if not 1 <= len(picks) <= 3:
            problems.append(
                "need 1 to 3 pickup headings named ヘッドライン1, ヘッドライン2, ヘッドライン3 "
                f"(got {picks})"
            )
        else:
            for index, heading in enumerate(picks, start=1):
                prefix = f"ヘッドライン{index}"
                if heading != prefix and not heading.startswith(prefix + " "):
                    problems.append(
                        f"pickup {index} heading must be {prefix} or {prefix} plus a topic "
                        f"(got {heading})"
                    )
        if headings[-3] != "今週の秋田":
            problems.append(f"heading before イベント情報 must be 今週の秋田 (got {headings[-3]})")
        if headings[-2] != "イベント情報":
            problems.append(f"events heading must be イベント情報 (got {headings[-2]})")
        if headings[-1] != "エンディング":
            problems.append(f"last heading must be エンディング (got {headings[-1]})")

    by_heading = {section.heading: section for section in sections}
    for heading, lead in WEEKLY_SECTION_LEADS.items():
        section = by_heading.get(heading)
        if section is None:
            continue
        got = next((line.strip() for line in section.body.splitlines() if line.strip()), "")
        if got != lead:
            problems.append(f"{heading} must start with 「{lead}」 (got 「{got}」)")

    for index, ordinal in enumerate(WEEKLY_PICKUP_ORDINALS, start=1):
        prefix = f"ヘッドライン{index}"
        section = next(
            (
                item
                for item in sections
                if item.heading == prefix or item.heading.startswith(prefix + " ")
            ),
            None,
        )
        if section is None:
            continue
        got = next((line.strip() for line in section.body.splitlines() if line.strip()), "")
        if not got.startswith(ordinal):
            problems.append(f"{section.heading} must start with 「{ordinal}」 (got 「{got}」)")

    if problems:
        raise SystemExit(
            "weekly script headings and lead lines are fixed; "
            "rename stops voice changes and the events still.\n" + "\n".join(problems)
        )


def narration_review_path(script_path: Path) -> Path:
    return script_path.with_suffix(".narration-review.json")


def script_sha256(script_path: Path) -> str:
    return hashlib.sha256(script_path.read_bytes()).hexdigest()


def require_narration_review(script_path: Path) -> None:
    """Stop before TTS until a spoken-Japanese review matches this script file."""
    stamp_path = narration_review_path(script_path)
    if not stamp_path.is_file():
        raise SystemExit(
            f"narration review missing: {stamp_path.name}. "
            "Review the script as spoken Japanese before npm run video."
        )
    try:
        stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"narration review is not valid JSON: {stamp_path}") from exc
    digest = script_sha256(script_path)
    if stamp.get("status") != "pass" or stamp.get("scriptSha256") != digest:
        raise SystemExit(
            "narration review does not match the current script. "
            "Review it again before npm run video."
        )


def load_tts_readings(path: Path = TTS_READINGS_PATH) -> dict[str, str]:
    """Load surface→yomi map from dict/tts-akita-municipalities.yml (minimal YAML)."""
    if not path.is_file():
        return {}
    readings: dict[str, str] = {}
    in_readings = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.rstrip() == "readings:":
            in_readings = True
            continue
        if not in_readings:
            continue
        if line[0] not in " \t":
            break
        raw = line.strip()
        if ":" not in raw:
            continue
        surface, yomi = raw.split(":", 1)
        surface = surface.strip().strip("\"'")
        yomi = yomi.strip().strip("\"'")
        if surface and yomi:
            readings[surface] = yomi
    return readings


def ssml_escape_with_readings(text: str, readings: dict[str, str]) -> str:
    """Escape text for SSML; wrap known municipality names in <sub alias=\"yomi\">."""
    if not readings:
        return xml.sax.saxutils.escape(text)
    surfaces = sorted(readings.keys(), key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(s) for s in surfaces))
    parts: list[str] = []
    last = 0
    for m in pattern.finditer(text):
        if m.start() > last:
            parts.append(xml.sax.saxutils.escape(text[last : m.start()]))
        surface = m.group(0)
        yomi = readings[surface]
        parts.append(
            f'<sub alias="{xml.sax.saxutils.escape(yomi)}">'
            f"{xml.sax.saxutils.escape(surface)}</sub>"
        )
        last = m.end()
    if last < len(text):
        parts.append(xml.sax.saxutils.escape(text[last:]))
    return "".join(parts)


LEAD_IN_HEADINGS = {"オープニング", "ヘッドライン"}


def first_topic_index(sections: list[Section]) -> int:
    for i, sec in enumerate(sections):
        if sec.heading not in LEAD_IN_HEADINGS:
            return i
    return 0


def voice_for_section(
    index: int,
    alternate_voices: bool,
    first_topic_idx: int = 0,
    female_voice: str = VOICE_FEMALE,
) -> str:
    if not alternate_voices:
        return VOICE_NAME
    if index <= first_topic_idx:
        return female_voice
    offset = index - first_topic_idx - 1
    return VOICE_MALE if offset % 2 == 0 else female_voice


def other_voice(voice_name: str, female_voice: str = VOICE_FEMALE) -> str:
    return VOICE_MALE if voice_name == female_voice else female_voice


def split_roundup_chunks(body: str) -> list[str]:
    """Split a weekly roundup into intro+first topic, then later paragraphs."""
    paras = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if len(paras) <= 1:
        return paras or [body.strip()]
    return [paras[0] + paras[1], *paras[2:]]


def synthesize(
    text: str,
    api_key: str,
    out_mp3: Path,
    readings: dict[str, str] | None = None,
    voice_name: str | None = None,
) -> None:
    if readings is None:
        readings = load_tts_readings()
    # Slight pause after sentences via SSML breaks on blank-ish boundaries
    sentences = [s.strip() for s in re.split(r"(?<=[。！？])", text) if s.strip()]
    parts: list[str] = []
    for i, s in enumerate(sentences):
        parts.append(ssml_escape_with_readings(s, readings))
        if i < len(sentences) - 1:
            parts.append('<break time="650ms"/>')
    ssml = "<speak>" + "".join(parts) + "</speak>"
    chosen = voice_name or VOICE_NAME
    audio_config = {
        "audioEncoding": "MP3",
        "speakingRate": 0.96,
    }
    # Chirp 3 HD rejects pitch; Neural2 / WaveNet keep the current slight drop.
    if "Chirp3-HD" not in chosen:
        audio_config["pitch"] = -1.0
    body = {
        "input": {"ssml": ssml},
        "voice": {"languageCode": VOICE_LANG, "name": chosen},
        "audioConfig": audio_config,
    }
    url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:800]
        raise SystemExit(f"TTS HTTP {e.code}: {detail}") from e
    audio_b64 = payload.get("audioContent")
    if not audio_b64:
        raise SystemExit("TTS response missing audioContent")
    out_mp3.write_bytes(base64.b64decode(audio_b64))


def make_silence(path: Path, seconds: float) -> None:
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=24000:cl=mono",
            "-t",
            f"{seconds:.3f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "64k",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def audio_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            FFPROBE,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def cover_fit(src: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """Center-crop to fill box (cover)."""
    sw, sh = src.size
    scale = max(box_w / sw, box_h / sh)
    nw, nh = int(sw * scale), int(sh * scale)
    resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - box_w) // 2
    top = (nh - box_h) // 2
    return resized.crop((left, top, left + box_w, top + box_h))


def pick_photo(stem: str, heading: str, index: int) -> Path:
    stills = DATA / "stills"
    weekly = {
        0: "akita-winter-street.jpg",
        1: "akita-winter-street.jpg",
        2: "yuzawa-yuinas-open.jpg",
        3: "katagami-yosakoi.jpg",
        4: "kitaakita-demand-taxi.jpg",
        5: "akita-autumn-berries.jpg",
        6: "community-library.jpg",
        7: "akita-winter-street.jpg",
    }
    kouhou = {
        0: "akita-winter-street.jpg",
        1: "fire-command-center.jpg",
        2: "fire-command-center.jpg",
        3: "yokote-blue-night.jpg",
        4: "katagami-yosakoi.jpg",  # stand-in for sports energy
        5: "akita-winter-street.jpg",
    }
    table = weekly if stem.startswith("weekly") else kouhou
    name = table.get(index, "akita-winter-street.jpg")
    if stem.startswith("kouhou-"):
        rest = stem[len("kouhou-") :]
        muni = rest.rsplit("-", 2)[0]
        muni_default = {
            "city-akita": "akita-winter-street.jpg",
            "city-katagami": "community-library.jpg",
            "city-kazuno": "kazuno-kitaka-travelers.jpg",
            "city-kitaakita": "kitaakita-kirakira-lights.jpg",
            "city-nikaho": "akita-winter-street.jpg",
            "city-odate": "akita-winter-street.jpg",
            "city-oga": "akita-winter-street.jpg",
            "city-semboku": "akita-winter-street.jpg",
            "city-yokote": "yokote-blue-night.jpg",
            "city-yurihonjo": "akita-winter-street.jpg",
            "city-yuzawa": "yuzawa-yuinas-open.jpg",
            "town-gojome": "akita-winter-street.jpg",
            "town-hachirogata": "akita-winter-street.jpg",
            "town-happou": "akita-winter-street.jpg",
            "town-ikawa": "akita-winter-street.jpg",
            "town-misato": "akita-winter-street.jpg",
            "town-mitane": "akita-winter-street.jpg",
            "town-ugo": "akita-winter-street.jpg",
            "village-ogata": "community-library.jpg",
        }.get(muni)
        if muni_default:
            name = muni_default
    # heading-based overrides
    if "グスタフスベリ" in heading or "千秋美術館" in heading:
        name = "akita-senshu-gustavsberg.jpg"
    elif "スノーシュー" in heading or "後生掛" in heading:
        name = "kazuno-gosyogake-snowshoe.jpg"
    elif "花村" in heading:
        name = "yokote-hanamura-manga.jpg"
    elif "クリスマス動物園" in heading or "大森山" in heading:
        name = "akita-omoriyama-christmas-zoo.jpg"
    elif "きらきら" in heading or "コムコム" in heading:
        name = "kitaakita-kirakira-lights.jpg"
    elif "スカイロケッツ" in heading or "Vリーグ" in heading:
        name = "yokote-skyrockets-vleague.jpg"
    elif heading == "今週の秋田":
        name = "akita-winter-street.jpg"
    elif heading == "イベント情報":
        name = "kitaakita-kirakira-lights.jpg"
    elif "ふわふわ" in heading or "ドーム" in heading:
        name = "katagami-fuwafuwa-dome.jpg"
    elif "しげの" in heading or "原画" in heading or "増田" in heading:
        name = "yokote-shigeno-manga.jpg"
    elif "北鹿" in heading or "鹿角" in heading or "資料館" in heading:
        name = "kazuno-kitaka-travelers.jpg"
    elif "ゆいなす" in heading or "Yuinas" in heading or "湯沢" in heading:
        name = "yuzawa-yuinas-open.jpg"
    elif "よさこい" in heading:
        name = "katagami-yosakoi.jpg"
    elif "デマンド" in heading or "阿仁" in heading:
        name = "kitaakita-demand-taxi.jpg"
    elif "消防" in heading or "119" in heading:
        name = "fire-command-center.jpg"
    elif "ブルー" in heading or (stem.startswith("weekly") and "暮らし" in heading):
        name = "yokote-blue-night.jpg"
    elif "除雪" in heading or "踏切" in heading or "冬の道" in heading:
        name = "akita-winter-street.jpg"
    elif "バス" in heading or "支え合い" in heading:
        name = "community-library.jpg"
    elif "日本語" in heading or "ひろば" in heading or "講座" in heading:
        name = "community-library.jpg"
    elif "水道" in heading or "年末" in heading or "納期" in heading:
        name = "akita-winter-street.jpg"
    return stills / name

def split_cues(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？\n])", text)
    return [p.strip() for p in parts if p.strip()] or [text.strip()]


def cues_for_section(text: str, start: float, duration: float) -> list[tuple[float, float, str]]:
    bits = split_cues(text)
    weights = [max(len(b), 1) for b in bits]
    total = sum(weights)
    out: list[tuple[float, float, str]] = []
    t = start
    for i, (bit, w) in enumerate(zip(bits, weights)):
        span = duration * (w / total)
        end = start + duration if i == len(bits) - 1 else min(start + duration, t + span)
        if end <= t:
            end = min(start + duration, t + 0.35)
        out.append((t, end, bit))
        t = end
    return out


def make_caption_png(text: str, path: Path) -> None:
    # Full-frame transparent PNG; caption box near the bottom of the frame
    w, h = 1920, 1080
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 40)
    max_chars = 28
    lines: list[str] = []
    rest = text
    while rest:
        if len(rest) <= max_chars:
            lines.append(rest)
            break
        cut = rest.rfind("、", 0, max_chars + 1)
        if cut < max_chars // 2:
            cut = max_chars
        # Keep a trailing 「。」 on this line. A one-character caption is not a reason to rewrite the narration.
        if len(rest) - cut <= 2:
            lines.append(rest)
            break
        lines.append(rest[:cut].rstrip("、"))
        rest = rest[cut:].lstrip("、")
    lines = lines[:3]
    box_h = 36 + 52 * len(lines)
    # Bottom margin keeps captions clear of the frame edge
    bottom_margin = 100
    top = h - bottom_margin - box_h
    draw.rounded_rectangle((60, top, w - 60, top + box_h), radius=12, fill=(0, 0, 0, 170))
    y = top + 18
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((w - tw) / 2, y), line, fill=(255, 255, 255, 255), font=font)
        y += 52
    img.save(path, "PNG")
