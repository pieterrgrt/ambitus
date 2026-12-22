"""Maakt de PNG-iconen uit het SVG-icoon (nodig: rsvg-convert).

Draaien: python3 scripts/maak_iconen.py
De PNG's staan in git; alleen opnieuw draaien als het SVG-icoon verandert.
"""

import subprocess
from pathlib import Path

MAP = Path(__file__).resolve().parents[1] / "static"
SVG = (MAP / "icon.svg").read_text()


def variant(vol: bool, schaal: float) -> str:
    """vol: vierkant tot de rand (iOS en Android ronden zelf af); schaal: voor maskable."""
    svg = SVG.replace('rx="60"', 'rx="0"', 1) if vol else SVG
    if schaal != 1:
        maat = f"translate(128 128) scale({schaal}) translate(-128 -128)"
        svg = svg.replace('<g id="merk">', f'<g id="merk" transform="{maat}">', 1)
    return svg


for naam, maat, vol, schaal in [
    ("icon-180.png", 180, True, 1),
    ("icon-512.png", 512, False, 1),
]:
    opdracht = ["rsvg-convert", "-w", str(maat), "-h", str(maat), "-o", str(MAP / naam)]
    subprocess.run(opdracht, input=variant(vol, schaal).encode(), check=True)
    print("gemaakt:", naam)
