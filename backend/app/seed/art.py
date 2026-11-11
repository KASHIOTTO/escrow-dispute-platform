"""Generated cover images for the seeded listings (SVG, so the demo ships no binary assets)."""
from __future__ import annotations
from html import escape

# Two-colour gradients per category, drawn from the Pact logo's blue-violet family plus warmer accents.
PALETTES: dict[str, tuple[str, str]] = {
    "graphics-design": ("#466BF5", "#A1A5FA"), "programming-tech": ("#1F2A5C", "#466BF5"),
    "digital-marketing": ("#F0764A", "#F5B546"), "video-animation": ("#716DF5", "#E66BC6"),
    "writing-translation": ("#1E8E7E", "#7BD3A8"), "music-audio": ("#8A46F5", "#466BF5"),
    "business": ("#2F3B66", "#849EF7"), "finance": ("#127A5B", "#46B5F5"),
    "ai-services": ("#3A2D8F", "#AAA3F9"), "data": ("#0F6E9C", "#6BD0E6"),
    "photography": ("#C2477E", "#F5A46B"), "consulting": ("#4A5578", "#A1A5FA"),
}


def _wrap(text: str, width: int = 20, max_lines: int = 4) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return lines


def cover_svg(title: str, category_slug: str, label: str, variant: int = 0) -> bytes:
    start, end = PALETTES.get(category_slug, ("#466BF5", "#A1A5FA"))
    lines = _wrap(title)
    first_y = 250 - (len(lines) - 1) * 29
    text = "".join(
        f'<text x="56" y="{first_y + i * 58}" font-size="46" font-weight="700" fill="#fff">{escape(line)}</text>'
        for i, line in enumerate(lines))
    # A few translucent shapes whose placement varies per listing, so a results page does not look stamped.
    cx, cy, r = 610 + (variant * 37) % 120, 120 + (variant * 53) % 160, 150 + (variant * 29) % 70
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500" width="800" height="500"
 font-family="Inter, 'Helvetica Neue', Arial, sans-serif">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{start}"/>
<stop offset="1" stop-color="{end}"/></linearGradient></defs>
<rect width="800" height="500" fill="url(#g)"/>
<circle cx="{cx}" cy="{cy}" r="{r}" fill="#fff" opacity="0.10"/>
<circle cx="{cx + 90}" cy="{cy + 210}" r="{r // 2}" fill="#fff" opacity="0.12"/>
<rect x="{480 + (variant * 41) % 90}" y="{330 - (variant * 17) % 60}" width="230" height="230" rx="36"
 fill="#000" opacity="0.08" transform="rotate({12 + variant * 7 % 30} 600 400)"/>
<text x="56" y="76" font-size="20" font-weight="600" fill="#fff" opacity="0.85" letter-spacing="2">{escape(label.upper())}</text>
{text}
<text x="56" y="452" font-size="20" font-weight="600" fill="#fff" opacity="0.8">pact · demo listing</text>
</svg>'''.encode()
