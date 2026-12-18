#!/usr/bin/env python3
"""Shared helpers for nabecco anime news videos (TTS, script, stills, captions)."""

from __future__ import annotations

import base64
import json
import os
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


# Kouhou issue stills. New videos use at most 4 stills, switch at most 4 times,
# and never leave the monitor empty. A still may stay across consecutive headings,
# and must not return after the video has switched away.
# A local map at data/video/stills/<stem>.json overrides or adds a video.
# New maps reuse an existing still only when its catalog metadata matches the topic.
# Legacy kamikoani / kosaka keep one still per heading.
KOUHOU_ISSUE_STILLS = {
    "kouhou-village-kamikoani-2026-12": {
        "オープニング": "kamikoani-2026-12-opening.jpg",
        "投票所の集約": "kamikoani-2026-12-voting.jpg",
        "コアニティーの体験宿泊": "kamikoani-2026-12-coreanity.jpg",
        "保育園の入園募集": "kamikoani-2026-12-nursery.jpg",
        "指定ごみ袋の特例": "kamikoani-2026-12-garbage.jpg",
        "12月25日の納期限": "kamikoani-2026-12-tax.jpg",
        "年末年始の休業": "kamikoani-2026-12-yearend.jpg",
        "スクール線の運休": "kamikoani-2026-12-schoolbus.jpg",
        "冬の通行止め": "kamikoani-2026-12-roadclose.jpg",
        "除雪と雪捨て場": "kamikoani-2026-12-snowdump.jpg",
        "上ノ岱スキー場": "kamikoani-2026-12-ski.jpg",
        "飾り巻き寿司講座": "kamikoani-2026-12-sushi.jpg",
        "新年書き初め": "kamikoani-2026-12-calligraphy.jpg",
        "図書館の冬休み貸出": "kamikoani-2026-12-library.jpg",
        "スマホ相談会": "kamikoani-2026-12-smartphone.jpg",
        "脳いきいき講座": "kamikoani-2026-12-brain.jpg",
        "こあにカフェ": "kamikoani-2026-12-cafe.jpg",
        "内陸線のスマイルパス": "kamikoani-2026-12-railway.jpg",
        "あきた就職フェア": "kamikoani-2026-12-jobfair.jpg",
        "農業研修の募集": "kamikoani-2026-12-agri.jpg",
        "少年野球の全国大会": "kamikoani-2026-12-youth-baseball.jpg",
        "中学生野球の東北大会": "kamikoani-2026-12-jr-baseball.jpg",
        "エンディング": "kamikoani-2026-12-ending.jpg",
    },
    "kouhou-town-kosaka-2026-12": {
        "オープニング": "kosaka-2026-12-opening.jpg",
        "郷土館の大島高任展": "kosaka-2026-12-museum.jpg",
        "会計年度任用職員の募集": "kosaka-2026-12-hiring.jpg",
        "町営住宅の募集": "kosaka-2026-12-housing.jpg",
        "部活動指導員の募集": "kosaka-2026-12-club.jpg",
        "大太鼓の所在情報": "kosaka-2026-12-drum.jpg",
        "町営バスの年末年始": "kosaka-2026-12-bus.jpg",
        "おかえりおおだてこさか": "kosaka-2026-12-uturn.jpg",
        "不燃物処分場の冬季閉鎖": "kosaka-2026-12-landfill.jpg",
        "東京の写真展": "kosaka-2026-12-photo.jpg",
        "京橋マルシェ": "kosaka-2026-12-marche.jpg",
        "消防出初式": "kosaka-2026-12-fire.jpg",
        "町道の除排雪": "kosaka-2026-12-snow.jpg",
        "水道管の凍結防止": "kosaka-2026-12-pipes.jpg",
        "図書館のおはなしと工作": "kosaka-2026-12-story.jpg",
        "冬休み子ども映画会": "kosaka-2026-12-kidsmovie.jpg",
        "冬の映画会": "kosaka-2026-12-wintermovie.jpg",
        "女性教室": "kosaka-2026-12-ribbon.jpg",
        "ユニカール大会": "kosaka-2026-12-unicurl.jpg",
        "乳幼児の音楽の集い": "kosaka-2026-12-music.jpg",
        "家屋を壊したときの届出": "kosaka-2026-12-house.jpg",
        "エンディング": "kosaka-2026-12-ending.jpg",
    },
    "kouhou-city-kazuno-2026-12": {
        "オープニング": "kazuno-2026-12-opening.jpg",
        "市道の除排雪": "kazuno-2026-12-snow.jpg",
        "各地区の雪捨て場": "kazuno-2026-12-snow.jpg",
        "高齢者世帯の間口除雪": "kazuno-2026-12-snow.jpg",
        "雪下ろし費用の助成": "kazuno-2026-12-snow.jpg",
        "記念展": "kazuno-2026-12-snow.jpg",
        "図書館の歳末大貸し出し": "kazuno-2026-12-snow.jpg",
        "はなわんこのクリスマス会": "kazuno-2026-12-snow.jpg",
        "ドローン写真展": "kazuno-2026-12-snow.jpg",
        "アンサンブルコンサート": "kazuno-2026-12-concert.jpg",
        "後生掛のスノーシュー": "kazuno-2026-12-concert.jpg",
        "路線バスの学割": "kazuno-2026-12-concert.jpg",
        "かづの未来塾": "kazuno-2026-12-concert.jpg",
        "年末年始の窓口": "kazuno-2026-12-concert.jpg",
        "ごみ収集の休業": "kazuno-2026-12-concert.jpg",
        "二十歳のつどい": "kazuno-2026-12-concert.jpg",
        "よしもとお笑いライブ": "kazuno-2026-12-concert.jpg",
        "消防出初め式": "kazuno-2026-12-concert.jpg",
        "奨学生の募集": "kazuno-2026-12-concert.jpg",
        "納期限": "kazuno-2026-12-concert.jpg",
        "エンディング": "kazuno-2026-12-ending.jpg",
    },
    "kouhou-city-oga-2026-12": {
        "オープニング": "oga-2026-12-opening.jpg",
        "高校の統合": "oga-2026-12-opening.jpg",
        "風と海の学校あきた": "oga-2026-12-opening.jpg",
        "美里小学校の閉校式": "oga-2026-12-schoolclose.jpg",
        "くらしの便利帳": "oga-2026-12-schoolclose.jpg",
        "市営住宅の募集": "oga-2026-12-schoolclose.jpg",
        "大みそかのナマハゲ": "oga-2026-12-namahage.jpg",
        "除雪しない区間": "oga-2026-12-namahage.jpg",
        "雪下ろしの注意": "oga-2026-12-namahage.jpg",
        "水道の凍結予防": "oga-2026-12-namahage.jpg",
        "ガス機器の点検": "oga-2026-12-namahage.jpg",
        "洋上風力の縦覧": "oga-2026-12-namahage.jpg",
        "図書館のクリスマスおはなし会": "oga-2026-12-namahage.jpg",
        "図書館の年末貸出": "oga-2026-12-namahage.jpg",
        "寒風山のソリ滑り": "oga-2026-12-namahage.jpg",
        "奨学生の募集": "oga-2026-12-namahage.jpg",
        "入学準備助成金": "oga-2026-12-namahage.jpg",
        "年末年始の業務": "oga-2026-12-namahage.jpg",
        "広報1月号の表紙": "oga-2026-12-namahage.jpg",
        "エンディング": "oga-2026-12-ending.jpg",
    },
    "kouhou-city-yokote-2026-12": {
        "オープニング": "yokote-2026-12-opening.jpg",
        "Y8サミット": "yokote-2026-12-summit.jpg",
        "公共施設予約システム": "yokote-2026-12-summit.jpg",
        "おくやみサポート": "yokote-2026-12-summit.jpg",
        "高齢者応援商品券": "yokote-2026-12-summit.jpg",
        "保育所の現況届": "yokote-2026-12-summit.jpg",
        "学童保育の申込": "yokote-2026-12-summit.jpg",
        "スカイロケッツ秋田": "yokote-2026-12-summit.jpg",
        "しげの秀一原画展": "yokote-2026-12-summit.jpg",
        "花村えい子展": "yokote-2026-12-summit.jpg",
        "まんが美術館のお正月": "yokote-2026-12-summit.jpg",
        "槻の木のイルミネーション": "yokote-2026-12-lights.jpg",
        "山形交響楽団": "yokote-2026-12-lights.jpg",
        "Wリーグ横手大会": "yokote-2026-12-lights.jpg",
        "天下森スキー場": "yokote-2026-12-lights.jpg",
        "年末年始のごみ収集": "yokote-2026-12-lights.jpg",
        "納期限": "yokote-2026-12-lights.jpg",
        "エンディング": "yokote-2026-12-ending.jpg",
    },
    "kouhou-town-ikawa-2026-12": {
        "オープニング": "ikawa-2026-12-opening.jpg",
        "町長選挙": "ikawa-2026-12-opening.jpg",
        "さくら駅のイルミネーション": "ikawa-2026-12-lights.jpg",
        "町道の除雪": "ikawa-2026-12-snow.jpg",
        "雪捨て場": "ikawa-2026-12-snow.jpg",
        "小型除雪機の貸出": "ikawa-2026-12-snow.jpg",
        "空き家の冬じまい": "ikawa-2026-12-snow.jpg",
        "年末年始の役場": "ikawa-2026-12-snow.jpg",
        "ごみ収集の日程": "ikawa-2026-12-snow.jpg",
        "巡回バス": "ikawa-2026-12-snow.jpg",
        "信号機の撤去": "ikawa-2026-12-snow.jpg",
        "個別健診": "ikawa-2026-12-snow.jpg",
        "障害者控除の認定証": "ikawa-2026-12-snow.jpg",
        "救命講習": "ikawa-2026-12-snow.jpg",
        "心はればれ研修会": "ikawa-2026-12-snow.jpg",
        "ニュースポーツ体験会": "ikawa-2026-12-snow.jpg",
        "町民ぶらり旅": "ikawa-2026-12-snow.jpg",
        "エンディング": "ikawa-2026-12-ending.jpg",
    },
    "kouhou-city-akita-2026-12": {
        "オープニング": "akita-2026-12-opening.jpg",
        "今冬の除排雪": "akita-2026-12-snow.jpg",
        "除雪ボランティア": "akita-2026-12-snow.jpg",
        "町内会への除雪支援": "akita-2026-12-snow.jpg",
        "上下水道料金の改定": "akita-2026-12-snow.jpg",
        "水道管の凍結防止": "akita-2026-12-snow.jpg",
        "福祉灯油の助成": "akita-2026-12-snow.jpg",
        "結婚新生活の支援": "akita-2026-12-snow.jpg",
        "計画への意見募集": "akita-2026-12-snow.jpg",
        "年末年始の窓口": "akita-2026-12-snow.jpg",
        "ごみ収集の休止": "akita-2026-12-snow.jpg",
        "年末年始の医療": "akita-2026-12-snow.jpg",
        "クリスマス動物園": "akita-2026-12-zoo.jpg",
        "千秋美術館のうつわ展": "akita-2026-12-zoo.jpg",
        "千秋美術館の次の展覧会": "akita-2026-12-zoo.jpg",
        "太平山スキー場": "akita-2026-12-zoo.jpg",
        "二十歳のつどい": "akita-2026-12-zoo.jpg",
        "除夜の鐘": "akita-2026-12-zoo.jpg",
        "あきた就職フェア": "akita-2026-12-zoo.jpg",
        "下新城小の閉校記念式典": "akita-2026-12-zoo.jpg",
        "エンディング": "akita-2026-12-ending.jpg",
    },
}


KOUHOU_STILLS_LEGACY_ONE_PER_HEADING = {
    "kouhou-village-kamikoani-2026-12",
    "kouhou-town-kosaka-2026-12",
}


def load_still_map(stem: str) -> dict[str, str] | None:
    """Local still map wins. Built-in kouhou maps remain for already produced issues."""
    local = DATA / "stills" / f"{stem}.json"
    if local.is_file():
        raw = json.loads(local.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not raw:
            raise SystemExit(f"still map must be a non-empty object: {local}")
        mapping: dict[str, str] = {}
        for key, value in raw.items():
            if not isinstance(key, str) or not isinstance(value, str) or not value:
                raise SystemExit(f"still map entries must be heading → filename: {local}")
            mapping[key] = value
        return mapping
    return KOUHOU_ISSUE_STILLS.get(stem)


def still_filename_ok(name: str) -> bool:
    return Path(name).name == name and name.endswith(".jpg")


def mapped_still_name(mapping: dict[str, str], heading: str) -> str | None:
    if heading in mapping:
        return mapping[heading]
    for key, name in mapping.items():
        if heading.startswith(key + " "):
            return name
    return None


def require_still_files(stem: str, headings: list[str], mapping: dict[str, str]) -> list[str]:
    stills = DATA / "stills"
    names: list[str] = []
    for heading in headings:
        name = mapped_still_name(mapping, heading)
        if not name:
            raise SystemExit(f"{stem}: heading {heading!r} has no still")
        if not still_filename_ok(name):
            raise SystemExit(f"{stem}: still name must be a jpg filename: {name}")
        path = stills / name
        if not path.is_file():
            raise SystemExit(f"still missing: {path}")
        names.append(name)
    return names


def require_kouhou_still_run(stem: str, headings: list[str]) -> None:
    """Kouhou videos need a still map. New videos: <=4 stills, <=4 switches, no empty, no return."""
    mapping = load_still_map(stem)
    if mapping is None:
        raise SystemExit(
            f"no still map for {stem}; add data/video/stills/{stem}.json "
            "or a built-in map. Older Cursor inset stills are not used"
        )
    names = require_still_files(stem, headings, mapping)
    if stem in KOUHOU_STILLS_LEGACY_ONE_PER_HEADING:
        return
    prev = None
    seen: set[str] = set()
    switches = 0
    for name in names:
        if prev is None:
            seen.add(name)
        elif name != prev:
            switches += 1
            if name in seen:
                raise SystemExit(f"{stem}: still {name} returns after the video switched away")
            seen.add(name)
        prev = name
    if len(seen) > 4:
        raise SystemExit(f"{stem}: at most 4 stills, got {len(seen)}")
    if switches > 4:
        raise SystemExit(f"{stem}: at most 4 still switches, got {switches}")


def require_weekly_still_run(stem: str, headings: list[str]) -> None:
    mapping = load_still_map(stem)
    if mapping is None:
        raise SystemExit(
            f"no still map for {stem}; add data/video/stills/{stem}.json. "
            "Older Cursor inset stills are not used"
        )
    names = require_still_files(stem, headings, mapping)
    prev = None
    seen: set[str] = set()
    switches = 0
    for name in names:
        if prev is None:
            seen.add(name)
        elif name != prev:
            switches += 1
            if name in seen:
                raise SystemExit(f"{stem}: still {name} returns after the video switched away")
            seen.add(name)
        prev = name
    if len(seen) > 4:
        raise SystemExit(f"{stem}: at most 4 stills, got {len(seen)}")
    if switches > 4:
        raise SystemExit(f"{stem}: at most 4 still switches, got {switches}")


STILL_GEN = REPO / ".agents" / "skills" / "photoreal-image" / "generate.sh"
STILL_CATALOG = DATA / "stills" / "catalog.json"
STILL_GENERATE = DATA / "stills" / "generate.json"
STILL_STRUCTURAL_HEADINGS = {
    "オープニング",
    "エンディング",
    "ヘッドライン",
    "ヘッドライン1",
    "ヘッドライン2",
    "ヘッドライン3",
    "今週の秋田",
    "イベント情報",
}
STILL_JA_STOP = {
    "広報",
    "ニュース",
    "なべっこ",
    "以上",
    "詳細",
    "公式",
    "案内",
    "今年",
    "来年",
    "今月",
    "市内",
    "町内",
    "村内",
    "令和",
    "募集",
    "申請",
    "申込",
    "申し込み",
    "受付",
    "期間",
    "対象",
    "費用",
    "利用",
    "実施",
    "開催",
    "月号",
    "要約ページ",
    "日程",
    "料金",
    "確認",
    "確定",
    "情報",
    "要約",
    "メディア",
    "自治体",
}
# Specific scene tags. Bare winter streets stay unmatched so a generic opening is not reused.
STILL_TOPIC_TAGS: dict[str, tuple[str, ...]] = {
    "snow-removal": (
        "除雪",
        "除排雪",
        "雪捨て",
        "雪下ろし",
        "雪かき",
        "snowplow",
        "snow dump",
        "shoveling",
        "snow blower",
        "snow-covered house roof",
    ),
    "frozen-pipes": ("凍結", "水道管", "frozen", "water pipe", "insulated pipes", "shutoff valve"),
    "library": ("図書館", "library", "picture books", "borrowed books"),
    "concert": ("コンサート", "演奏", "concert", "music stands", "orchestra"),
    "ski": ("スキー", "ski slope", "ski lodge"),
    "snowshoe": ("スノーシュー", "snowshoe"),
    "bus": ("バス", "community bus", "town bus", "tour bus", "school-route bus"),
    "garbage": ("ごみ", "garbage", "trash bags", "waste facility"),
    "yearend-office": ("年末年始", "closed municipal counter", "closed city-hall", "village office"),
    "tax": ("納期限", "納期", "tax notice", "municipal envelope", "calculator"),
    "housing": ("住宅", "apartment", "municipal apartment"),
    "nursery": ("保育", "nursery", "daycare"),
    "school": ("学校", "小学校", "高校", "elementary", "classroom", "school building"),
    "jobfair": ("就職", "job-fair", "job fair"),
    "fire": ("消防", "出初", "fire engine", "fire-brigade", "fire brigade"),
    "election": ("選挙", "投票", "ballot"),
    "medical": ("健診", "医療", "病院", "hospital", "clinic", "blood-pressure"),
    "cpr": ("救命", "AED", "first-aid"),
    "gallery": ("美術館", "記念展", "原画展", "gallery", "museum", "ceramic", "manga"),
    "photo-exhibit": ("写真展", "photograph", "photo gallery", "aerial landscape"),
    "namahage": ("ナマハゲ", "namahage"),
    "festival": ("まつり", "festival", "lanterns"),
    "lights": ("イルミネーション", "illumination", "winter lights", "Christmas lights"),
    "zoo": ("動物園", "zoo"),
    "sports": ("野球", "バレー", "baseball", "volleyball", "unicurl", "curling", "pickleball"),
    "kerosene": ("灯油", "kerosene"),
    "vacant-house": ("空き家", "vacant wooden house", "demolished wooden house"),
    "road-close": ("通行止め", "snow-blocked", "barrier"),
    "railway": ("鉄道", "男鹿線", "内陸線", "train", "railway"),
    "calligraphy": ("書き初め", "calligraphy"),
    "cafe": ("カフェ", "cafe", "tea cups"),
    "movie": ("映画", "film screening", "blank screen"),
    "scholarship": ("奨学", "scholarship"),
    "water-bill": ("水道料金", "water meter"),
    "comment": ("意見募集", "comment box"),
    "reserve": ("予約", "calendar grid"),
    "coming-of-age": ("二十歳", "coming-of-age"),
    "bell": ("除夜", "bell tower"),
    "sled": ("ソリ", "sled"),
    "wind": ("風力", "wind"),
    "gas": ("ガス", "gas heater"),
    "voucher": ("商品券", "voucher"),
    "comedy": ("お笑い", "microphone", "theater stage"),
    "christmas": ("クリスマス", "Christmas tree"),
    "drum": ("太鼓", "festival drum"),
    "market": ("マルシェ", "market", "stalls"),
    "smartphone": ("スマホ", "smartphone"),
    "agri": ("農業", "farm", "greenhouse"),
    "afterschool": ("学童", "after-school"),
    "ceremony-hall": ("つどい", "civic hall entrance", "arena entrance"),
}


def four_hold_groups(headings: list[str]) -> list[list[str]]:
    """Split headings into at most 4 contiguous groups. Opening and ending stay separate when present."""
    if not headings:
        return []
    if len(headings) <= 4:
        return [[heading] for heading in headings]
    start = 1 if headings[0] == "オープニング" else 0
    end = len(headings) - 1 if headings[-1] == "エンディング" else len(headings)
    middle = headings[start:end]
    groups: list[list[str]] = []
    if start:
        groups.append([headings[0]])
    if middle:
        slots = 4 - len(groups) - (1 if end < len(headings) else 0)
        slots = max(slots, 1)
        size = (len(middle) + slots - 1) // slots
        for i in range(0, len(middle), size):
            groups.append(middle[i : i + size])
    if end < len(headings):
        groups.append([headings[-1]])
    if len(groups) > 4:
        # Keep the first three groups and fold the rest into the last group before ending.
        head, tail = groups[:3], groups[3:]
        merged = [item for group in tail for item in group]
        if head and head[-1] == [headings[-1]]:
            groups = head[:-1] + [merged] + head[-1:]
        else:
            groups = head + [merged]
    return groups[:4]


def load_still_generate() -> tuple[str, str]:
    """Model and style live in a gitignored local file, not in tracked code."""
    if not STILL_GENERATE.is_file():
        raise SystemExit(
            "inset still generation settings missing; cannot generate. "
            "Ask the operator before switching tools."
        )
    try:
        data = json.loads(STILL_GENERATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"inset still generation settings are not JSON: {STILL_GENERATE}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"inset still generation settings must be an object: {STILL_GENERATE}")
    model = str(data.get("model") or "").strip()
    style = str(data.get("style") or "").strip()
    if not model or not style:
        raise SystemExit(
            "inset still generation settings incomplete; cannot generate. "
            "Ask the operator before switching tools."
        )
    return model, style


def still_scene_prompt(sections: list[Section], headings: list[str]) -> str:
    _model, style = load_still_generate()
    by_heading = {section.heading: section for section in sections}
    bits: list[str] = []
    for heading in headings:
        section = by_heading.get(heading)
        excerpt = ""
        if section:
            excerpt = " ".join(section.body.split())[:120]
        bits.append(f"{heading}. {excerpt}".strip())
    scene = "News monitor still for these topics: " + " / ".join(bits)
    return f"{style}\n\nScene: {scene}\n"


def generate_anime_still(dest: Path, prompt: str, stem: str) -> None:
    key = _env_value("GEMINI_API_KEY")
    if not key:
        raise SystemExit(
            "GEMINI_API_KEY missing; cannot generate inset stills. "
            "Ask the operator before switching tools."
        )
    model, _style = load_still_generate()
    if not STILL_GEN.is_file():
        raise SystemExit(f"still generator not found: {STILL_GEN}")
    work = DATA / "work" / stem / "still-gen"
    work.mkdir(parents=True, exist_ok=True)
    prompt_path = work / f"{dest.stem}.txt"
    prompt_path.write_text(prompt, encoding="utf-8")
    env = os.environ.copy()
    env["GEMINI_API_KEY"] = key
    proc = subprocess.run(
        [
            str(STILL_GEN),
            "--prompt-file",
            str(prompt_path),
            "--slug",
            dest.stem,
            "--model",
            model,
            "--aspect",
            "16:9",
            "--out-dir",
            str(work),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        env=env,
    )
    if proc.returncode != 0:
        raise SystemExit(
            f"inset still generation failed for {dest.name} "
            f"({proc.returncode}): {proc.stderr or proc.stdout}"
        )
    matches = sorted(work.glob(f"image-{dest.stem}-*.png")) or sorted(work.glob(f"*{dest.stem}*.png"))
    if not matches:
        raise SystemExit(f"inset still generator wrote no image for {dest.name}")
    im = Image.open(matches[-1]).convert("RGB")
    im = im.resize((1280, 720), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype(resolve_font(), 22)
    text = "AI生成"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad = 6
    x, y = 1280 - tw - 16, 720 - th - 16
    draw.rectangle((x - pad, y - pad, x + tw + pad, y + th + pad), fill=(20, 20, 20))
    draw.text((x, y), text, fill=(255, 255, 255), font=font)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, quality=90)


def japanese_phrases(text: str) -> set[str]:
    found = set(re.findall(r"[一-龥ァ-ヶー]{2,}", text))
    return {
        phrase
        for phrase in found
        if phrase not in STILL_JA_STOP and phrase not in STILL_STRUCTURAL_HEADINGS
    }


def phrase_in_text(text: str, phrase: str) -> bool:
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 \-]*", phrase):
        return (
            re.search(
                r"(?<![A-Za-z0-9])" + re.escape(phrase.lower()) + r"(?![A-Za-z0-9])",
                text.lower(),
            )
            is not None
        )
    return phrase in text


def topic_tags(text: str) -> set[str]:
    tags: set[str] = set()
    for tag, phrases in STILL_TOPIC_TAGS.items():
        if any(phrase_in_text(text, phrase) for phrase in phrases):
            tags.add(tag)
    return tags


def scene_from_prompt_text(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("Scene:"):
            return line[6:].strip()
    return ""


def latest_still_scenes() -> dict[str, str]:
    scenes: dict[str, tuple[float, str]] = {}
    work = DATA / "work"
    if not work.is_dir():
        return {}
    for path in work.rglob("*.prompt.txt"):
        name = path.name
        if not (name.startswith("image-") and name.endswith(".prompt.txt")):
            continue
        core = name[len("image-") : -len(".prompt.txt")]
        parts = core.rsplit("-", 2)
        slug = core
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            slug = parts[0]
        scene = scene_from_prompt_text(path.read_text(encoding="utf-8", errors="replace"))
        prev = scenes.get(slug)
        mtime = path.stat().st_mtime
        if scene and (prev is None or mtime >= prev[0]):
            scenes[slug] = (mtime, scene)
    return {slug: scene for slug, (_mtime, scene) in scenes.items()}


def load_still_catalog() -> dict[str, dict]:
    if not STILL_CATALOG.is_file():
        return {}
    raw = json.loads(STILL_CATALOG.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"still catalog must be an object: {STILL_CATALOG}")
    catalog: dict[str, dict] = {}
    for name, meta in raw.items():
        if not isinstance(name, str) or not isinstance(meta, dict):
            raise SystemExit(f"still catalog entries must be filename → metadata: {STILL_CATALOG}")
        catalog[name] = meta
    return catalog


def save_still_catalog(catalog: dict[str, dict]) -> None:
    STILL_CATALOG.parent.mkdir(parents=True, exist_ok=True)
    STILL_CATALOG.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def still_topics_for(description: str, headings: list[str], slug: str) -> list[str]:
    tags = topic_tags(" ".join([description, slug.replace("-", " "), *headings]))
    topics = set(tags)
    topics.update(japanese_phrases(" ".join(headings)))
    return sorted(topics)


def refresh_still_catalog() -> dict[str, dict]:
    """Keep per-image metadata about what the picture shows. Do not key reuse on issue id."""
    catalog = load_still_catalog()
    scenes = latest_still_scenes()
    stills = DATA / "stills"
    changed = False
    for path in sorted(stills.glob("*.jpg")):
        name = path.name
        current = catalog.get(name) if isinstance(catalog.get(name), dict) else {}
        description = str(current.get("description") or "") or scenes.get(path.stem, "")
        topics = still_topics_for(description, [], path.stem)
        entry = {"description": description, "topics": topics}
        if catalog.get(name) != entry:
            catalog[name] = entry
            changed = True
    if changed or not STILL_CATALOG.is_file():
        save_still_catalog(catalog)
    return catalog


def still_relevance(query: str, meta: dict) -> int:
    description = str(meta.get("description") or "")
    topics = meta.get("topics") if isinstance(meta.get("topics"), list) else []
    meta_text = description + " " + " ".join(str(item) for item in topics)
    score = len(topic_tags(query) & topic_tags(meta_text))
    score += len(japanese_phrases(query) & (set(str(item) for item in topics) | japanese_phrases(meta_text)))
    return score


def group_still_score(sections: list[Section], headings: list[str], meta: dict) -> int:
    """Heading matches weigh more than a passing mention in the body."""
    by_heading = {section.heading: section for section in sections}
    score = 0
    for heading in headings:
        score += 3 * still_relevance(heading, meta)
        section = by_heading.get(heading)
        if section:
            score += still_relevance(section.body, meta)
    return score


def next_generated_still_name(stem: str, index: int, reserved: set[str]) -> str:
    stills = DATA / "stills"
    n = index
    while True:
        name = f"{stem}-still-{n}.jpg"
        if name not in reserved and not (stills / name).is_file():
            return name
        n += 1


def record_generated_still(name: str, prompt: str, headings: list[str]) -> None:
    catalog = load_still_catalog()
    description = scene_from_prompt_text(prompt)
    catalog[name] = {
        "description": description,
        "topics": still_topics_for(description, headings, Path(name).stem),
    }
    save_still_catalog(catalog)


def map_files_complete(mapping: dict[str, str], headings: list[str]) -> bool:
    stills = DATA / "stills"
    for heading in headings:
        name = mapped_still_name(mapping, heading)
        if not name or not still_filename_ok(name) or not (stills / name).is_file():
            return False
    return True


def choose_still_map(
    stem: str,
    sections: list[Section],
    catalog: dict[str, dict],
    *,
    generate: bool,
) -> dict[str, str]:
    headings = [section.heading for section in sections]
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for index, group in enumerate(four_hold_groups(headings), start=1):
        reused = None
        best_score = 0
        for still_name in sorted(catalog):
            if still_name in used or not still_filename_ok(still_name):
                continue
            if not (DATA / "stills" / still_name).is_file():
                continue
            meta = catalog.get(still_name)
            if not isinstance(meta, dict):
                continue
            score = group_still_score(sections, group, meta)
            if score > best_score:
                best_score = score
                reused = still_name
        if reused and best_score >= 1:
            name = reused
            print(f"[{stem}] reuse {name} for {group[0]} (score {best_score})")
        elif not generate:
            name = f"{stem}-still-{index}.jpg"
            print(f"[{stem}] no related still for {group[0]}; would generate {name}")
        else:
            name = next_generated_still_name(stem, index, used)
            prompt = still_scene_prompt(sections, group)
            print(f"[{stem}] generating still {name}")
            generate_anime_still(DATA / "stills" / name, prompt, stem)
            record_generated_still(name, prompt, group)
            catalog[name] = load_still_catalog().get(name, {})
        used.add(name)
        for heading in group:
            mapping[heading] = name
    return mapping


def ensure_still_assets(stem: str, sections: list[Section], *, weekly: bool) -> None:
    """Reuse a related still from catalog metadata, or generate a new still. At most 4."""
    headings = [section.heading for section in sections]
    stills = DATA / "stills"
    stills.mkdir(parents=True, exist_ok=True)
    catalog = refresh_still_catalog()
    mapping = load_still_map(stem)
    legacy = (not weekly) and stem in KOUHOU_STILLS_LEGACY_ONE_PER_HEADING
    if mapping and map_files_complete(mapping, headings):
        if not legacy and len(set(mapping.values())) > 4:
            raise SystemExit(f"{stem}: at most 4 stills, got {len(set(mapping.values()))}")
        return
    if legacy:
        raise SystemExit(f"legacy still map or files missing for {stem}")
    mapping = choose_still_map(stem, sections, catalog, generate=True)
    (stills / f"{stem}.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[{stem}] wrote still map with {len(set(mapping.values()))} stills")
    if len(set(mapping.values())) > 4:
        raise SystemExit(f"{stem}: at most 4 stills, got {len(set(mapping.values()))}")


def pick_photo(stem: str, heading: str, index: int) -> Path:
    stills = DATA / "stills"
    mapping = load_still_map(stem)
    if mapping is None:
        raise SystemExit(
            f"no still map for {stem} heading {heading!r}; "
            "older Cursor inset stills are not used"
        )
    name = mapped_still_name(mapping, heading)
    if not name:
        raise SystemExit(f"no still mapped for {stem} heading {heading!r}")
    if not still_filename_ok(name):
        raise SystemExit(f"{stem}: still name must be a jpg filename: {name}")
    path = stills / name
    if not path.is_file():
        raise SystemExit(f"still missing: {path}")
    return path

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
