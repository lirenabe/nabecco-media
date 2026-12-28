#!/usr/bin/env python3
"""Anime newscast: reusable studio and overlay plates, then per-video text, stills, captions, and audio."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import subprocess
import sys
import wave
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import common as shared  # noqa: E402
import identity  # noqa: E402

DATA = shared.DATA
REPO = shared.REPO
ANIME = DATA / "anime"
SOURCE = ANIME / "source"
PLATES = ANIME / "plates"
MANIFEST = ANIME / "manifest.json"
LOGO_PATH = REPO / "public" / "logo-header.png"

W, H = 1920, 1080
FPS = shared.FPS
BOW_SEC = 1.45
# No on-screen credit bar (logo is enough). Keep 0 so studio uses full frame height.
FOOTER_H = 0
LAYOUT_SCALE = 0.70
LAYOUT_CROP = (130, 0, 1780, H - FOOTER_H)
LAYOUT_VERSION = 5
LOGO_W = 220
LOGO_XY = (48, 20)
# Site tokens (src/styles/tokens.css): sumi / kaki / seri / paper
COLOR_SUMI = identity.COLOR_SUMI
COLOR_PAPER = identity.COLOR_PAPER
HEADING_GAP_AFTER_LOGO = 24
HEADING_FADE_SEC = 0.35

# Native approved still boxes. Only mouth/eye pixels are swapped.
FEATURE_BOXES = {
    "female_eyes": (1960, 470, 2280, 610),
    "female_mouth": (2000, 655, 2240, 760),
    "male_eyes": (700, 280, 1080, 405),
    "male_mouth": (740, 410, 1060, 545),
}
PLATE_NAMES = (
    "idle",
    "female_talk",
    "male_talk",
    "female_blink",
    "male_blink",
    "female_talk_blink",
    "male_talk_blink",
    "female_talk_male_blink",
    "male_talk_female_blink",
    "bow",
)
SOURCE_FILES = (
    "base.jpg",
    "female_open.jpg",
    "male_open.jpg",
    "female_blink.jpg",
    "male_blink.jpg",
    "bow.jpg",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_source() -> None:
    missing = [name for name in SOURCE_FILES if not (SOURCE / name).is_file()]
    if missing:
        raise SystemExit(
            "anime source stills missing: "
            + ", ".join(missing)
            + f" (put them in {SOURCE})"
        )
    if not LOGO_PATH.is_file():
        raise SystemExit(f"logo not found: {LOGO_PATH}")


def source_fingerprint() -> dict[str, str]:
    files = {name: sha256(SOURCE / name) for name in SOURCE_FILES}
    files["logo-header.png"] = sha256(LOGO_PATH)
    files["layout"] = (
        f"{LAYOUT_VERSION}:{LAYOUT_SCALE}:{LAYOUT_CROP}:{W}x{H}:{BOW_SEC}"
    )
    return files


def plates_ready() -> bool:
    if not MANIFEST.is_file():
        return False
    try:
        saved = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if saved.get("fingerprint") != source_fingerprint():
        return False
    return all((PLATES / f"{name}.png").is_file() for name in PLATE_NAMES)


def _stable_skin_gains(base: Image.Image, src: Image.Image, box: tuple[int, int, int, int]) -> list[float]:
    x0, y0, x1, y1 = box
    pad = 18
    sample = (
        max(0, x0 - pad),
        max(0, y0 - pad),
        min(base.size[0], x1 + pad),
        min(base.size[1], y1 + pad),
    )
    pairs = []
    for b, s in zip(base.crop(sample).get_flattened_data(), src.crop(sample).get_flattened_data()):
        if not (50 < sum(b) / 3 < 230 and 50 < sum(s) / 3 < 230):
            continue
        if max(abs(b[c] - s[c]) for c in range(3)) > 18:
            continue
        pairs.append((b, s))
    if len(pairs) < 40:
        return [1.0, 1.0, 1.0]
    gains = []
    for ch in range(3):
        bmean = sum(p[0][ch] for p in pairs) / len(pairs)
        smean = sum(p[1][ch] for p in pairs) / len(pairs)
        gains.append(1.0 if smean < 1 else bmean / smean)
    return gains


def paste_feature(base: Image.Image, src: Image.Image, feature: str, thresh: int = 22) -> Image.Image:
    box = FEATURE_BOXES[feature]
    gains = _stable_skin_gains(base, src, box)
    matched = src.copy()
    px = matched.load()
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = px[x, y]
            px[x, y] = (
                max(0, min(255, int(r * gains[0]))),
                max(0, min(255, int(g * gains[1]))),
                max(0, min(255, int(b * gains[2]))),
            )
    diff = ImageChops.difference(base, matched)
    mask = Image.new("L", base.size, 0)
    local = Image.new("L", (x1 - x0, y1 - y0), 0)
    dp = diff.crop(box).load()
    lp = local.load()
    for y in range(y1 - y0):
        for x in range(x1 - x0):
            r, g, b = dp[x, y]
            if max(r, g, b) >= thresh:
                lp[x, y] = 255
    mask.paste(local, (x0, y0))
    mask = mask.filter(ImageFilter.MaxFilter(7))
    mask = mask.filter(ImageFilter.GaussianBlur(1.6))
    out = base.copy()
    out.paste(matched, (0, 0), mask)
    return out


def layout_metrics() -> tuple[int, int, int, int]:
    x0, _y0, x1, _y1 = LAYOUT_CROP
    new_w = int(round((x1 - x0) * LAYOUT_SCALE))
    new_h = int(round((LAYOUT_CROP[3] - LAYOUT_CROP[1]) * LAYOUT_SCALE))
    paste_x = 12
    paste_y = (H - FOOTER_H) - new_h
    return paste_x, paste_y, new_w, new_h


def monitor_box() -> tuple[int, int, int, int]:
    _paste_x, _paste_y, new_w, _new_h = layout_metrics()
    left = 12 + new_w + 36
    return (left, 156, 1868, 728)


def _greenish(color: tuple[int, int, int]) -> bool:
    r, g, b = color
    return 50 < g < 150 and g > r + 10 and g > b


def _extend_desk_band(canvas: Image.Image, crop: Image.Image, paste_y: int) -> None:
    """Continue the character plate's desk band, including its black rules.

    A flat rectangle misses the outline and uses a different orange thickness,
    so the seam shows a step and a border that starts or stops.
    """
    px = crop.load()
    sample_x = crop.size[0] - 2
    height = crop.size[1]
    greens = [y for y in range(height) if _greenish(px[sample_x, y])]
    if not greens:
        return
    y0, y1 = greens[0], greens[-1]
    for _ in range(4):
        if y0 > 0:
            r, g, b = px[sample_x, y0 - 1]
            if r > 250 or min(r, g, b) < 140:
                y0 -= 1
                continue
        break
    for _ in range(4):
        if y1 + 1 < height:
            r, g, b = px[sample_x, y1 + 1]
            if r > 250 or min(r, g, b) < 140:
                y1 += 1
                continue
        break
    draw = ImageDraw.Draw(canvas)
    for y in range(y0, y1 + 1):
        draw.line((0, paste_y + y, W - 1, paste_y + y), fill=px[sample_x, y])


def layout_studio(plate: Image.Image) -> Image.Image:
    paste_x, paste_y, new_w, new_h = layout_metrics()
    canvas = Image.new("RGB", (W, H), (247, 244, 239))
    crop = plate.crop(LAYOUT_CROP).resize((new_w, new_h), Image.Resampling.LANCZOS)
    _extend_desk_band(canvas, crop, paste_y)
    canvas.paste(crop, (paste_x, paste_y))

    logo = Image.open(LOGO_PATH).convert("RGBA")
    logo_h = int(logo.size[1] * LOGO_W / logo.size[0])
    logo = logo.resize((LOGO_W, logo_h), Image.Resampling.LANCZOS)
    framed = canvas.convert("RGBA")
    framed.alpha_composite(logo, LOGO_XY)

    mon = monitor_box()
    draw = ImageDraw.Draw(framed)
    draw.rounded_rectangle(
        (mon[0] - 18, mon[1] - 18, mon[2] + 18, mon[3] + 18),
        radius=20,
        fill=(26, 24, 20, 255),
    )
    draw.rounded_rectangle(
        (mon[0] - 5, mon[1] - 5, mon[2] + 5, mon[3] + 5),
        radius=8,
        fill=(184, 83, 9, 255),
    )
    draw.rounded_rectangle(mon, radius=6, fill=(16, 24, 32, 255))
    return framed.convert("RGB")


def make_native_plates() -> dict[str, Image.Image]:
    base = Image.open(SOURCE / "base.jpg").convert("RGB")
    female_open = Image.open(SOURCE / "female_open.jpg").convert("RGB")
    male_open = Image.open(SOURCE / "male_open.jpg").convert("RGB")
    female_blink = Image.open(SOURCE / "female_blink.jpg").convert("RGB")
    male_blink = Image.open(SOURCE / "male_blink.jpg").convert("RGB")
    for im in (female_open, male_open, female_blink, male_blink):
        if im.size != base.size:
            raise SystemExit("anime source stills must share the approved base size")
    female_talk = paste_feature(base, female_open, "female_mouth")
    male_talk = paste_feature(base, male_open, "male_mouth")
    bow = Image.open(SOURCE / "bow.jpg").convert("RGB")
    if bow.size != base.size:
        bow = bow.resize(base.size, Image.Resampling.LANCZOS)
    return {
        "idle": base,
        "female_talk": female_talk,
        "male_talk": male_talk,
        "female_blink": paste_feature(base, female_blink, "female_eyes"),
        "male_blink": paste_feature(base, male_blink, "male_eyes"),
        "female_talk_blink": paste_feature(female_talk, female_blink, "female_eyes"),
        "male_talk_blink": paste_feature(male_talk, male_blink, "male_eyes"),
        "female_talk_male_blink": paste_feature(female_talk, male_blink, "male_eyes"),
        "male_talk_female_blink": paste_feature(male_talk, female_blink, "female_eyes"),
        "bow": bow,
    }


def prepare_plates(force: bool = False) -> None:
    ensure_source()
    if not force and plates_ready():
        print(f"plates ready: {PLATES}")
        prepare_video_plates()
        prepare_thumbnail_plates()
        return
    print("preparing reusable studio plates…")
    PLATES.mkdir(parents=True, exist_ok=True)
    native = make_native_plates()
    for name, im in native.items():
        laid = layout_studio(im.resize((W, H), Image.Resampling.LANCZOS))
        laid.save(PLATES / f"{name}.png", "PNG")
    MANIFEST.write_text(
        json.dumps(
            {
                "fingerprint": source_fingerprint(),
                "plates": list(PLATE_NAMES),
                "monitor": list(monitor_box()),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"plates -> {PLATES}")
    prepare_video_plates(force=True)
    prepare_thumbnail_plates(force=True)


def load_plates() -> dict[str, bytes]:
    plates = {}
    for name in PLATE_NAMES:
        im = Image.open(PLATES / f"{name}.png").convert("RGB")
        if im.size != (W, H):
            raise SystemExit(f"plate size mismatch: {name}")
        plates[name] = im.tobytes()
    return plates


def section_audio_paths(
    sections: list[shared.Section],
    work: Path,
    *,
    weekly: bool,
    alternate_voices: bool,
) -> list[Path]:
    paths: list[Path] = []
    for i, sec in enumerate(sections):
        split = (
            alternate_voices
            and weekly
            and sec.heading in shared.INNER_SPLIT_HEADINGS
        )
        if split:
            chunks = shared.split_roundup_chunks(sec.body)
            for j, _chunk in enumerate(chunks):
                paths.append(work / f"sec_{i:02d}_{j:02d}.mp3")
        else:
            paths.append(work / f"sec_{i:02d}.mp3")
    return paths


def ensure_audio(
    sections: list[shared.Section],
    work: Path,
    *,
    weekly: bool,
    alternate_voices: bool,
    female_voice: str,
    force_tts: bool,
) -> None:
    needed = section_audio_paths(
        sections, work, weekly=weekly, alternate_voices=alternate_voices
    )
    if not force_tts and all(path.is_file() for path in needed):
        print(f"reuse audio {work}")
        return
    api_key = shared.load_api_key()
    readings = shared.load_tts_readings()
    first_topic_idx = shared.first_topic_index(sections)
    work.mkdir(parents=True, exist_ok=True)
    for i, sec in enumerate(sections):
        voice = shared.voice_for_section(
            i, alternate_voices, first_topic_idx, female_voice=female_voice
        )
        split = (
            alternate_voices
            and weekly
            and sec.heading in shared.INNER_SPLIT_HEADINGS
        )
        if split:
            chunks = shared.split_roundup_chunks(sec.body)
            for j, chunk in enumerate(chunks):
                chunk_voice = voice if j % 2 == 0 else shared.other_voice(voice, female_voice)
                out = work / f"sec_{i:02d}_{j:02d}.mp3"
                if force_tts or not out.is_file():
                    print(f"tts {out.name} {chunk_voice}")
                    shared.synthesize(
                        chunk, api_key, out, readings=readings, voice_name=chunk_voice
                    )
        else:
            out = work / f"sec_{i:02d}.mp3"
            if force_tts or not out.is_file():
                print(f"tts {out.name} {voice}")
                shared.synthesize(
                    sec.speak_text, api_key, out, readings=readings, voice_name=voice
                )


def speech_parts(
    sections: list[shared.Section],
    work: Path,
    *,
    weekly: bool,
    alternate_voices: bool,
) -> list[Path]:
    silence = work / "silence.mp3"
    inner_silence = work / "inner_silence.mp3"
    if not silence.is_file():
        shared.make_silence(silence, shared.GAP_SEC)
    if not inner_silence.is_file():
        shared.make_silence(inner_silence, shared.INNER_GAP_SEC)
    parts: list[Path] = []
    for i, sec in enumerate(sections):
        split = (
            alternate_voices
            and weekly
            and sec.heading in shared.INNER_SPLIT_HEADINGS
        )
        if split:
            chunks = shared.split_roundup_chunks(sec.body)
            for j, _chunk in enumerate(chunks):
                parts.append(work / f"sec_{i:02d}_{j:02d}.mp3")
                if j < len(chunks) - 1:
                    parts.append(inner_silence)
        else:
            parts.append(work / f"sec_{i:02d}.mp3")
        if i < len(sections) - 1:
            parts.append(silence)
    return parts


def speaker_and_photos(
    sections: list[shared.Section],
    work: Path,
    photo_stem: str,
    *,
    weekly: bool,
    alternate_voices: bool,
    female_voice: str,
) -> tuple[
    list[tuple[float, float, str]],
    list[tuple[float, float, Path]],
    list[tuple[float, float, str]],
    list[tuple[float, float, str]],
]:
    first_topic_idx = shared.first_topic_index(sections)
    speakers: list[tuple[float, float, str]] = []
    photos: list[tuple[float, float, Path]] = []
    headings: list[tuple[float, float, str]] = []
    cues: list[tuple[float, float, str]] = []
    t = BOW_SEC
    for i, sec in enumerate(sections):
        voice = shared.voice_for_section(
            i, alternate_voices, first_topic_idx, female_voice=female_voice
        )
        split = (
            alternate_voices
            and weekly
            and sec.heading in shared.INNER_SPLIT_HEADINGS
        )
        photo = shared.pick_photo(photo_stem, sec.heading, i)
        section_start = t
        if split:
            chunks = shared.split_roundup_chunks(sec.body)
            for j, chunk in enumerate(chunks):
                chunk_voice = voice if j % 2 == 0 else shared.other_voice(voice, female_voice)
                dur = shared.audio_duration(work / f"sec_{i:02d}_{j:02d}.mp3")
                who = "female" if chunk_voice == female_voice else "male"
                speakers.append((t, t + dur, who))
                cues.extend(shared.cues_for_section(chunk, t, dur))
                t += dur
                if j < len(chunks) - 1:
                    t += shared.INNER_GAP_SEC
        else:
            dur = shared.audio_duration(work / f"sec_{i:02d}.mp3")
            who = "female" if voice == female_voice else "male"
            if not alternate_voices:
                who = "female"
            speakers.append((t, t + dur, who))
            cues.extend(shared.cues_for_section(sec.speak_text, t, dur))
            t += dur
        hold_end = t + (shared.GAP_SEC if i < len(sections) - 1 else 0.0)
        span_start = 0.0 if i == 0 else section_start
        photos.append((span_start, hold_end, photo))
        headings.append((span_start, hold_end, sec.heading))
        t = hold_end
    return speakers, photos, cues, headings


def series_heading(args: argparse.Namespace, stem: str, weekly: bool) -> str:
    """One title for both the in-video title band and the thumbnail."""
    return args.title or identity.thumbnail_heading(stem, weekly=weekly)


def who_at(spans: list[tuple[float, float, str]], t: float) -> str | None:
    for start, end, who in spans:
        if start <= t < end:
            return who
    return None


def bow_state(t: float, total: float) -> str | None:
    if t < BOW_SEC:
        local = t
    elif t >= total - BOW_SEC:
        local = BOW_SEC - (total - t)
    else:
        return None
    if local < 0.18 or local > BOW_SEC - 0.18:
        return "idle"
    return "bow"


def wav_rms(audio: Path, work: Path) -> list[float]:
    wav_path = work / "audio.wav"
    subprocess.run(
        [shared.FFMPEG, "-y", "-i", str(audio), "-ac", "1", "-ar", "16000", str(wav_path)],
        check=True,
        capture_output=True,
    )
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    hop = max(1, rate // FPS)
    rms: list[float] = []
    for i in range(0, len(samples), hop):
        chunk = samples[i : i + hop]
        if not chunk:
            break
        acc = sum(s * s for s in chunk) / len(chunk)
        rms.append(math.sqrt(acc))
    return rms


def render_base(
    plates: dict[str, bytes],
    speakers: list[tuple[float, float, str]],
    rms: list[float],
    total: float,
    out: Path,
) -> None:
    voiced = sorted(v for v in rms if v > 200)
    thresh = voiced[int(len(voiced) * 0.28)] if voiced else 400
    proc = subprocess.Popen(
        [
            shared.FFMPEG,
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            str(out),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None
    nframes = int(round(total * FPS))
    next_blink = 2.4
    blink_who = "female"
    blink_until = -1.0
    active_blink = None
    blink_talking_who = None
    for i in range(nframes):
        t = i / FPS
        state = bow_state(t, total)
        if state == "bow":
            name = "bow"
        elif state == "idle":
            name = "idle"
        else:
            who = who_at(speakers, t)
            level = rms[i] if i < len(rms) else 0.0
            talking_who = who if who and level >= thresh else None
            if t >= next_blink and BOW_SEC <= t < total - BOW_SEC:
                active_blink = blink_who
                blink_until = t + 0.12
                blink_talking_who = talking_who
                blink_who = "male" if blink_who == "female" else "female"
                next_blink = t + (2.8 if blink_who == "male" else 3.4)
            if t < blink_until and active_blink:
                mouth_who = blink_talking_who
                if mouth_who == active_blink:
                    name = f"{active_blink}_talk_blink"
                elif mouth_who and mouth_who != active_blink:
                    name = f"{mouth_who}_talk_{active_blink}_blink"
                else:
                    name = f"{active_blink}_blink"
            elif talking_who == "male":
                name = "male_talk"
            elif talking_who == "female":
                name = "female_talk"
            else:
                name = "idle"
        proc.stdin.write(plates[name])
        if i % 500 == 0:
            print(f"base frame {i}/{nframes}")
    proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.wait() != 0:
        raise SystemExit(f"ffmpeg base encode failed:\n{err[-1500:]}")


def make_monitor_png(photo: Path, path: Path) -> None:
    _monitor_overlay(photo).save(path, "PNG")


def logo_height(logo_w: int = LOGO_W) -> int:
    with Image.open(LOGO_PATH) as logo:
        return int(logo.size[1] * logo_w / logo.size[0])


def _fit_heading_line(text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    if font.getlength(text) <= max_w:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    best = ell
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid] + ell
        if font.getlength(cand) <= max_w:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


# Shared in-video overlay parts. Bump when these parts change.
# Per-video title text, topic themes, stills, and captions are not cached here.
VIDEO_LAYOUT_VERSION = 1
VIDEO_MANIFEST = PLATES / "video_manifest.json"
TITLE_ACCENT_W = 8
TITLE_PAD_X = 20
TITLE_FONT_SIZE = 30
THEME_INSET = 16
THEME_PAD_X, THEME_PAD_Y = 14, 9
THEME_RADIUS = 8
THEME_FONT_SIZE, THEME_MIN_FONT_SIZE = 26, 18
THEME_SLICE = THEME_RADIUS + 2
MONITOR_RADIUS = 6
# Section headings that repeat in every issue of a series.
FIXED_THEMES = {
    "オープニング": "opening",
    "ヘッドライン": "headline",
    "今週の秋田": "this_week",
    "イベント情報": "events",
    "エンディング": "ending",
}
VIDEO_PLATE_NAMES = (
    "video_title_weekly",
    "video_title_kouhou",
    "video_theme_band",
    "video_monitor_mask",
    *(f"video_theme_{slug}" for slug in FIXED_THEMES.values()),
)


def title_band_box() -> tuple[int, int, int, int]:
    """Inclusive box of the title band to the right of the logo (height matches logo)."""
    left = LOGO_XY[0] + LOGO_W + HEADING_GAP_AFTER_LOGO
    top = LOGO_XY[1]
    return (left, top, monitor_box()[0] - 28, top + logo_height())


def title_plate_name(weekly: bool) -> str:
    return "video_title_weekly" if weekly else "video_title_kouhou"


def video_fingerprint() -> dict[str, str]:
    return {
        "version": str(VIDEO_LAYOUT_VERSION),
        "title": ",".join(str(v) for v in title_band_box()),
        "colors": repr((identity.band_colors(True), identity.band_colors(False), COLOR_SUMI, COLOR_PAPER)),
        "monitor": ",".join(str(v) for v in monitor_box()),
        "theme": f"{THEME_INSET}:{THEME_PAD_X}:{THEME_PAD_Y}:{THEME_RADIUS}:{THEME_FONT_SIZE}:{THEME_MIN_FONT_SIZE}",
        "fixed": ",".join(FIXED_THEMES),
        "font": sha256(Path(shared.FONT)),
    }


def video_plates_ready() -> bool:
    if not VIDEO_MANIFEST.is_file():
        return False
    try:
        saved = json.loads(VIDEO_MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if saved.get("fingerprint") != video_fingerprint():
        return False
    return all((PLATES / f"{name}.png").is_file() for name in VIDEO_PLATE_NAMES)


def prepare_video_plates(force: bool = False) -> None:
    """Shared in-video parts: series title bands, theme band, monitor mask, fixed themes."""
    if not force and video_plates_ready():
        return
    PLATES.mkdir(parents=True, exist_ok=True)
    left, top, right, bottom = title_band_box()
    for weekly in (True, False):
        band, accent = identity.band_colors(weekly)
        plate = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(plate)
        draw.rectangle((left, top, right, bottom), fill=band)
        draw.rectangle((left, top, left + TITLE_ACCENT_W, bottom), fill=accent)
        plate.save(PLATES / f"{title_plate_name(weekly)}.png", "PNG")

    # Nine-slice source: the corners stay fixed and the middle stretches to each theme.
    side = THEME_SLICE * 2 + 1
    theme_band = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(theme_band).rounded_rectangle(
        (0, 0, side - 1, side - 1), radius=THEME_RADIUS, fill=COLOR_SUMI
    )
    theme_band.save(PLATES / "video_theme_band.png", "PNG")

    mon = monitor_box()
    pw, ph = mon[2] - mon[0], mon[3] - mon[1]
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=MONITOR_RADIUS, fill=255)
    mask.save(PLATES / "video_monitor_mask.png", "PNG")

    for heading, slug in FIXED_THEMES.items():
        _theme_overlay(heading).save(PLATES / f"video_theme_{slug}.png", "PNG")

    VIDEO_MANIFEST.write_text(
        json.dumps(
            {
                "fingerprint": video_fingerprint(),
                "plates": list(VIDEO_PLATE_NAMES),
                "title_band": list(title_band_box()),
                "theme_origin": [mon[0] + THEME_INSET, mon[1] + THEME_INSET],
                "fixed_themes": FIXED_THEMES,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _video_plate(name: str, mode: str = "RGBA") -> Image.Image:
    with Image.open(PLATES / f"{name}.png") as plate:
        return plate.convert(mode)


def make_title_png(title: str, path: Path, *, weekly: bool) -> None:
    """Insert this video's title into the shared series title band."""
    overlay = _video_plate(title_plate_name(weekly))
    left, top, right, bottom = title_band_box()
    text_x = left + TITLE_ACCENT_W + TITLE_PAD_X
    font = ImageFont.truetype(shared.FONT, TITLE_FONT_SIZE)
    line = _fit_heading_line(title, font, max(80, right - text_x - TITLE_PAD_X))
    ascent, descent = font.getmetrics()
    text_y = top + ((bottom - top) - (ascent + descent)) // 2 - 2
    ImageDraw.Draw(overlay).text((text_x, text_y), line, fill=COLOR_PAPER, font=font)
    overlay.save(path, "PNG")


def _stretch_theme_band(width: int, height: int) -> Image.Image:
    src = _video_plate("video_theme_band")
    s = THEME_SLICE
    xs = ((0, s, 0, s), (s, s + 1, s, width - s), (s + 1, src.width, width - s, width))
    ys = ((0, s, 0, s), (s, s + 1, s, height - s), (s + 1, src.height, height - s, height))
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for sx0, sx1, dx0, dx1 in xs:
        for sy0, sy1, dy0, dy1 in ys:
            if dx1 <= dx0 or dy1 <= dy0:
                continue
            piece = src.crop((sx0, sy0, sx1, sy1))
            if piece.size != (dx1 - dx0, dy1 - dy0):
                piece = piece.resize((dx1 - dx0, dy1 - dy0), Image.Resampling.NEAREST)
            out.paste(piece, (dx0, dy0))
    return out


def _theme_overlay(heading: str) -> Image.Image:
    """Theme at the top-left of the monitor, on one line inside the image."""
    mon = monitor_box()
    text_max = (mon[2] - mon[0]) - THEME_INSET * 2 - THEME_PAD_X * 2
    size = THEME_FONT_SIZE
    font = ImageFont.truetype(shared.FONT, size)
    while size > THEME_MIN_FONT_SIZE and font.getlength(heading) > text_max:
        size -= 1
        font = ImageFont.truetype(shared.FONT, size)
    line = _fit_heading_line(heading, font, text_max)
    ascent, descent = font.getmetrics()
    left, top = mon[0] + THEME_INSET, mon[1] + THEME_INSET
    width = int(math.ceil(font.getlength(line))) + THEME_PAD_X * 2 + 1
    height = ascent + descent + THEME_PAD_Y * 2 + 1
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    overlay.paste(_stretch_theme_band(width, height), (left, top))
    ImageDraw.Draw(overlay).text(
        (left + THEME_PAD_X, top + THEME_PAD_Y), line, fill=COLOR_PAPER, font=font
    )
    return overlay


def theme_png(heading: str, path: Path) -> Path:
    """Reuse a fixed section theme, or insert this topic into the shared theme band."""
    slug = FIXED_THEMES.get(heading)
    if slug is not None:
        return PLATES / f"video_theme_{slug}.png"
    _theme_overlay(heading).save(path, "PNG")
    return path


THUMB_W, THUMB_H = 1280, 720
# Bump when the shared thumbnail plates change. Per-video text and stills are not cached here.
THUMB_LAYOUT_VERSION = 1
THUMB_CAST_H = 500
THUMB_CAST_XY = (28, H - THUMB_CAST_H - 16)
THUMB_PLATE_NAMES = ("thumb_characters", "thumb_cast", "thumb_logo", "thumb_monitor")
THUMB_MANIFEST = PLATES / "thumb_manifest.json"


def thumbnail_path_for(stem: str) -> Path:
    return DATA / "out" / f"{stem}-anime.jpg"


def _monitor_overlay(photo: Path | None) -> Image.Image:
    mon = monitor_box()
    pw, ph = mon[2] - mon[0], mon[3] - mon[1]
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if photo is not None and photo.is_file():
        with Image.open(photo) as src:
            fitted = shared.cover_fit(src.convert("RGB"), pw, ph)
    else:
        fitted = Image.new("RGB", (pw, ph), (16, 24, 32))
    overlay.paste(fitted, (mon[0], mon[1]), _video_plate("video_monitor_mask", "L"))
    return overlay


def _thumb_dist(color: tuple[int, int, int], target: tuple[int, int, int]) -> float:
    return math.sqrt(
        (color[0] - target[0]) ** 2
        + (color[1] - target[1]) ** 2
        + (color[2] - target[2]) ** 2
    )


def _thumb_is_wall(color: tuple[int, int, int]) -> bool:
    r, g, b = color
    return r >= 232 and g >= 226 and b >= 216 and (r - b) <= 18 and abs(r - g) <= 16


def _thumb_is_desk_green(color: tuple[int, int, int]) -> bool:
    return _thumb_dist(color, (79, 112, 81)) <= 26


def _thumb_is_desk_orange(color: tuple[int, int, int]) -> bool:
    return _thumb_dist(color, (205, 124, 34)) <= 26


def _thumb_is_desk_white(color: tuple[int, int, int]) -> bool:
    r, g, b = color
    return r >= 226 and g >= 216 and b >= 204 and (r - b) <= 20


def _thumb_is_near_white(color: tuple[int, int, int]) -> bool:
    r, g, b = color
    return r >= 220 and g >= 210 and b >= 198 and (r - b) <= 24


def _thumb_flood(
    px,
    width: int,
    height: int,
    pred,
    seeds: list[tuple[int, int]],
) -> set[tuple[int, int]]:
    seen: set[tuple[int, int]] = set()
    queue: deque[tuple[int, int]] = deque()
    for x, y in seeds:
        if 0 <= x < width and 0 <= y < height and (x, y) not in seen and pred(px[x, y]):
            seen.add((x, y))
            queue.append((x, y))
    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (
                0 <= nx < width
                and 0 <= ny < height
                and (nx, ny) not in seen
                and pred(px[nx, ny])
            ):
                seen.add((nx, ny))
                queue.append((nx, ny))
    return seen


def _thumb_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.truetype(shared.FONT, size)


def _thumb_spans(mask_px, width: int, y: int, min_run: int = 20) -> list[tuple[int, int]]:
    xs = [x for x in range(width) if mask_px[x, y]]
    runs: list[tuple[int, int]] = []
    if not xs:
        return runs
    start = prev = xs[0]
    for x in xs[1:]:
        if x > prev + 6:
            if prev - start + 1 >= min_run:
                runs.append((start, prev))
            start = x
        prev = x
    if prev - start + 1 >= min_run:
        runs.append((start, prev))
    return runs


def _thumb_opaque_spans(px, width: int, y: int) -> list[tuple[int, int]]:
    xs = [x for x in range(width) if px[x, y][3] > 180]
    runs: list[tuple[int, int]] = []
    if not xs:
        return runs
    start = prev = xs[0]
    for x in xs[1:]:
        if x > prev + 3:
            runs.append((start, prev))
            start = x
        prev = x
    runs.append((start, prev))
    return runs


def thumbnail_characters(*, force: bool = False) -> Image.Image:
    """Cut the two anchors out of the studio plate, keeping video positions."""
    cache = PLATES / "thumb_characters.png"
    if not force and cache.is_file() and thumb_plates_ready():
        return Image.open(cache).convert("RGBA")
    source = SOURCE / "base.jpg"
    if not source.is_file():
        raise SystemExit(f"studio source missing: {source}")
    src = Image.open(source).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
    width, height = src.size
    px = src.load()
    wall = _thumb_flood(
        px,
        width,
        height,
        _thumb_is_wall,
        [(x, 0) for x in range(width)]
        + [(0, y) for y in range(height)]
        + [(width - 1, y) for y in range(height)],
    )
    mask = Image.new("L", (width, height), 0)
    mp = mask.load()
    for y in range(height):
        for x in range(width):
            if (x, y) not in wall and y < 545:
                mp[x, y] = 255

    runs = _thumb_spans(mp, width, 520)
    if len(runs) < 2:
        raise SystemExit("thumbnail character spans not found")
    male = (max(0, runs[0][0] - 40), min(width - 1, runs[0][1] + 40))
    female = (max(0, runs[1][0] - 40), min(width - 1, runs[1][1] + 40))
    mid = (male[1] + female[0]) // 2

    def _thumb_bg(x: int, y: int, color: tuple[int, int, int]) -> bool:
        if (x, y) in wall or _thumb_is_wall(color):
            return True
        if _thumb_is_desk_green(color) or _thumb_is_desk_white(color):
            return True
        # Keep the kimono. The desk stripe is the same orange, so keep it only on the female side.
        if _thumb_is_desk_orange(color) and not (x >= female[0] and y >= 670):
            return True
        if _thumb_is_near_white(color) and x < mid and y >= 700:
            return True
        return False

    for y in range(530, height):
        for span in (male, female):
            for x in range(span[0], span[1] + 1):
                if not _thumb_bg(x, y, px[x, y]):
                    mp[x, y] = 255

    # Grow into straw tips and sleeves. The upper-body span is narrower than the bust.
    queue = deque((x, y) for y in range(height) for x in range(width) if mp[x, y])
    seen = set(queue)
    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if not (0 <= nx < width and 0 <= ny < height) or (nx, ny) in seen:
                continue
            if (x < mid) != (nx < mid) or ny < 500:
                seen.add((nx, ny))
                continue
            seen.add((nx, ny))
            if _thumb_bg(nx, ny, px[nx, ny]):
                continue
            mp[nx, ny] = 255
            queue.append((nx, ny))

    # Close hair slits so the series color does not show through the hair.
    for y in range(470, 980):
        for x0, x1 in ((180, 1100), (1120, 1800)):
            x = x0
            while x < x1:
                if mp[x, y]:
                    x += 1
                    continue
                gap_start = x
                while x < x1 and mp[x, y] == 0:
                    x += 1
                gap = x - gap_start
                if (
                    1 <= gap <= 18
                    and gap_start > x0
                    and x < x1
                    and mp[gap_start - 1, y]
                    and mp[x, y]
                    and max(px[gap_start - 1, y]) < 140
                    and max(px[x, y]) < 140
                ):
                    for gx in range(gap_start, x):
                        mp[gx, y] = 255

    rgba = src.convert("RGBA")
    rp = rgba.load()
    for y in range(height):
        for x in range(width):
            if not mp[x, y]:
                rp[x, y] = (0, 0, 0, 0)
                continue
            color = px[x, y]
            if ((x, y) in wall or _thumb_is_wall(color)) and max(color) > 180:
                fill = None
                for dist_px in range(1, 18):
                    for nx, ny in (
                        (x, y - dist_px),
                        (x, y + dist_px),
                        (x - dist_px, y),
                        (x + dist_px, y),
                    ):
                        if (
                            0 <= nx < width
                            and 0 <= ny < height
                            and mp[nx, ny]
                            and (nx, ny) not in wall
                            and not _thumb_is_wall(px[nx, ny])
                        ):
                            fill = px[nx, ny]
                            break
                    if fill is not None:
                        break
                rp[x, y] = (*(fill or color), 255)
            else:
                rp[x, y] = (*color, 255)

    paste_x, paste_y, new_w, new_h = layout_metrics()
    crop = rgba.crop(LAYOUT_CROP).resize((new_w, new_h), Image.Resampling.LANCZOS)
    laid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    laid.alpha_composite(crop, (paste_x, paste_y))
    laid_px = laid.load()

    # Desk rules cross the bust. Drop only the stubs that stick out past the restored silhouette.
    rule_bands = []
    for source_y in (535, 631, 649, 780):
        laid_y = paste_y + int(round(source_y * LAYOUT_SCALE))
        rule_bands.append((laid_y - 5, laid_y + 7))
    rule_bands.append((H - 18, H - 1))

    def _in_rule_band(y: int) -> bool:
        return any(top <= y <= bot for top, bot in rule_bands)

    def _laid_span(y: int, x0: int, x1: int) -> tuple[int, int] | None:
        xs = [x for x in range(x0, x1) if laid_px[x, y][3] > 80]
        if not xs:
            return None
        runs_here: list[tuple[int, int]] = []
        start = prev = xs[0]
        for x in xs[1:]:
            if x > prev + 3:
                if prev - start + 1 >= 8:
                    runs_here.append((start, prev))
                start = x
            prev = x
        if prev - start + 1 >= 8:
            runs_here.append((start, prev))
        if not runs_here:
            return None
        return (min(run[0] for run in runs_here), max(run[1] for run in runs_here))

    for x0, x1 in ((0, 700), (700, 1250)):
        for top, bot in rule_bands:
            refs: list[tuple[int, int]] = []
            for yy in range(top - 1, max(0, top - 16), -1):
                if _in_rule_band(yy):
                    continue
                span = _laid_span(yy, x0, x1)
                if span is not None:
                    refs.append(span)
                    break
            for yy in range(bot + 1, min(H, bot + 16)):
                if _in_rule_band(yy):
                    continue
                span = _laid_span(yy, x0, x1)
                if span is not None:
                    refs.append(span)
                    break
            if not refs:
                continue
            left = min(span[0] for span in refs)
            right = max(span[1] for span in refs)
            for y in range(max(0, top), min(H, bot + 1)):
                for x in range(x0, x1):
                    if laid_px[x, y][3] < 20:
                        continue
                    if left - 2 <= x <= right + 2:
                        continue
                    laid_px[x, y] = (0, 0, 0, 0)

    # Hair edges can keep a short rule tick after the silhouette clip.
    for top, bot in rule_bands:
        ref = top - 1
        while ref > 0 and _in_rule_band(ref):
            ref -= 1
        hair = [
            x
            for x in range(780, 1160)
            if laid_px[x, ref][3] > 180 and max(laid_px[x, ref][:3]) < 120
        ]
        if len(hair) < 8:
            continue
        left, right = hair[0], hair[-1]
        for y in range(max(0, top), min(H, bot + 1)):
            for x in list(range(max(0, left - 18), left - 1)) + list(range(right + 2, min(W, right + 19))):
                r, g, b, a = laid_px[x, y]
                if a > 12 and (max(r, g, b) < 140 or (g > r + 4 and g > b)):
                    laid_px[x, y] = (0, 0, 0, 0)

    # The desk leaves a thin baseline under the hands. Keep the hands, drop the line.
    def _baseline_pixel(color: tuple[int, int, int, int]) -> bool:
        r, g, b, a = color
        if a < 40:
            return True
        if max(r, g, b) < 70:
            return True
        return max(r, g, b) - min(r, g, b) <= 18 and 70 <= max(r, g, b) <= 210

    for x in range(W):
        y = H - 1
        while y > 1035 and laid_px[x, y][3] < 20:
            y -= 1
        stripped = 0
        while (
            y > 1035
            and stripped < 8
            and laid_px[x, y][3] >= 20
            and _baseline_pixel(laid_px[x, y])
        ):
            laid_px[x, y] = (0, 0, 0, 0)
            stripped += 1
            y -= 1

    PLATES.mkdir(parents=True, exist_ok=True)
    laid.save(cache, "PNG")
    return laid


def thumb_fingerprint() -> dict[str, str]:
    return {
        "version": str(THUMB_LAYOUT_VERSION),
        "source": sha256(SOURCE / "base.jpg"),
        "logo": sha256(LOGO_PATH),
        "cast": f"{THUMB_CAST_H}:{THUMB_CAST_XY[0]}:{THUMB_CAST_XY[1]}",
        "monitor": ",".join(str(v) for v in monitor_box()),
    }


def thumb_plates_ready() -> bool:
    if not THUMB_MANIFEST.is_file():
        return False
    try:
        saved = json.loads(THUMB_MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if saved.get("fingerprint") != thumb_fingerprint():
        return False
    return all((PLATES / f"{name}.png").is_file() for name in THUMB_PLATE_NAMES)


def prepare_thumbnail_plates(force: bool = False) -> None:
    """Shared thumbnail layers. Title, themes, series color, and the still stay per video."""
    if not force and thumb_plates_ready():
        return
    PLATES.mkdir(parents=True, exist_ok=True)
    characters = thumbnail_characters(force=force)
    cast = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bbox = characters.split()[-1].getbbox()
    if bbox is not None:
        group = characters.crop(bbox)
        scale = THUMB_CAST_H / group.size[1]
        group = group.resize(
            (max(1, int(round(group.size[0] * scale))), THUMB_CAST_H),
            Image.Resampling.LANCZOS,
        )
        cast.alpha_composite(group, THUMB_CAST_XY)
    cast.save(PLATES / "thumb_cast.png", "PNG")

    logo = Image.open(LOGO_PATH).convert("RGBA")
    logo_h = logo_height()
    logo = logo.resize((LOGO_W, logo_h), Image.Resampling.LANCZOS)
    logo_plate = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    plate = (
        LOGO_XY[0] - 14,
        LOGO_XY[1] - 10,
        LOGO_XY[0] + LOGO_W + 14,
        LOGO_XY[1] + logo_h + 10,
    )
    ImageDraw.Draw(logo_plate).rounded_rectangle(plate, radius=12, fill=(247, 244, 239, 255))
    logo_plate.alpha_composite(logo, LOGO_XY)
    logo_plate.save(PLATES / "thumb_logo.png", "PNG")

    mon = monitor_box()
    monitor = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(monitor)
    draw.rounded_rectangle(
        (mon[0] - 18, mon[1] - 18, mon[2] + 18, mon[3] + 18),
        radius=20,
        fill=(26, 24, 20, 255),
    )
    draw.rounded_rectangle(
        (mon[0] - 5, mon[1] - 5, mon[2] + 5, mon[3] + 5),
        radius=8,
        fill=(184, 83, 9, 255),
    )
    monitor.save(PLATES / "thumb_monitor.png", "PNG")
    THUMB_MANIFEST.write_text(
        json.dumps({"fingerprint": thumb_fingerprint(), "plates": list(THUMB_PLATE_NAMES)}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def thumbnail_themes(headings: list[str], *, weekly: bool, limit: int = 3) -> list[str]:
    """A few topics for the thumbnail, kept below the series title."""
    themes: list[str] = []
    if weekly:
        for heading in headings:
            if heading.startswith("ヘッドライン") and heading != "ヘッドライン" and " " in heading:
                topic = heading.split(" ", 1)[1].strip()
                if topic:
                    themes.append(topic)
    else:
        for heading in headings:
            if heading not in ("オープニング", "エンディング", "ヘッドライン") and heading.strip():
                themes.append(heading.strip())
    return themes[:limit]


def _wrap_theme(text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    if font.getlength(text) <= max_w:
        return [text]
    break_at = -1
    for i, ch in enumerate(text):
        if ch in "のをはがにでと・、 " and 2 <= i <= len(text) - 2:
            left = text[: i + 1].strip()
            right = text[i + 1 :].strip()
            if left and right and font.getlength(left) <= max_w and font.getlength(right) <= max_w:
                break_at = i
    if break_at < 0:
        mid = max(1, len(text) // 2)
        return [text[:mid], text[mid:]]
    return [text[: break_at + 1].strip(), text[break_at + 1 :].strip()]


def write_thumbnail(
    stem: str,
    *,
    weekly: bool,
    still: Path | None,
    out: Path,
    themes: list[str] | None = None,
    title: str | None = None,
) -> Path:
    """Series thumbnail from shared plates plus this video's color, text, and still."""
    prepare_plates()
    prepare_thumbnail_plates()
    bg = identity.band_rgb(weekly)
    canvas = Image.new("RGBA", (W, H), (*bg, 255))
    canvas.alpha_composite(Image.open(PLATES / "thumb_cast.png").convert("RGBA"))
    canvas.alpha_composite(Image.open(PLATES / "thumb_logo.png").convert("RGBA"))
    canvas.alpha_composite(Image.open(PLATES / "thumb_monitor.png").convert("RGBA"))
    canvas.alpha_composite(_monitor_overlay(still))

    heading = title or identity.thumbnail_heading(stem, weekly=weekly)
    text_x = LOGO_XY[0]
    mon = monitor_box()
    max_w = mon[0] - 36 - text_x
    heading_size = 76
    heading_font = _thumb_font("/System/Library/Fonts/ヒラギノ角ゴシック W8.ttc", heading_size)
    while heading_size > 52 and heading_font.getlength(heading) > max_w:
        heading_size -= 2
        heading_font = _thumb_font("/System/Library/Fonts/ヒラギノ角ゴシック W8.ttc", heading_size)
    heading = _fit_heading_line(heading, heading_font, max_w)
    logo_bottom = LOGO_XY[1] + logo_height() + 10
    heading_y = logo_bottom + 40
    draw = ImageDraw.Draw(canvas)
    draw.text((text_x, heading_y), heading, fill=(255, 255, 255, 255), font=heading_font)
    ascent, descent = heading_font.getmetrics()

    theme_lines = [line.strip() for line in (themes or []) if line.strip()][:3]
    if theme_lines:
        theme_top = heading_y + ascent + descent + 28
        theme_size = min(40, heading_size - 28)
        theme_font = _thumb_font("/System/Library/Fonts/ヒラギノ角ゴシック W7.ttc", theme_size)
        chip_pad_x = 18
        chip_pad_y = 10
        accent_w = 14
        chip_inner = max_w - accent_w - chip_pad_x * 2 - 12
        while theme_size > 26 and any(theme_font.getlength(line) > chip_inner for line in theme_lines):
            theme_size -= 2
            theme_font = _thumb_font("/System/Library/Fonts/ヒラギノ角ゴシック W7.ttc", theme_size)
        theme_lines = [_fit_heading_line(line, theme_font, chip_inner) for line in theme_lines]
        t_ascent, t_descent = theme_font.getmetrics()
        chip_h = t_ascent + t_descent + chip_pad_y * 2
        # Sumi stays readable on both series backgrounds. The deep series color blends into them.
        accent = (26, 24, 20, 255)
        for i, line in enumerate(theme_lines):
            top = theme_top + i * (chip_h + 14)
            text_w = theme_font.getlength(line)
            chip = (
                text_x,
                top,
                text_x + accent_w + 12 + int(text_w) + chip_pad_x,
                top + chip_h,
            )
            draw.rounded_rectangle(chip, radius=12, fill=(247, 244, 239, 255), outline=accent, width=3)
            draw.rounded_rectangle(
                (chip[0], chip[1], chip[0] + accent_w + 8, chip[3]),
                radius=12,
                fill=accent,
            )
            draw.rectangle((chip[0] + accent_w, chip[1], chip[0] + accent_w + 8, chip[3]), fill=accent)
            draw.text(
                (chip[0] + accent_w + 16, top + chip_pad_y),
                line,
                fill=(26, 24, 20, 255),
                font=theme_font,
            )

    frame = canvas.convert("RGB").resize((THUMB_W, THUMB_H), Image.Resampling.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.save(out, "JPEG", quality=90, optimize=True)
    print(f"thumbnail: {out}")
    return out


def opening_still(stem: str, heading: str) -> Path | None:
    try:
        return shared.pick_photo(stem, heading, 0)
    except SystemExit:
        return None


def compose_final(
    base: Path,
    audio: Path,
    photos: list[tuple[float, float, Path]],
    headings: list[tuple[float, float, str]],
    title: str,
    cues: list[tuple[float, float, str]],
    work: Path,
    out: Path,
    total: float,
    *,
    weekly: bool,
) -> None:
    prepare_video_plates()
    mon_dir = work / "monitors"
    head_dir = work / "headings"
    cap_dir = work / "caps"
    mon_dir.mkdir(parents=True, exist_ok=True)
    head_dir.mkdir(parents=True, exist_ok=True)
    cap_dir.mkdir(parents=True, exist_ok=True)
    for old in (
        list(mon_dir.glob("mon_*.png"))
        + list(head_dir.glob("head_*.png"))
        + list(head_dir.glob("title.png"))
        + list(cap_dir.glob("cap_*.png"))
    ):
        old.unlink()

    monitor_paths: list[Path] = []
    for i, (_s, _e, photo) in enumerate(photos):
        path = mon_dir / f"mon_{i:02d}.png"
        make_monitor_png(photo, path)
        monitor_paths.append(path)

    heading_paths: list[Path] = []
    for i, (_s, _e, heading) in enumerate(headings):
        heading_paths.append(theme_png(heading, head_dir / f"head_{i:02d}.png"))

    title_path = head_dir / "title.png"
    make_title_png(title, title_path, weekly=weekly)

    max_cues = 80
    use = cues[:max_cues]
    if len(cues) > max_cues:
        print(f"warning: captions truncated {len(cues)} -> {max_cues}")
    cap_paths: list[Path] = []
    for i, (_s, _e, text) in enumerate(use):
        path = cap_dir / f"cap_{i:03d}.png"
        shared.make_caption_png(text, path)
        cap_paths.append(path)

    cmd: list[str] = [shared.FFMPEG, "-y", "-i", str(base), "-i", str(audio)]
    for path in monitor_paths:
        cmd += ["-loop", "1", "-t", f"{total:.3f}", "-i", str(path)]
    for path in heading_paths:
        cmd += ["-loop", "1", "-t", f"{total:.3f}", "-i", str(path)]
    cmd += ["-loop", "1", "-t", f"{total:.3f}", "-i", str(title_path)]
    for path in cap_paths:
        cmd += ["-i", str(path)]

    parts: list[str] = []
    prev = "0:v"
    input_i = 2

    # Monitors: hard cut (same as before).
    for i, (start, end, _photo) in enumerate(photos):
        nxt = f"m{i}"
        if i == len(photos) - 1:
            enable = f"gte(t\\,{start:.3f})"
        else:
            enable = f"gte(t\\,{start:.3f})*lt(t\\,{end:.3f})"
        parts.append(f"[{prev}][{input_i}:v]overlay=0:0:enable='{enable}'[{nxt}]")
        prev = nxt
        input_i += 1

    # Themes fade in place so they stay inside the monitor.
    for i, (start, end, _heading) in enumerate(headings):
        is_last = i == len(headings) - 1
        span = max(0.05, (total if is_last else end) - start)
        fade = min(HEADING_FADE_SEC, span / 3)
        faded = f"hf{i}"
        chain = f"[{input_i}:v]format=rgba,fade=t=in:st={start:.3f}:d={fade:.3f}:alpha=1"
        if is_last:
            enable = f"gte(t\\,{start:.3f})"
        else:
            chain += f",fade=t=out:st={end - fade:.3f}:d={fade:.3f}:alpha=1"
            enable = f"gte(t\\,{start:.3f})*lt(t\\,{end:.3f})"
        parts.append(f"{chain}[{faded}]")
        nxt = f"h{i}"
        parts.append(f"[{prev}][{faded}]overlay=0:0:format=auto:enable='{enable}'[{nxt}]")
        prev = nxt
        input_i += 1

    title_label = "title"
    parts.append(f"[{prev}][{input_i}:v]overlay=0:0[{title_label}]")
    prev = title_label
    input_i += 1

    for i, (start, end, _text) in enumerate(use):
        nxt = "vout" if i == len(use) - 1 else f"c{i}"
        enable = f"between(t\\,{start:.3f}\\,{end:.3f})"
        parts.append(f"[{prev}][{input_i}:v]overlay=0:0:enable='{enable}'[{nxt}]")
        prev = nxt
        input_i += 1
    if prev != "vout":
        parts.append(f"[{prev}]copy[vout]")

    cmd += [
        "-filter_complex",
        ";".join(parts),
        "-map",
        "[vout]",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg compose failed:\n{proc.stderr[-2000:]}")

def resolve_script(kind: str, vol: int | None, script: Path | None) -> Path:
    if script:
        path = script if script.is_absolute() else DATA / "scripts" / script
    elif kind == "weekly":
        if vol is None:
            raise SystemExit("--vol N is required for --kind weekly")
        path = DATA / "scripts" / f"weekly-vol{vol}.txt"
    else:
        raise SystemExit("kouhou anime video needs --script under data/video/scripts/")
    if not path.is_file():
        raise SystemExit(f"script not found: {path}")
    return path


def build_video(args: argparse.Namespace) -> Path:
    prepare_plates(force=args.force_plates)
    script_path = resolve_script(args.kind, args.vol, args.script)
    stem = script_path.stem
    weekly = args.kind == "weekly" or stem.startswith("weekly")
    title = series_heading(args, stem, weekly)
    sections = shared.parse_script(script_path)
    headings = [sec.heading for sec in sections]
    if weekly:
        shared.require_weekly_script(sections)
    shared.ensure_still_assets(stem, sections, weekly=weekly)
    if weekly:
        shared.require_weekly_still_run(stem, headings)
    else:
        shared.require_kouhou_still_run(stem, headings)
    audio_work = DATA / "work" / (args.reuse_audio_stem or stem)
    needed = section_audio_paths(
        sections,
        audio_work,
        weekly=weekly,
        alternate_voices=args.alternate_voices,
    )
    if args.force_tts or not all(path.is_file() for path in needed):
        audio_work = DATA / "work" / f"{stem}-anime"
    ensure_audio(
        sections,
        audio_work,
        weekly=weekly,
        alternate_voices=args.alternate_voices,
        female_voice=args.female_voice,
        force_tts=args.force_tts,
    )

    work = DATA / "work" / f"{stem}-anime"
    work.mkdir(parents=True, exist_ok=True)
    speakers, photos, cues, headings = speaker_and_photos(
        sections,
        audio_work,
        stem,
        weekly=weekly,
        alternate_voices=args.alternate_voices,
        female_voice=args.female_voice,
    )
    bow = work / "bow_silence.mp3"
    shared.make_silence(bow, BOW_SEC)
    parts = [bow, *speech_parts(sections, audio_work, weekly=weekly, alternate_voices=args.alternate_voices), bow]
    wav = work / "padded.wav"
    cmd = [shared.FFMPEG, "-y"]
    for part in parts:
        cmd += ["-i", str(part)]
    labels = "".join(f"[{i}:a]" for i in range(len(parts)))
    cmd += ["-filter_complex", f"{labels}concat=n={len(parts)}:v=0:a=1[a]", "-map", "[a]", str(wav)]
    subprocess.run(cmd, check=True, capture_output=True)
    audio_out = DATA / "audio" / f"{stem}-anime.mp3"
    audio_out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [shared.FFMPEG, "-y", "-i", str(wav), "-c:a", "libmp3lame", "-q:a", "2", str(audio_out)],
        check=True,
        capture_output=True,
    )
    total = shared.audio_duration(audio_out)
    if photos:
        start, _end, photo = photos[-1]
        photos[-1] = (start, total, photo)
    if headings:
        start, _end, heading = headings[-1]
        headings[-1] = (start, total, heading)
    print(f"[{stem}-anime] sections={len(sections)} cues={len(cues)} total={total:.2f}s")

    plates = load_plates()
    base = work / "base.mp4"
    render_base(plates, speakers, wav_rms(audio_out, work), total, base)
    out = DATA / "out" / f"{stem}-anime.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    compose_final(
        base,
        audio_out,
        photos,
        headings,
        title,
        cues,
        work,
        out,
        total,
        weekly=weekly,
    )
    still = photos[0][2] if photos else opening_still(stem, headings[0][2] if headings else "")
    write_thumbnail(
        stem,
        weekly=weekly,
        title=title,
        still=still,
        out=thumbnail_path_for(stem),
        themes=thumbnail_themes([sec.heading for sec in sections], weekly=weekly),
    )
    print(f"done: {out}")
    return out


def build_thumbnail_only(args: argparse.Namespace) -> Path:
    """Write the series thumbnail without encoding a new MP4."""
    prepare_plates(force=args.force_plates)
    script_path = resolve_script(args.kind, args.vol, args.script)
    stem = script_path.stem
    weekly = args.kind == "weekly" or stem.startswith("weekly")
    sections = shared.parse_script(script_path)
    heading = sections[0].heading
    still = opening_still(stem, heading)
    return write_thumbnail(
        stem,
        weekly=weekly,
        title=series_heading(args, stem, weekly),
        still=still,
        out=thumbnail_path_for(stem),
        themes=thumbnail_themes([sec.heading for sec in sections], weekly=weekly),
    )

def main() -> None:
    parser = argparse.ArgumentParser(description="Build anime newscast from reusable studio plates")
    parser.add_argument("--prepare", action="store_true", help="rebuild reusable plates only")
    parser.add_argument("--force-plates", action="store_true", help="rebuild plates even if sources are unchanged")
    parser.add_argument("--kind", choices=("weekly", "kouhou"), default="weekly")
    parser.add_argument("--vol", type=int)
    parser.add_argument("--script", type=Path)
    parser.add_argument(
        "--title",
        default="",
        help="override the title shown on the video title band and the thumbnail",
    )
    parser.add_argument(
        "--thumb-only",
        action="store_true",
        help="write the series thumbnail jpg without encoding a new MP4",
    )
    parser.add_argument("--force-tts", action="store_true")
    parser.add_argument(
        "--reuse-audio-stem",
        help="reuse section mp3s from data/video/work/<stem>/ when they already match",
    )
    parser.add_argument(
        "--alternate-voices",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--female-voice", default=shared.VOICE_FEMALE)
    args = parser.parse_args()
    if args.prepare:
        prepare_plates(force=True)
        return
    if args.thumb_only:
        build_thumbnail_only(args)
        return
    build_video(args)


if __name__ == "__main__":
    main()
