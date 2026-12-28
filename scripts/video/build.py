#!/usr/bin/env python3
"""Build a basic news video and thumbnail from a narration script."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import common as shared  # noqa: E402
import identity  # noqa: E402

DATA = shared.DATA
W, H = shared.VIDEO_W, shared.VIDEO_H
TW, TH = shared.THUMB_W, shared.THUMB_H
BACKGROUND = (32, 32, 32)
FOREGROUND = (255, 255, 255)
MAX_THEMES = 3


def video_title(stem: str, kind: str, override: str) -> str:
    if override:
        return override
    vol = identity.weekly_vol_from_stem(stem)
    if vol is not None:
        return identity.weekly_title(vol)
    if kind == "kouhou" or stem.startswith("kouhou-"):
        return identity.kouhou_title(stem)
    raise SystemExit(f"Cannot derive a title from {stem!r}; pass --title.")


def section_stills(stem: str, sections: list[shared.Section]) -> list[Path | None]:
    """Stills are optional. When a map exists, every heading needs a file."""
    mapping = shared.load_still_map(stem)
    if mapping is None:
        return [None] * len(sections)
    names = shared.require_still_files(stem, [sec.heading for sec in sections], mapping)
    return [DATA / "stills" / name for name in names]


def fit_text(text: str, size: int, max_w: int, min_size: int) -> tuple[str, ImageFont.FreeTypeFont]:
    font = ImageFont.truetype(shared.FONT, size)
    while size > min_size and font.getlength(text) > max_w:
        size -= 2
        font = ImageFont.truetype(shared.FONT, size)
    if font.getlength(text) <= max_w:
        return text, font
    while text and font.getlength(text + "…") > max_w:
        text = text[:-1]
    return text + "…", font


def paste_still(canvas: Image.Image, still: Path, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    with Image.open(still) as im:
        canvas.paste(shared.cover_fit(im.convert("RGB"), x1 - x0, y1 - y0), (x0, y0))


def make_frame(title: str, heading: str, still: Path | None, path: Path) -> None:
    canvas = Image.new("RGB", (W, H), BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    text, font = fit_text(title, 40, W - 120, 28)
    draw.text((60, 40), text, fill=FOREGROUND, font=font)
    text, font = fit_text(heading, 48, W - 120, 32)
    draw.text((60, 110), text, fill=FOREGROUND, font=font)
    if still is not None:
        paste_still(canvas, still, (480, 200, 1440, 740))
    canvas.save(path, "PNG")


def write_thumbnail(title: str, themes: list[str], still: Path | None, out: Path) -> Path:
    canvas = Image.new("RGB", (TW, TH), BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    text, font = fit_text(title, 180, TW - 320, 110)
    draw.text((160, 160), text, fill=FOREGROUND, font=font)
    theme_w = TW - 320
    if still is not None:
        box = (TW - 160 - 1600, 700, TW - 160, 1600)
        paste_still(canvas, still, box)
        theme_w = box[0] - 160 - 120
    y = 700
    for theme in themes[:MAX_THEMES]:
        text, font = fit_text(theme, 110, theme_w, 72)
        draw.text((160, y), text, fill=FOREGROUND, font=font)
        y += 200
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, "JPEG", quality=90, optimize=True)
    print(f"thumbnail: {out}")
    return out


def ensure_audio(sections: list[shared.Section], work: Path, force_tts: bool) -> list[Path]:
    paths = [work / f"sec_{i:02d}.mp3" for i in range(len(sections))]
    if not force_tts and all(path.is_file() for path in paths):
        print(f"reuse audio {work}")
        return paths
    api_key = shared.load_api_key()
    readings = shared.load_tts_readings()
    for sec, path in zip(sections, paths):
        if force_tts or not path.is_file():
            print(f"tts {path.name}")
            shared.synthesize(sec.speak_text, api_key, path, readings=readings)
    return paths


def concat_audio(parts: list[Path], out: Path) -> None:
    cmd = [shared.FFMPEG, "-y"]
    for part in parts:
        cmd += ["-i", str(part)]
    labels = "".join(f"[{i}:a]" for i in range(len(parts)))
    cmd += ["-filter_complex", f"{labels}concat=n={len(parts)}:v=0:a=1[a]", "-map", "[a]", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)


def compose(
    frames: list[tuple[float, Path]],
    cues: list[tuple[float, float, Path]],
    audio: Path,
    work: Path,
    out: Path,
) -> None:
    listing = work / "frames.txt"
    lines = [f"file '{path.resolve()}'\nduration {dur:.3f}" for dur, path in frames]
    lines.append(f"file '{frames[-1][1].resolve()}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cmd = [shared.FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(audio)]
    parts = [f"[0:v]fps={shared.FPS}[base]"]
    prev = "base"
    for i, (start, end, path) in enumerate(cues):
        cmd += ["-i", str(path)]
        nxt = f"c{i}"
        enable = f"between(t\\,{start:.3f}\\,{end:.3f})"
        parts.append(f"[{prev}][{i + 2}:v]overlay=0:0:enable='{enable}'[{nxt}]")
        prev = nxt
    cmd += [
        "-filter_complex", ";".join(parts),
        "-map", f"[{prev}]",
        "-map", "1:a",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "veryfast",
        "-crf", "18",
        *shared.AUDIO_OUT_ARGS,
        "-t", f"{shared.audio_duration(audio):.3f}",
        "-movflags", "+faststart",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg compose failed:\n{proc.stderr[-2000:]}")


def build_video(args: argparse.Namespace) -> Path:
    script_path = shared.resolve_script(args.kind, args.vol, args.script)
    stem = script_path.stem
    title = video_title(stem, args.kind, args.title)
    sections = shared.parse_script(script_path)
    stills = section_stills(stem, sections)
    themes = [sec.heading for sec in sections][:MAX_THEMES]
    thumb = DATA / "out" / f"{stem}.jpg"
    if args.thumb_only:
        return write_thumbnail(title, themes, stills[0], thumb)

    work = DATA / "work" / f"{stem}-basic"
    work.mkdir(parents=True, exist_ok=True)
    speech = ensure_audio(sections, work, args.force_tts)
    silence = work / "silence.mp3"
    if not silence.is_file():
        shared.make_silence(silence, shared.GAP_SEC)

    parts: list[Path] = []
    frames: list[tuple[float, Path]] = []
    cues: list[tuple[float, float, Path]] = []
    t = 0.0
    for i, (sec, still, mp3) in enumerate(zip(sections, stills, speech)):
        dur = shared.audio_duration(mp3)
        for start, end, text in shared.cues_for_section(sec.speak_text, t, dur):
            cap = work / f"cap_{len(cues):03d}.png"
            shared.make_caption_png(text, cap)
            cues.append((start, end, cap))
        parts.append(mp3)
        span = dur
        if i < len(sections) - 1:
            parts.append(silence)
            span += shared.GAP_SEC
        frame = work / f"frame_{i:02d}.png"
        make_frame(title, sec.heading, still, frame)
        frames.append((span, frame))
        t += span

    audio = work / "audio.wav"
    concat_audio(parts, audio)
    out = DATA / "out" / f"{stem}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    compose(frames, cues, audio, work, out)
    write_thumbnail(title, themes, stills[0], thumb)
    print(f"done: {out}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a basic news video and thumbnail")
    parser.add_argument("--kind", choices=("weekly", "kouhou"), default="weekly")
    parser.add_argument("--vol", type=int)
    parser.add_argument("--script", type=Path)
    parser.add_argument("--title", default="", help="override the title on the video and thumbnail")
    parser.add_argument("--thumb-only", action="store_true", help="write the thumbnail only")
    parser.add_argument("--force-tts", action="store_true")
    build_video(parser.parse_args())


if __name__ == "__main__":
    main()
