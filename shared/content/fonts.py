"""
content/fonts.py — Chargement de police PIL partagé.

Source unique de la liste de polices bold candidates (Windows puis Linux/WSL),
utilisée par le rendu carousel, le pipeline reel et la clôture. Ne jamais
redéclarer cette liste dans un module de rendu (cf. CLAUDE.md, Sources uniques).
"""

import os

_FONT_CANDIDATES = [
    # Windows (C:\Windows\Fonts\)
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\calibrib.ttf",
    # Linux / WSL
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
]


def load_bold_font(size: int):
    """Retourne la première police bold disponible, sinon la police PIL par défaut."""
    from PIL import ImageFont
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()
