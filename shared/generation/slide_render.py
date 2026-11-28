"""Rendu PIL d'une slide de carrousel : recadrage, gradient, texte (emoji couleur), navigation, logo.

Module du paquet commun (`core/shared_package`) : PIL, `content.fonts`, `content.emoji` et
`content.colors` seulement — ni compte, ni story JSON, ni file de jobs. Extrait de
`generation/carousel/service.py` (qui ré-exporte ces noms, appelants et tests ne changent pas) ;
le lecteur public (Local AI Maker) appelle les mêmes fonctions que le programme :

- `render_slide(raw_image_path, output_path, text, image_w, image_h, font_size, font_color_hex,
  gradient_alpha, logo_path, nav)` : la slide finale (JPEG) ;
- `render_slide_layers(...)` : la slide en deux couches (image seule + calque PIL) pour l'animer.

Les arguments (texte, taille, couleurs, logo, navigation) sont ceux que `carousel/service` lit dans
le story JSON et les réglages du compte ; le lecteur les tire du fichier exporté.
"""
import os
from typing import Optional

from content.colors import hex_to_rgb as _hex_to_rgb
from core.file_lock import replace_file_with_retry
from core.log_utils import make_logger

_log = make_logger("GEN")

def _atomic_save_jpeg(img, output_path: str, quality: int = 92) -> None:
    """Écrit un JPEG en tmp puis le remplace de façon atomique.

    PIL save() écrit en place : le serveur de médias (video_server) peut lire le
    fichier en cours d'écriture et servir un JPEG tronqué (moitié d'image noire
    dans l'aperçu Valider)."""
    tmp = output_path + ".tmp"
    img.save(tmp, "JPEG", quality=quality)
    replace_file_with_retry(tmp, output_path, label="render carousel slide")


# ── Constantes layout ────────────────────────────────────────────────────────
MARGIN           = 60   # marge horizontale du texte
PADDING_V        = 100  # padding vertical entre texte et bas de l'image (évite collision avec les dots de navigation dans le preview)
LINE_SPACING     = 1.15 # interligne
FONT_SIZE_MIN    = 36
FONT_SIZE_STEP   = 4
TEXT_AREA_RATIO  = 0.55  # le bloc texte ne doit pas dépasser 55% de la hauteur
LOGO_SIZE_RATIO  = 0.10  # logo = 10% de IMAGE_W
LOGO_MARGIN      = 40    # marge top-right pour le logo
GRADIENT_LEAD_IN = 140   # px de gradient au-dessus du bloc texte (assombrir la 1ère ligne)

# Navigation (compte scraping) : une barre par slide en bas, la barre du slide
# courant à la couleur du cadre des reels du compte, et une flèche « suivant » à
# droite au-dessus des barres. Le texte remonte d'autant — à la même hauteur sur
# tous les slides, même le dernier qui n'a pas de flèche.
NAV_BOTTOM      = 48   # bas des barres → bas de l'image
NAV_BAR_H       = 8
NAV_BAR_GAP     = 12
NAV_ARROW       = 88   # côté du badge de la flèche
NAV_ARROW_GAP   = 28   # badge → barres
NAV_TEXT_GAP    = 24   # texte → badge
NAV_IDLE_RGBA   = (255, 255, 255, 90)
NAV_CONTRAST    = 4.5  # ratio WCAG visé par la barre active face au fond mesuré


from content.fonts import load_bold_font as _load_pil_font


def _text_width(text: str, draw, font, pilmoji=None) -> int:
    """Mesure la largeur d'une ligne, en tenant compte des emojis si pilmoji est fourni."""
    if pilmoji is not None:
        w, _h = pilmoji.getsize(text, font=font)
        return w
    bb = draw.textbbox((0, 0), text, font=font)
    return bb[2] - bb[0]


def _measure_text_block(draw, lines, font, line_spacing: float, pilmoji=None) -> tuple:
    """Retourne (max_line_width, total_height) pour les lignes données."""
    if not lines:
        return (0, 0)
    bbox_first = draw.textbbox((0, 0), "Ay", font=font)
    line_height = (bbox_first[3] - bbox_first[1])
    line_height_with_spacing = int(line_height * line_spacing)
    max_w = 0
    for line in lines:
        max_w = max(max_w, _text_width(line, draw, font, pilmoji))
    total_h = line_height_with_spacing * len(lines) - (line_height_with_spacing - line_height)
    return (max_w, total_h)


def _wrap_to_width(text: str, draw, font, max_width_px: int, pilmoji=None) -> list:
    """Wrap word-by-word jusqu'à max_width_px. Préserve les '\\n' du texte source
    (chaque ligne source devient au minimum une ligne dans le résultat).
    Si pilmoji est fourni, la mesure prend en compte la vraie largeur des emojis."""
    lines = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")  # ligne vide → saut visuel
            continue
        words = paragraph.split()
        cur = ""
        for w in words:
            candidate = (cur + " " + w).strip()
            if _text_width(candidate, draw, font, pilmoji) <= max_width_px or not cur:
                cur = candidate
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


def _text_max_width(image_w: int, image_h: int) -> int:
    """Largeur maximale du texte d'un slide. Instagram publie une Story en
    zoomant le slide pour remplir le 9:16 et coupe les côtés (C11) : le texte
    reste dans la largeur visible une fois ce recadrage fait, marges comprises."""
    visible_w = min(image_w, int(image_h * 9 / 16))
    return visible_w - 2 * MARGIN


def _paste_bottom_gradient(img, height: int, alpha: int) -> None:
    """Assombrit le bas de l'image sur `height` px (ease-out-cubique vers `alpha`)."""
    from PIL import Image
    import numpy as np
    ts     = np.linspace(0, 1, height, dtype=np.float32)
    eased  = 1 - (1 - ts) ** 3
    arr    = np.zeros((height, img.width, 4), dtype=np.uint8)
    arr[:, :, 3] = (alpha * eased).astype(np.uint8)[:, np.newaxis]   # RGB reste 0
    overlay = Image.fromarray(arr, "RGBA")
    img.paste(overlay, (0, img.height - height), overlay)


def _nav_layout(image_w: int, image_h: int, count: int, index: int) -> dict:
    """Géométrie de la navigation d'un slide : `bars` (une boîte par slide),
    `arrow` (boîte du badge, None sur le dernier slide), `text_bottom` (bas du
    bloc texte, identique sur tous les slides)."""
    bar_y1 = image_h - NAV_BOTTOM
    bar_y0 = bar_y1 - NAV_BAR_H
    avail = image_w - 2 * MARGIN
    bar_w = (avail - NAV_BAR_GAP * (count - 1)) / count
    bars = [(round(MARGIN + i * (bar_w + NAV_BAR_GAP)), bar_y0,
             round(MARGIN + i * (bar_w + NAV_BAR_GAP) + bar_w), bar_y1)
            for i in range(count)]
    bars[-1] = (bars[-1][0], bar_y0, image_w - MARGIN, bar_y1)
    arrow_y1 = bar_y0 - NAV_ARROW_GAP
    arrow_y0 = arrow_y1 - NAV_ARROW
    arrow = (None if index >= count - 1 else
             (image_w - MARGIN - NAV_ARROW, arrow_y0, image_w - MARGIN, arrow_y1))
    return {"bars": bars, "arrow": arrow, "text_bottom": arrow_y0 - NAV_TEXT_GAP}


def _draw_nav(img, nav: tuple, bg: Optional[tuple] = None) -> tuple:
    """Dessine barres + flèche. `nav` = (index, count, color1, color2) : color1 =
    couleur du cadre (barre active), le badge reprend le dégradé du cadre.

    color1 est ajustée (même teinte, plus claire ou plus sombre) jusqu'à
    NAV_CONTRAST face au fond réel de la zone de navigation — mesuré sur `img`,
    ou `bg` imposé (calque d'un slide animé, rendu sur un fond uni). Retourne le
    fond retenu."""
    from PIL import Image, ImageDraw
    import numpy as np
    from content.colors import ensure_contrast

    index, count, color1, color2 = nav
    lay = _nav_layout(img.width, img.height, count, index)
    zone_top = lay["text_bottom"] + NAV_TEXT_GAP
    if bg is None:
        bg = img.crop((0, zone_top, img.width, img.height)).resize((1, 1), Image.BOX).getpixel((0, 0))
    c1, c2 = _hex_to_rgb(ensure_contrast(color1, bg[:3], NAV_CONTRAST)), _hex_to_rgb(color2)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for i, box in enumerate(lay["bars"]):
        d.rounded_rectangle(box, radius=NAV_BAR_H // 2,
                            fill=(*c1, 255) if i == index else NAV_IDLE_RGBA)
    img.paste(overlay, (0, 0), overlay)

    if lay["arrow"]:
        x0, y0, x1, y1 = lay["arrow"]
        size = x1 - x0
        # Dégradé horizontal color1 → color2, comme le cadre des reels.
        t = np.linspace(0, 1, size, dtype=np.float32)[np.newaxis, :, np.newaxis]
        grad = (np.array(c1, np.float32) * (1 - t) + np.array(c2, np.float32) * t)
        badge = Image.fromarray(np.repeat(grad, size, axis=0).astype(np.uint8), "RGB")
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1),
                                               radius=size // 4, fill=255)
        img.paste(badge, (x0, y0), mask)
        # Flèche blanche : hampe + pointe.
        d = ImageDraw.Draw(img)
        cy, w = y0 + size // 2, max(6, size // 10)
        left, right = x0 + size * 0.26, x0 + size * 0.74
        head = size * 0.22
        d.line([(left, cy), (right - w / 2, cy)], fill=(255, 255, 255), width=w)
        d.line([(right - head, cy - head), (right, cy), (right - head, cy + head)],
               fill=(255, 255, 255), width=w, joint="curve")
    return bg


def _cover_resized(raw_image_path: str, image_w: int, image_h: int):
    """Image raw recadrée au centre et redimensionnée pour couvrir (W, H)."""
    from PIL import Image

    img = Image.open(raw_image_path).convert("RGB")
    src_w, src_h = img.size
    scale = max(image_w / src_w, image_h / src_h)
    new_w, new_h = int(src_w * scale), int(src_h * scale)
    img = img.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - image_w) // 2
    top  = (new_h - image_h) // 2
    return img.crop((left, top, left + image_w, top + image_h))


def render_slide(
    raw_image_path: str,
    output_path: str,
    text: str,
    image_w: int,
    image_h: int,
    font_size: int,
    font_color_hex: str,
    gradient_alpha: int,
    logo_path: Optional[str],
    nav: Optional[tuple] = None,
) -> bool:
    """Rendu PIL d'un slide : crop+resize, gradient, texte (emojis Twemoji couleur),
    navigation (`nav`, cf. `_draw_nav`), logo. Save JPEG."""
    if not os.path.exists(raw_image_path):
        _log("FAIL", f"Raw slide introuvable : {raw_image_path}")
        return False

    # 1. Load + cover-resize to (W, H)
    img = _cover_resized(raw_image_path, image_w, image_h)
    _draw_overlay(img, text, font_size, font_color_hex, gradient_alpha, logo_path, nav,
                  label=os.path.basename(output_path))

    # 6. Save JPEG (atomique — le serveur de médias peut lire pendant l'écriture)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    _atomic_save_jpeg(img.convert("RGB"), output_path)
    return True


def _draw_overlay(img, text: str, font_size: int, font_color_hex: str,
                  gradient_alpha: int, logo_path: Optional[str],
                  nav: Optional[tuple] = None, nav_bg: Optional[tuple] = None,
                  label: str = "slide") -> Optional[tuple]:
    """Dessine sur `img` (RGB, en place) tout ce que PIL pose sur un slide : gradient,
    texte, navigation, logo. Retourne le fond retenu pour la navigation (None sans)."""
    from PIL import Image, ImageDraw
    from pilmoji import Pilmoji
    from content import emoji as _emoji

    image_w, image_h = img.size
    used_bg = None
    if text and text.strip():
        draw = ImageDraw.Draw(img, "RGBA")
        # Rendu emoji couleur (Twemoji) — cache disque partagé, cf. content/emoji.py
        emoji_src = _emoji.new_source()
        pilmoji = Pilmoji(img, source=emoji_src)

        # 2. Font + wrap + adaptation (utilise pilmoji pour des mesures correctes avec emojis)
        max_text_width = _text_max_width(image_w, image_h)
        cur_font_size = font_size
        while True:
            font = _load_pil_font(cur_font_size)
            lines = _wrap_to_width(text, draw, font, max_text_width, pilmoji=pilmoji)
            _block_w, block_h = _measure_text_block(draw, lines, font, LINE_SPACING, pilmoji=pilmoji)
            if block_h <= image_h * TEXT_AREA_RATIO or cur_font_size <= FONT_SIZE_MIN:
                break
            cur_font_size -= FONT_SIZE_STEP

        # 3. Gradient bas : commence GRADIENT_LEAD_IN px au-dessus du bloc texte ;
        #    courbe ease-out-cubique pour assombrir davantage dès la 1ère ligne.
        # La navigation remonte le texte : le gradient remonte d'autant.
        text_bottom = (_nav_layout(image_w, image_h, nav[1], nav[0])["text_bottom"]
                       if nav else image_h - PADDING_V)
        gradient_h = block_h + PADDING_V + (image_h - text_bottom) + GRADIENT_LEAD_IN
        _paste_bottom_gradient(img, min(gradient_h, image_h), gradient_alpha)

        # 4. Texte — rendu via pilmoji (emojis Twemoji en couleur)
        text_color = _hex_to_rgb(font_color_hex)
        bbox_h = draw.textbbox((0, 0), "Ay", font=font)
        line_h = (bbox_h[3] - bbox_h[1])
        line_h_step = int(line_h * LINE_SPACING)
        text_block_top_y = text_bottom - block_h

        # Détection liste : au moins 2 lignes (non vides) commencent par • ou →
        # → alignement à gauche commun (bloc centré horizontalement mais lignes alignées)
        bullet_count = sum(1 for l in lines if l.lstrip().startswith(("•", "→")))
        is_list = bullet_count >= 2
        if is_list:
            max_line_w = max(
                (_text_width(l, draw, font, pilmoji=pilmoji) for l in lines if l.strip()),
                default=0,
            )
            list_x = (image_w - max_line_w) // 2

        for idx, line in enumerate(lines):
            if is_list:
                x = list_x
            else:
                line_w = _text_width(line, draw, font, pilmoji=pilmoji)
                x = (image_w - line_w) // 2
            y = text_block_top_y + idx * line_h_step
            pilmoji.text((x, y), line, fill=text_color, font=font)

        pilmoji.close()
        # Avant d'écrire le JPEG : un emoji non résolu aurait été dessiné en carré
        # vide par la police, sans rien signaler. Mieux vaut un job relançable.
        _emoji.check(emoji_src, label)

    if nav:
        if not (text and text.strip()):
            # Sans texte, pas de gradient : la navigation aurait le fond brut de
            # l'image, qu'aucune couleur ne contraste s'il est moyen.
            _paste_bottom_gradient(img, image_h - _nav_layout(image_w, image_h, nav[1], nav[0])["text_bottom"]
                                   + GRADIENT_LEAD_IN, gradient_alpha)
        used_bg = _draw_nav(img, nav, nav_bg)

    # 5. Logo top-right
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo_target_w = int(image_w * LOGO_SIZE_RATIO)
            ratio = logo_target_w / logo.size[0]
            logo_target_h = int(logo.size[1] * ratio)
            logo = logo.resize((logo_target_w, logo_target_h), Image.LANCZOS)
            img.paste(logo, (image_w - logo_target_w - LOGO_MARGIN, LOGO_MARGIN), logo)
        except Exception as e:
            _log("WARN", f"Logo carousel non chargé ({logo_path}) : {e}")
    return used_bg


def render_slide_layers(raw_image_path: str, clean_path: str, overlay_path: str,
                        text: str, image_w: int, image_h: int, font_size: int,
                        font_color_hex: str, gradient_alpha: int,
                        logo_path: Optional[str], nav: Optional[tuple] = None) -> bool:
    """Le slide en deux couches, pour l'animer (§5.10 C16bis) : `clean_path` (JPEG),
    l'image seule, cadrée comme le slide ; `overlay_path` (PNG RGBA), exactement ce
    que PIL pose dessus (gradient, texte, navigation, logo).

    Le calque est extrait de deux rendus, sur fond noir et sur fond blanc :
    alpha = 1 − (blanc − noir), couleur = noir / alpha. Le même `_draw_overlay` que le
    slide fixe, donc rien à maintenir en double ; la navigation garde le contraste
    mesuré sur la vraie image. Retourne False si le calque est vide (rien à reposer)."""
    from PIL import Image
    import numpy as np

    clean = _cover_resized(raw_image_path, image_w, image_h)
    os.makedirs(os.path.dirname(clean_path) or ".", exist_ok=True)
    _atomic_save_jpeg(clean, clean_path)

    args = (text, font_size, font_color_hex, gradient_alpha, logo_path, nav)
    nav_bg = _draw_overlay(clean.copy(), *args, label=os.path.basename(clean_path))
    black = Image.new("RGB", clean.size, (0, 0, 0))
    white = Image.new("RGB", clean.size, (255, 255, 255))
    _draw_overlay(black, *args, nav_bg=nav_bg, label=os.path.basename(clean_path))
    _draw_overlay(white, *args, nav_bg=nav_bg, label=os.path.basename(clean_path))

    b = np.asarray(black, np.float32)
    w = np.asarray(white, np.float32)
    alpha = np.clip(1.0 - (w - b).mean(axis=2) / 255.0, 0.0, 1.0)
    if alpha.max() <= 0:
        return False
    color = np.where(alpha[..., None] > 0, b / np.maximum(alpha[..., None], 1e-6), 0)
    rgba = np.dstack([np.clip(color, 0, 255), alpha * 255.0]).round().astype(np.uint8)
    Image.fromarray(rgba, "RGBA").save(overlay_path, "PNG")
    return True


# Nom historique (appelants et tests du programme).
_render_slide_pil = render_slide
