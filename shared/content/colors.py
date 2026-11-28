"""
content/colors.py — Utilitaires de couleur partagés.
"""

import colorsys
import math


def hex_to_rgb(h: str) -> tuple:
    """Convertit une couleur hexadécimale (#RRGGBB) en tuple (R, G, B)."""
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def _hsv_to_hex(h: float, s: float, v: float) -> str:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return "#{:02X}{:02X}{:02X}".format(round(r * 255), round(g * 255), round(b * 255))


# Pixels retenus pour la teinte : assez saturés pour porter une couleur, ni noirs
# ni brûlés (un ciel blanc ou une ombre ne disent rien de la teinte de l'image).
_MIN_SAT, _MIN_VAL, _MAX_VAL = 0.25, 0.20, 0.97
_HUE_BINS = 36
# Sous cette part de « poids coloré », l'image est jugée sans couleur (N&B, gris) :
# l'appelant garde alors les couleurs du compte.
_MIN_COLORFUL = 0.03


def palette_from_image(path: str) -> tuple[str, str] | None:
    """Couple (couleur vive, couleur sombre) du cadre de reel, tiré de la teinte
    dominante de l'image. None si l'image n'a pas de couleur exploitable.

    Les deux couleurs ont une saturation et une luminosité BORNÉES, quelle que soit
    l'image : le texte blanc des sous-titres et du logo reste lisible sur le
    dégradé (une image pastel ne donne pas un cadre pastel). La couleur sombre est
    la 2ᵉ teinte de l'image si elle s'écarte assez de la 1ʳᵉ (orange → violet
    profond), sinon la même teinte décalée de ~18° ; toujours très assombrie.

    Poids = saturation² × luminosité : les couleurs franches d'une illustration
    l'emportent sur les tons chair et bois, peu saturés mais étendus.
    """
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((96, 96))
        raw = im.tobytes()            # getdata() est déprécié (Pillow 14)
    pixels = [raw[i:i + 3] for i in range(0, len(raw), 3)]
    if not pixels:
        return None

    bins = [0.0] * _HUE_BINS
    samples = []                      # (teinte, saturation, poids)
    for r, g, b in pixels:
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < _MIN_SAT or not (_MIN_VAL <= v <= _MAX_VAL):
            continue
        w = s * s * v
        bins[int(h * _HUE_BINS) % _HUE_BINS] += w
        samples.append((h, s, w))
    if sum(bins) < _MIN_COLORFUL * len(pixels):
        return None

    # Bin dominant lissé sur ses voisins (cercle chromatique : 0 et 35 se touchent),
    # puis moyenne CIRCULAIRE des teintes de cette zone — une moyenne linéaire de
    # rouges à 355° et 5° donnerait du cyan.
    smooth = [bins[i - 1] + bins[i] + bins[(i + 1) % _HUE_BINS] for i in range(_HUE_BINS)]

    def _zone_hue(center: int) -> tuple[float, float]:
        zone = {(center - 1) % _HUE_BINS, center, (center + 1) % _HUE_BINS}
        x = y = sat = wsum = 0.0
        for h, s, w in samples:
            if int(h * _HUE_BINS) % _HUE_BINS in zone:
                x += w * math.cos(2 * math.pi * h)
                y += w * math.sin(2 * math.pi * h)
                sat += w * s
                wsum += w
        return (math.atan2(y, x) / (2 * math.pi)) % 1.0, sat / wsum

    best = max(range(_HUE_BINS), key=smooth.__getitem__)
    hue, sat = _zone_hue(best)

    # 2ᵉ teinte : à plus de ~60° de la 1ʳᵉ et assez présente (≥ 25 % de son poids),
    # sinon le dégradé reste dans la teinte dominante.
    far = [i for i in range(_HUE_BINS)
           if min((i - best) % _HUE_BINS, (best - i) % _HUE_BINS) > _HUE_BINS // 6]
    second = max(far, key=smooth.__getitem__)
    hue2 = (_zone_hue(second)[0] if smooth[second] >= 0.25 * smooth[best]
            else hue + 0.05)

    sat = min(0.85, max(0.55, sat))
    return _hsv_to_hex(hue, sat, 0.85), _hsv_to_hex(hue2, 0.70, 0.25)


def _relative_luminance(rgb) -> float:
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(rgb_a, rgb_b) -> float:
    """Ratio de contraste WCAG 2.1 entre deux couleurs (1 à 21)."""
    hi, lo = sorted((_relative_luminance(rgb_a), _relative_luminance(rgb_b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def ensure_contrast(hex_color: str, bg_rgb, target: float = 4.5) -> str:
    """`hex_color` si son contraste avec `bg_rgb` atteint `target`, sinon la même
    teinte éclaircie (fond sombre) ou assombrie (fond clair) au plus près du seuil.

    Sur un fond moyen qu'aucune luminosité ne contraste assez, renvoie la
    meilleure atteinte — à l'appelant d'assombrir le fond (cf. carousel)."""
    rgb = hex_to_rgb(hex_color)
    if contrast_ratio(rgb, bg_rgb) >= target:
        return hex_color
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    step = 0.01 if _relative_luminance(bg_rgb) < 0.18 else -0.01
    best = rgb
    while 0.0 <= l + step <= 1.0:
        l += step
        cand = tuple(round(c * 255) for c in colorsys.hls_to_rgb(h, l, s))
        if contrast_ratio(cand, bg_rgb) > contrast_ratio(best, bg_rgb):
            best = cand
        if contrast_ratio(cand, bg_rgb) >= target:
            break
    return "#{:02X}{:02X}{:02X}".format(*best)
