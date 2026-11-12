"""Generated cover images for the seeded listings (SVG, so the demo ships no binary assets)."""
from __future__ import annotations
from html import escape

# Plain two-stop gradients in the Pact logo's blues and violets (#466BF5, #716DF5, #849EF7, #A1A5FA, #AAA3F9).
GRADIENTS: tuple[tuple[str, str], ...] = (
    ("#466BF5", "#716DF5"), ("#3A5BE0", "#849EF7"), ("#716DF5", "#AAA3F9"), ("#2A3AA8", "#716DF5"),
    ("#466BF5", "#A1A5FA"), ("#5A4FD6", "#849EF7"),
)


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
    """A plain blue-to-violet gradient with the listing's category and title."""
    start, end = GRADIENTS[variant % len(GRADIENTS)]
    lines = _wrap(title)
    first_y = 250 - (len(lines) - 1) * 29
    text = "".join(
        f'<text x="56" y="{first_y + i * 58}" font-size="46" font-weight="700" fill="#fff">{escape(line)}</text>'
        for i, line in enumerate(lines))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500" width="800" height="500"
 font-family="Inter, 'Helvetica Neue', Arial, sans-serif">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{start}"/>
<stop offset="1" stop-color="{end}"/></linearGradient></defs>
<rect width="800" height="500" fill="url(#g)"/>
<text x="56" y="76" font-size="20" font-weight="600" fill="#fff" opacity="0.85" letter-spacing="2">{escape(label.upper())}</text>
{text}
</svg>'''.encode()
