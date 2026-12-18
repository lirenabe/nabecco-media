#!/usr/bin/env python3
"""Anime newscast: reusable studio plates, then per-video stills, captions, and audio."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import common as shared  # noqa: E402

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
# Site tokens (src/styles/tokens.css): sumi / kaki / paper / sumi-soft
COLOR_SUMI = (26, 24, 20, 236)  # #1a1814
COLOR_KAKI = (217, 119, 6, 242)  # #d97706
COLOR_KAKI_DEEP = (180, 83, 9, 255)  # #b45309
COLOR_PAPER = (247, 246, 244, 255)  # #f7f6f4
COLOR_ON_KAKI_SOFT = (255, 236, 210, 255)
HEADING_GAP_AFTER_LOGO = 24
HEADING_FADE_SEC = 0.35
HEADING_SLIDE_PX = 80  # pattern E: fade + short horizontal slide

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


def default_eyebrow(args: argparse.Namespace, stem: str, weekly: bool) -> str:
    if args.eyebrow:
        return args.eyebrow
    if not weekly:
        return ""
    vol = args.vol
    if vol is None and stem.startswith("weekly-vol"):
        try:
            vol = int(stem.removeprefix("weekly-vol"))
        except ValueError:
            vol = None
    return f"第{vol}号" if vol is not None else ""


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
    mon = monitor_box()
    pw, ph = mon[2] - mon[0], mon[3] - mon[1]
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if photo.is_file():
        with Image.open(photo) as src:
            fitted = shared.cover_fit(src.convert("RGB"), pw, ph)
    else:
        fitted = Image.new("RGB", (pw, ph), (16, 24, 32))
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=6, fill=255)
    overlay.paste(fitted, (mon[0], mon[1]), mask)
    overlay.save(path, "PNG")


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


def make_heading_png(heading: str, eyebrow: str, path: Path) -> None:
    """Kaki title band to the right of the logo (height matches logo)."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    mon = monitor_box()
    logo_h = logo_height()
    accent_w = 8
    pad_x = 20
    band_top = LOGO_XY[1]
    band_h = logo_h
    band_left = LOGO_XY[0] + LOGO_W + HEADING_GAP_AFTER_LOGO
    band_right = mon[0] - 28

    draw.rectangle(
        (band_left, band_top, band_right, band_top + band_h),
        fill=COLOR_KAKI,
    )
    draw.rectangle(
        (band_left, band_top, band_left + accent_w, band_top + band_h),
        fill=COLOR_KAKI_DEEP,
    )
    text_x = band_left + accent_w + pad_x
    font_head = ImageFont.truetype(shared.FONT, 30)
    font_eye = ImageFont.truetype(shared.FONT, 20)
    text_max = band_right - text_x - 20
    eye_gap = 18
    eye_w = int(font_eye.getlength(eyebrow)) + eye_gap if eyebrow else 0
    head_line = _fit_heading_line(
        heading, font_head, max(80, text_max - eye_w)
    )
    ascent, descent = font_head.getmetrics()
    text_y = band_top + (band_h - (ascent + descent)) // 2 - 2
    draw.text((text_x, text_y), head_line, fill=COLOR_PAPER, font=font_head)
    if eyebrow:
        hx = text_x + int(font_head.getlength(head_line)) + eye_gap
        eye_ascent, eye_descent = font_eye.getmetrics()
        eye_y = band_top + (band_h - (eye_ascent + eye_descent)) // 2
        draw.text((hx, eye_y), eyebrow, fill=COLOR_ON_KAKI_SOFT, font=font_eye)
    overlay.save(path, "PNG")


def compose_final(
    base: Path,
    audio: Path,
    photos: list[tuple[float, float, Path]],
    headings: list[tuple[float, float, str]],
    eyebrow: str,
    cues: list[tuple[float, float, str]],
    work: Path,
    out: Path,
    total: float,
) -> None:
    mon_dir = work / "monitors"
    head_dir = work / "headings"
    cap_dir = work / "caps"
    mon_dir.mkdir(parents=True, exist_ok=True)
    head_dir.mkdir(parents=True, exist_ok=True)
    cap_dir.mkdir(parents=True, exist_ok=True)
    for old in (
        list(mon_dir.glob("mon_*.png"))
        + list(head_dir.glob("head_*.png"))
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
        path = head_dir / f"head_{i:02d}.png"
        make_heading_png(heading, eyebrow, path)
        heading_paths.append(path)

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

    # Headings: fade + short slide (pattern E) at section boundaries.
    head_layers: list[tuple[str, str, str]] = []
    for i, (start, end, _heading) in enumerate(headings):
        span = max(
            0.05,
            (end - start) if i < len(headings) - 1 else max(0.05, total - start),
        )
        fade = min(HEADING_FADE_SEC, span / 3)
        slide = HEADING_SLIDE_PX
        is_last = i == len(headings) - 1
        faded = f"hf{i}"
        enter_end = start + fade
        if is_last:
            parts.append(
                f"[{input_i}:v]format=rgba,"
                f"fade=t=in:st={start:.3f}:d={fade:.3f}:alpha=1"
                f"[{faded}]"
            )
            xexpr = (
                f"if(lt(t\\,{enter_end:.3f})\\,"
                f"{slide}*(1-(t-{start:.3f})/{fade:.3f})\\,0)"
            )
            enable = f"gte(t\\,{start:.3f})"
        else:
            exit_end = end + fade
            parts.append(
                f"[{input_i}:v]format=rgba,"
                f"fade=t=in:st={start:.3f}:d={fade:.3f}:alpha=1,"
                f"fade=t=out:st={end:.3f}:d={fade:.3f}:alpha=1"
                f"[{faded}]"
            )
            xexpr = (
                f"if(lt(t\\,{enter_end:.3f})\\,"
                f"{slide}*(1-(t-{start:.3f})/{fade:.3f})\\,"
                f"if(lt(t\\,{end:.3f})\\,0\\,"
                f"if(lt(t\\,{exit_end:.3f})\\,"
                f"-{slide}*((t-{end:.3f})/{fade:.3f})\\,-{slide})))"
            )
            enable = f"gte(t\\,{start:.3f})*lt(t\\,{exit_end:.3f})"
        head_layers.append((faded, xexpr, enable))
        input_i += 1
    for i, (faded, xexpr, enable) in enumerate(head_layers):
        is_final = not use and i == len(head_layers) - 1
        nxt = "vout" if is_final else f"h{i}"
        parts.append(
            f"[{prev}][{faded}]overlay=x='{xexpr}':y=0:format=auto:enable='{enable}'[{nxt}]"
        )
        prev = nxt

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
    eyebrow = default_eyebrow(args, stem, weekly)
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
        base, audio_out, photos, headings, eyebrow, cues, work, out, total
    )
    print(f"done: {out}")
    return out

def main() -> None:
    parser = argparse.ArgumentParser(description="Build anime newscast from reusable studio plates")
    parser.add_argument("--prepare", action="store_true", help="rebuild reusable plates only")
    parser.add_argument("--force-plates", action="store_true", help="rebuild plates even if sources are unchanged")
    parser.add_argument("--kind", choices=("weekly", "kouhou"), default="weekly")
    parser.add_argument("--vol", type=int)
    parser.add_argument("--script", type=Path)
    parser.add_argument(
        "--eyebrow",
        default="",
        help="on-screen subtitle under heading (weekly default: 第N号)",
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
    build_video(args)


if __name__ == "__main__":
    main()
