# generation/formats.py
"""Formats de génération — source unique de « quelle taille pour quelle destination ».

**Règle : le format d'une image générée est dicté par sa DESTINATION**, pas par le
job qui la produit.

  • `post_video` — l'image n'est qu'une étape vers un i2v et n'est **jamais publiée
    telle quelle** : elle est générée au format vidéo (9:16), sinon le modèle i2v
    la recadre au centre pour atteindre son propre ratio et en perd les bords.
  • `post_image` / `carousel_slide` — image publiée dans le fil : format d'image.
  • `reel_plan` — le plan est composé DANS le cadre 1080×1920 du reel, avec ses
    bandes dégradées : c'est bien le format d'image qu'il faut (le 3:4 est ce qui
    donne le cadre). L'écart avec le modèle i2v, quand un plan est animé, se règle
    par `pad_to_video_ratio` — pas en changeant le format du plan.

Ne jamais relire `IMAGE_WIDTH`/`VIDEO_WIDTH` directement dans un site de génération :
c'est ici que la règle vit. La config est relue à chaque appel (le worker garde ses
modules en cache — une valeur figée à l'import ne verrait jamais un changement d'UI).
"""
import os

from core.log_utils import make_logger
from core.pipeline_settings import load_config

_log = make_logger("GEN")

# Destination → famille de format. Une destination inconnue lève un KeyError :
# un nouveau type d'image doit déclarer explicitement où elle atterrit.
_DESTINATIONS = {
    "post_image":     "image",
    "post_video":     "video",
    "carousel_slide": "image",
    "reel_plan":      "image",
    # Reference figee du Studio Histoire (§5.22 H9). Format d'IMAGE, pas de video,
    # et ce n'est pas une approximation : `MiniMaxH3ReferenceToVideo` redimensionne
    # chaque reference en conservant son rapport, vers la surface en pixels de la
    # generation (mode `match`) ou vers 2048 px de petit cote (mode `max`) — jamais
    # d'agrandissement. Le rapport de la reference n'a donc aucun effet de cadrage
    # sur la video produite, contrairement a `post_video` ou l'image EST la premiere
    # frame. Ce qui compte est la surface : le format d'image la fournit deja.
    "studio_reference": "image",
    # Images d'un dataset LoRA et de son test : au format des images publiées, que
    # le LoRA apprend puis reproduit.
    "lora_dataset":     "image",
    "lora_test":        "image",
}


def size_for(destination: str) -> tuple[int, int]:
    """(largeur, hauteur) de génération pour cette destination."""
    conf = load_config()
    if _DESTINATIONS[destination] == "video":
        return int(conf.get("VIDEO_WIDTH", 960)), int(conf.get("VIDEO_HEIGHT", 1664))
    return int(conf.get("IMAGE_WIDTH", 1344)), int(conf.get("IMAGE_HEIGHT", 1792))


def compose_size(megapixels: float = 4.0, step: int = 32) -> tuple[int, int]:
    """(largeur, hauteur) d'une image composée par H3 : le RATIO vidéo (`size_for("post_video")`) à
    `megapixels` Mpx, côtés multiples de `step` (la grille du modèle). Les réglages VIDEO_* ne
    donnent que le ratio : H3 compose plus fin que la résolution du clip."""
    ratio = video_ratio()
    height = (megapixels * 1_000_000 / ratio) ** 0.5
    width = height * ratio
    return (max(step, int(round(width / step)) * step),
            max(step, int(round(height / step)) * step))


def ensure_neutral_start(path: str) -> str:
    """Image de départ d'un clip SANS première image (ref2v pur, `histoire.studio.first_frame`) : un aplat
    gris à la taille vidéo. Le workflow n'en tire que la TAILLE de la vidéo (`GetImageSize`) ; elle n'est pas
    une référence H3. Écrite une fois : un fichier déjà là est gardé. Rend `path`."""
    if os.path.isfile(path):
        return path
    from PIL import Image

    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size_for("post_video"), (128, 128, 128)).save(path)
    return path


def video_ratio() -> float:
    """Ratio largeur/hauteur attendu par les modèles vidéo (VIDEO_WIDTH/VIDEO_HEIGHT).

    Approximation assumée : la résolution réelle est celle du workflow ComfyUI, qui
    n'est pas lisible de façon fiable (LTX2 la divise par deux pour le latent puis
    la restaure par un upscaler ; wan22 la porte dans `WanImageToVideo` puis un
    `ImageScaleBy`). On ne la force donc PAS — on se contente du ratio, qui suffit :
    un écart de ratio ne coûte que sa propre valeur (0,5 % d'écart = 0,5 % rogné),
    là où l'écart 3:4 ↔ 9:16 d'aujourd'hui coûte 45 % (deux rognages perpendiculaires
    — mesuré : il ne restait que 55 % du plan).
    """
    w, h = size_for("post_video")
    return w / h


def pad_to_video_ratio(src_path: str, dst_path: str) -> str | None:
    """Allonge une image jusqu'au ratio vidéo en ajoutant des bandes floues.

    Le modèle i2v recadre son image d'entrée au centre pour atteindre son ratio
    (~9:16) : une image 3:4 y perd ~23 % de sa largeur. En ajoutant nous-mêmes les
    bandes manquantes, ce recadrage devient un no-op et l'image entière est animée.

    C'est réversible sans effort côté reel : au montage, `animate._video_frames_for`
    recadre déjà les frames en « cover » sur la zone photo, dont le ratio est celui
    des plans — il retire donc EXACTEMENT les bandes ajoutées ici. Le plan animé
    retrouve son cadrage d'origine, et le cadre du reel est inchangé.

    Le remplissage reprend le procédé de `fit_video_to_vertical` (fond de l'image en
    « cover » + flou) : une bande noire donnerait au modèle une frontière franche à
    animer.

    Retourne `dst_path`, ou `None` si l'image est déjà au moins aussi étroite que le
    ratio cible (rien à ajouter — le i2v ne rognera pas la largeur).
    """
    from PIL import Image, ImageFilter

    target = video_ratio()
    with Image.open(src_path) as im:
        img = im.convert("RGB")
        w, h = img.size

        if w / h <= target:
            _log("DBG", f"Rembourrage inutile ({w}×{h}, ratio {w / h:.3f} ≤ {target:.3f}).")
            return None

        new_h = int(round(w / target))
        pad_y = (new_h - h) // 2

        # Fond : l'image agrandie pour couvrir le canvas, puis floutée.
        scale = new_h / h
        bg = img.resize((max(w, int(round(w * scale))), new_h), Image.LANCZOS)
        bg = bg.crop(((bg.width - w) // 2, 0, (bg.width - w) // 2 + w, new_h))
        bg = bg.filter(ImageFilter.GaussianBlur(max(12, w // 36)))

        bg.paste(img, (0, pad_y))
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        bg.save(dst_path)

    _log("DBG", f"Rembourrage {w}×{h} → {w}×{new_h} (bandes de {pad_y}px) pour le i2v.")
    return dst_path
