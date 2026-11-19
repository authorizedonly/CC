"""Font loading with per-glyph fallback.

Two problems this solves:

1. **Latin-only webfonts.** Inter ships as a latin subset, so `->`, `~`, and the
   box-drawing characters used by the schedule have no glyph. Rendering them
   with Inter alone produces tofu boxes. We therefore resolve glyph coverage
   per character and fall back to DejaVu Sans for anything Inter lacks.

2. **Hierarchy.** Regular / Medium / SemiBold give a real weight ladder, so
   "Prev 3.1% -> Est 3.2%" reads as data while the event name reads as a title,
   instead of everything sitting at the same visual weight.

If the bundled Inter files are missing (e.g. a slim checkout), the loader
degrades to DejaVu and the renderer still works — it just looks plainer.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
FONT_DIR = REPO_ROOT / "assets" / "fonts"

SYSTEM_DIRS = [
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/TTF"),
    Path("/Library/Fonts"),
    Path("C:/Windows/Fonts"),
]

#: weight name -> candidate filenames, bundled first then system.
_WEIGHT_FILES = {
    "regular": ["Inter-Regular.woff2", "Inter-Regular.ttf"],
    "medium": ["Inter-Medium.woff2", "Inter-Medium.ttf"],
    "semibold": ["Inter-SemiBold.woff2", "Inter-SemiBold.ttf"],
    "bold": ["Inter-Bold.woff2", "Inter-SemiBold.woff2", "Inter-Medium.woff2"],
}

_SYSTEM_NAMES = {
    "regular": "DejaVuSans.ttf",
    "medium": "DejaVuSans.ttf",
    "semibold": "DejaVuSans-Bold.ttf",
    "bold": "DejaVuSans-Bold.ttf",
}

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_glyph_cache: dict[tuple[str, int, int], bool] = {}
_fallback_path: Path | None = None
_primary_available: bool | None = None


def _find_system(name: str) -> Path | None:
    for d in SYSTEM_DIRS:
        p = d / name
        if p.exists():
            return p
    return None


def fallback_path() -> Path:
    """The font used for glyphs Inter does not cover (arrows, geometrics)."""
    global _fallback_path
    if _fallback_path is None:
        _fallback_path = _find_system("DejaVuSans.ttf")
    if _fallback_path is None:  # pragma: no cover - no system fonts at all
        raise RuntimeError("No usable font found: install DejaVu Sans or add assets/fonts/")
    return _fallback_path


def _resolve(weight: str) -> Path:
    for name in _WEIGHT_FILES.get(weight, []):
        p = FONT_DIR / name
        if p.exists():
            return p
    system = _find_system(_SYSTEM_NAMES.get(weight, "DejaVuSans.ttf"))
    if system:
        return system
    return fallback_path()  # pragma: no cover


def primary_is_bundled() -> bool:
    """True when the packaged Inter files were found (not the system fallback)."""
    global _primary_available
    if _primary_available is None:
        _primary_available = any(
            (FONT_DIR / n).exists()
            for names in _WEIGHT_FILES.values() for n in names
        )
    return _primary_available


def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    """Cached font lookup. `weight` is regular | medium | semibold | bold."""
    key = (weight, size)
    if key in _font_cache:
        return _font_cache[key]
    path = _resolve(weight)
    try:
        ft = ImageFont.truetype(str(path), size)
    except OSError:  # pragma: no cover
        ft = ImageFont.truetype(str(fallback_path()), size)
    _font_cache[key] = ft
    return ft


_blank_cache: dict[tuple[str, int], bytes] = {}


def _blank_signature(fnt: ImageFont.FreeTypeFont, weight: str) -> bytes:
    """Rendered signature of .notdef at this exact font+size."""
    key = (weight, fnt.size)
    if key in _blank_cache:
        return _blank_cache[key]
    img = Image.new("L", (96, 96), 0)
    ImageDraw.Draw(img).text((8, 8), "\ue000", font=fnt, fill=255)
    sig = img.tobytes()
    _blank_cache[key] = sig
    return sig


def has_glyph(fnt: ImageFont.FreeTypeFont, ch: str, weight: str) -> bool:
    """True if `fnt` renders `ch` as something other than .notdef.

    The comparison must use the SAME font object and size for both the probe
    character and the .notdef reference — otherwise anti-aliasing differences
    make every character look present.
    """
    key = (weight, fnt.size, ord(ch))
    if key in _glyph_cache:
        return _glyph_cache[key]
    blank = _blank_signature(fnt, weight)
    img = Image.new("L", (96, 96), 0)
    ImageDraw.Draw(img).text((8, 8), ch, font=fnt, fill=255)
    result = img.tobytes() != blank
    _glyph_cache[key] = result
    return result


def _segment(text: str, weight: str, size: int = 24) -> list[tuple[str, bool]]:
    """Split text into (run, uses_primary) chunks by glyph availability."""
    primary = font(size, weight)
    runs: list[tuple[str, bool]] = []
    buf = ""
    cur: bool | None = None
    for ch in text:
        usable = has_glyph(primary, ch, weight) or ch.isspace()
        if cur is None or usable == cur:
            buf += ch
            cur = usable
        else:
            runs.append((buf, cur))
            buf, cur = ch, usable
    if buf:
        runs.append((buf, bool(cur)))
    return runs


def draw_text(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str,
              size: int, weight: str = "regular", fill=(240, 242, 244),
              anchor: str = "la") -> float:
    """Draw text with automatic glyph fallback. Returns the advance width.

    Every run is drawn against a shared BASELINE. Mixing Inter (latin subset)
    with DejaVu (for arrows/geometrics) only looks right if the baselines agree,
    so both go through anchor="ls" and the caller's top-left y is converted once
    using the primary font's ascent.
    """
    if not text:
        return 0.0

    runs = _segment(text, weight, size)
    fnt_p = font(size, weight)
    fnt_f = ImageFont.truetype(str(fallback_path()), size)

    widths = []
    for run, uses_primary in runs:
        f = fnt_p if uses_primary else fnt_f
        widths.append(draw.textlength(run, font=f))
    total = sum(widths)

    x, y = xy
    if anchor.startswith("r"):
        x -= total
    elif anchor.startswith("m") or anchor == "center":
        x -= total / 2

    baseline = y + fnt_p.getmetrics()[0]

    for (run, uses_primary), w in zip(runs, widths):
        f = fnt_p if uses_primary else fnt_f
        draw.text((x, baseline), run, font=f, fill=fill, anchor="ls")
        x += w
    return total


def measure(draw: ImageDraw.ImageDraw, text: str, size: int, weight: str = "regular") -> float:
    """Width of `text` as it will actually be drawn (fallback-aware)."""
    if not text:
        return 0.0
    runs = _segment(text, weight, size)
    total = 0.0
    for run, uses_primary in runs:
        f = font(size, weight) if uses_primary else ImageFont.truetype(str(fallback_path()), size)
        total += draw.textlength(run, font=f)
    return total

