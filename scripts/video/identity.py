#!/usr/bin/env python3
"""Series identity for weekly vs kouhou news videos (titles and colors)."""

from __future__ import annotations

from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parents[1]

# Site tokens (src/styles/tokens.css): kaki = weekly, seri = kouhou
COLOR_KAKI = (217, 119, 6, 242)  # #d97706
COLOR_KAKI_DEEP = (180, 83, 9, 255)  # #b45309
COLOR_SERI = (63, 107, 74, 242)  # #3f6b4a
COLOR_SERI_DEEP = (42, 74, 51, 255)
COLOR_PAPER = (247, 246, 244, 255)  # #f7f6f4
COLOR_SUMI = (26, 24, 20, 236)  # #1a1814


def load_municipality_names() -> dict[str, str]:
    """id → display name from sources/municipalities.yaml (no PyYAML)."""
    path = REPO / "sources" / "municipalities.yaml"
    if not path.is_file():
        return {}
    names: dict[str, str] = {}
    current_id: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- id:"):
            current_id = stripped.split(":", 1)[1].strip().strip('"').strip("'")
        elif current_id and stripped.startswith("name:"):
            names[current_id] = stripped.split(":", 1)[1].strip().strip('"').strip("'")
            current_id = None
    return names


def parse_kouhou_stem(stem: str) -> tuple[str, int, int] | None:
    """kouhou-<muniId>-YYYY-MM → (muniId, year, month)."""
    if not stem.startswith("kouhou-"):
        return None
    rest = stem[len("kouhou-") :]
    parts = rest.rsplit("-", 2)
    if len(parts) != 3:
        return None
    muni_id, year_s, month_s = parts
    if not (year_s.isdigit() and month_s.isdigit() and len(year_s) == 4 and len(month_s) == 2):
        return None
    year, month = int(year_s), int(month_s)
    if not (1 <= month <= 12):
        return None
    return muni_id, year, month


def municipality_name(muni_id: str) -> str:
    name = load_municipality_names().get(muni_id)
    if not name:
        raise SystemExit(
            f"Unknown municipality id {muni_id!r}. "
            "Check sources/municipalities.yaml."
        )
    return name


def weekly_vol_from_stem(stem: str) -> int | None:
    if not stem.startswith("weekly-vol"):
        return None
    vol_s = stem[len("weekly-vol") :]
    if not vol_s.isdigit():
        return None
    return int(vol_s)


def weekly_title(vol: int) -> str:
    return f"週刊なべっこニュース 第{vol}号"


def kouhou_title(stem: str) -> str:
    parsed = parse_kouhou_stem(stem)
    if not parsed:
        raise SystemExit(
            f"Cannot derive kouhou title from stem {stem!r}. "
            "Expected kouhou-<muniId>-YYYY-MM, or pass --title."
        )
    muni_id, year, month = parsed
    return f"{municipality_name(muni_id)} 広報 {year}年{month}月号｜なべっこニュース"


def thumbnail_heading(stem: str, *, weekly: bool) -> str:
    """On-screen title for the thumbnail and the video title band."""
    if weekly:
        vol = weekly_vol_from_stem(stem)
        if vol is None:
            raise SystemExit(f"Cannot derive weekly thumbnail heading from stem {stem!r}.")
        return f"週刊なべっこニュース　第{vol}号"
    parsed = parse_kouhou_stem(stem)
    if not parsed:
        raise SystemExit(
            f"Cannot derive kouhou thumbnail heading from stem {stem!r}. "
            "Expected kouhou-<muniId>-YYYY-MM."
        )
    muni_id, _year, month = parsed
    return f"{municipality_name(muni_id)}の広報　{month}月号"


def band_colors(weekly: bool) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Return (band, accent) colors."""
    if weekly:
        return COLOR_KAKI, COLOR_KAKI_DEEP
    return COLOR_SERI, COLOR_SERI_DEEP


def band_rgb(weekly: bool) -> tuple[int, int, int]:
    color, _deep = band_colors(weekly)
    return color[0], color[1], color[2]
