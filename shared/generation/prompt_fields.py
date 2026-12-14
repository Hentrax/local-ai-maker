"""
generation/prompt_fields.py — Registre déclaratif des champs générés par le LLM
en une seule passe (CLAUDE.md §5.2, templates GEN v2).

AJOUTER UN CHAMP = une entrée dans FIELD_SPECS → il apparaît automatiquement dans
le schéma structured output (prompt_builder.build_story_schema), dans le prompt
agrégé (prompt_builder.build_prompt) ET dans l'éditeur de template (rendu par
itération). Même pattern que reel/anim_config.PARAM_SPECS. Ne jamais coder un champ
en dur ailleurs.

Module LÉGER : aucun import streamlit — importable par le worker.

Sémantique (décision 12/07/2026) :
  - L'instruction par champ du template est un COMPLÉMENT optionnel ("" légitime).
  - Le prompt agrégé émet le NOM du champ (`json_key`, ex : "video_prompt") + l'instruction.
    Le nom suffit à indiquer au LLM ce qu'est le champ : pas de description verbeuse.
    Instruction vide = le LLM décide à partir du prompt principal (CONTENT).
  - L'activation d'un champ n'est JAMAIS stockée : elle est dérivée de l'état du
    template (`enabled_field_keys`) — anti-pattern C5 "toggle stocké jamais vérifié".
"""
import re
from dataclasses import dataclass, field


# Formats de publication (= `content_type` du template et du story JSON).
CONTENT_TYPES = ("story", "video", "carousel", "reel")

# Cardinalité des formats à plans multiples (slides de carousel, segments de reel).
# SOURCE UNIQUE, appliquée à DEUX endroits : dans le JSON Schema (donc dans la
# grammaire GBNF de llama.cpp → le modèle ne PEUT physiquement pas dépasser) et à
# la validation post-parsing. Sans la borne côté grammaire, un tableau non borné
# autorise une génération infinie.
MIN_ITEMS, MAX_ITEMS = 2, 10

# Le 10 ci-dessus est une limite DURE de l'API Instagram Carousel (10 items max
# par publication) — il ne se négocie pas. Un reel n'a pas cette contrainte : il
# n'est borné que par sa durée. Mesuré le 31/07/2026 sur 18 reels réels, un
# segment dure 7,1 s en moyenne, donc 14 segments ≈ 100 s, sous la limite
# Instagram Reels.
#
# En pratique la borne ne mord jamais : les mêmes 18 reels comptent 3 à 6
# segments. Ce n'est pas le plafond qui limite le découpage, c'est le LLM qui
# s'auto-limite — la borne n'est qu'un garde-fou contre une génération qui
# s'emballe (elle est imposée par la grammaire GBNF, pas seulement validée).
_MAX_ITEMS_BY_TYPE = {"reel": 14}


def max_items_for(content_type: str) -> int:
    """Plafond d'items pour un format. Défaut = contrainte Instagram Carousel."""
    return _MAX_ITEMS_BY_TYPE.get(content_type, MAX_ITEMS)


@dataclass(frozen=True)
class FieldSpec:
    key:         str   # identifiant interne ("story" | "image" | "video" | "music")
    json_key:    str   # clé dans le structured output en mode story classique
    label:       str   # libellé UI (sans emoji — l'icône est séparée)
    icon:        str   # emoji aligné sur JOB_TYPES.icon / charte médias (UX §7)
    always_on:   bool  # story/image = toujours actifs
    # Formats dans lesquels le champ EXISTE. Un champ absent du format courant n'est
    # ni au schéma, ni au prompt, ni à l'éditeur.
    formats:     tuple = CONTENT_TYPES
    help:        str = ""  # help UI de la zone d'instructions
    # Libellé UI par format : un champ ne porte pas les mêmes clés JSON selon le
    # format (story → "caption"+"slides[].text" en carousel, "segments[].text"+
    # "outro" en reel). Même raison d'être que `default_by_format` — un ternaire
    # dans l'éditeur ne couvrait que le carousel, et le reel annonçait « texte du
    # post » pour un champ qui pilote les segments (cf. §6 RD4).
    label_by_format: dict = field(default_factory=dict)
    # Instruction par défaut si le template n'en fournit pas. Vide pour story/image/video
    # en mode classique (le nom du champ suffit) ; non vide pour music.
    default_instruction: str = ""
    # Défauts spécifiques par format : la structure produite diffère radicalement
    # (post simple vs caption+slides vs segments+outro). Un dict plutôt qu'un
    # attribut par format — sinon chaque format ajoute un champ ET une branche.
    default_by_format: dict = field(default_factory=dict)


# Prompt musique générique (ancien music_prompt_template.txt, adapté à la passe unique :
# le LLM a déjà tout le contexte, plus besoin de {{image_prompt}}). Éditable par template.
# Ordre et format : guide officiel Stable Audio 3 (genre, instruments et rythme, BPM, ambiance,
# arrangement et production ; phrases séparées par des virgules, ni chevrons ni exemple).
# SOURCE UNIQUE de l'instruction musique : utilisée par la passe GEN v2 ET par le job
# music_prompt (dérivation post-hoc depuis image_prompt) — cf. generate_music_prompt.
DEFAULT_MUSIC_INSTRUCTION = (
    "Write a music prompt in English, on one line, as descriptive comma-separated phrases "
    "in this order: the genre (the most precise subgenre possible), the main instruments "
    "and the rhythm, the tempo in BPM, the mood and energy (precise emotional terms), the "
    "arrangement and the production. Each element is chosen from this post. "
    "An instrumental piece."
)

# Heure de publication choisie par le LLM (mode Histoire) : l'heure de la journée
# où la scène est censée se passer, lue à la mise en file par
# `publishing/scheduling.next_scheduled_time`. Le motif est imposé par la grammaire
# GBNF (le modèle ne peut pas écrire « 8h30 » ou « evening ») ET revalidé au
# moissonnage — un champ invalide retombe sur le délai du compte.
PUBLISH_TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
DEFAULT_PUBLISH_TIME_INSTRUCTION = (
    "The time of day this post goes online, \"HH:MM\" on a 24-hour clock. Pick the "
    "moment the post shows: a breakfast in the morning, a lunch around noon, a sunset "
    "in the evening, a night out late at night."
)

# Défauts carousel (généralisés depuis ia_actus/GEN_2) — trois consignes, une par
# champ du schéma : la légende (`story`), le texte de chaque slide (`slide_text`, actif
# SEULEMENT si le texte est superposé aux slides) et le prompt image de chaque slide.
DEFAULT_STORY_INSTRUCTION_CAROUSEL = (
    "Produis « caption » (la légende sous le carousel).\n"
    "Caption : première phrase = accroche forte (emoji + sujet nommé), résumé complet "
    "et autonome (compréhensible sans les slides), sauts de ligne entre accroche / corps "
    "/ source / hashtags, UNE SEULE ligne pour les sources et jamais une ligne par "
    "média : « Source : NomDuSite » s'il n'y en a qu'un, sinon « Sources : Site A · "
    "Site B · Site C » sur la MÊME ligne, en citant TOUS les médias fournis — puis "
    "5-10 hashtags pertinents."
)
DEFAULT_SLIDE_TEXT_INSTRUCTION_CAROUSEL = (
    "Produis le « text » de chaque slide (2 à 10 slides).\n"
    "Slides : 1 idée forte par slide, texte affiché EN BAS de l'image, 1-3 phrases "
    "courtes et percutantes, emojis pour ponctuer, listes possibles avec « • » ou « → ». "
    "Slide 1 = accroche la plus forte nommant le sujet ; slides suivants = faits/chiffres ; "
    "dernier slide = conclusion ou ouverture. Texte cohérent avec l'image du même slide."
)
# Avec texte superposé : le cadrage laisse la place du texte. Sans texte, aucun mot sur
# le texte d'une slide — ni dans le schéma, ni dans les consignes.
DEFAULT_IMAGE_INSTRUCTION_CAROUSEL = (
    "Prompt image (en anglais) de chaque slide, cohérent avec le « text » du même slide. "
    "Cadrage crucial : sujet dans le tiers SUPÉRIEUR du cadre, tiers inférieur vide ou "
    "flou (le texte s'y superpose avec un fondu sombre). Décris la scène, jamais de texte "
    "dans l'image. Composition verticale."
)
DEFAULT_IMAGE_INSTRUCTION_CAROUSEL_PLAIN = (
    "Prompt image (en anglais) de chaque slide (2 à 10 slides). Décris la scène, jamais "
    "de texte dans l'image. Composition verticale."
)

# Défauts format reel multi-segments (§5.7 R9) : la story produit une suite de
# segments (texte LU à voix haute + image associée), l'`outro` — non lu — porte les
# sources et les hashtags. Aucune consigne de longueur ni de nombre : le LLM tranche du
# découpage, seule la cardinalité est validée en aval (`max_items_for`).
DEFAULT_STORY_INSTRUCTION_REEL = (
    "Produis une suite de « segments ».\n"
    "Chaque segment porte un « text » qui sera LU À VOIX HAUTE : phrases fluides et "
    "prononçables, aucun hashtag, aucune URL, pas de liste à puces. Les emojis sont "
    "permis (ils sont retirés de la voix mais enrichissent la légende). "
    "Le premier segment est l'accroche : il nomme le sujet et donne envie de rester. "
    "Les segments s'enchaînent comme un récit continu, sans redite ni reformulation. "
    "Un segment = une idée = un plan à l'image : découpe où le récit le demande."
)
DEFAULT_OUTRO_INSTRUCTION_REEL = (
    "UNE SEULE ligne pour les sources, jamais une ligne par média. Un seul "
    "média fourni → « Source : Nom du média ». Plusieurs → « Sources : Média A · Média B "
    "· Média C », tous sur la MÊME ligne, séparés par « · », en citant TOUS les médias "
    "fournis (noms lisibles, jamais les URL). Puis DEUX "
    "retours à la ligne, puis les hashtags. Rien d'autre. "
    "Il n'est PAS lu à voix haute — il complète la légende du post."
)
DEFAULT_IMAGE_INSTRUCTION_REEL = (
    "Prompt image (en anglais) de chaque segment, illustrant le « text » du même "
    "segment. Composition VERTICALE plein cadre, jamais de texte dans l'image. "
    "Assure une COHÉRENCE VISUELLE d'un segment à l'autre — même style, même "
    "traitement lumineux, mêmes personnages et mêmes décors quand ils reviennent : "
    "ce sont les plans successifs d'une seule et même vidéo."
)

# Mode « première + dernière image » du format Vidéo (`video_keyframes`). Les deux
# images sont générées SÉPARÉMENT, chacune d'après son prompt, par le générateur
# d'images du template : elles peuvent n'avoir rien à voir (un paysage vide, puis un
# portrait au bout du travelling). Seul le texte les relie — et MiniMax le chemin.
# « chain » : N arrêts, N+1 images — chaque scène après la première DÉMARRE sur la
# dernière image de la précédente (le même fichier), d'où des clips qui s'enchaînent.
# « last » : dernière image SEULE (H3 L2VA, une scène) — l'image du post (`image_XXX.png`) n'est plus
# le départ de la vidéo mais son arrivée, le modèle invente le début ; pas de champ `last_frame`.
VIDEO_KEYFRAMES = ("first", "first_last", "chain", "last")
# Marqueur du `LoadImage` relié à `last_frame` dans les workflows vidéo `*_flf`.
# Ici et non dans `generation/video` : l'éditeur de template le lit aussi.
LAST_IMAGE_PLACEHOLDER = "LAST_IMAGE_PLACEHOLDER"
# Marqueur du `LoadAudio` relié à `ref_audios.ref_audio_0` dans un workflow ref2v :
# entrée FACULTATIVE (le Studio lance le même workflow sans audio), câblée par le
# clip musical sur la tranche de chanson du plan (§5.2bis G13).
INPUT_AUDIO_PLACEHOLDER = "INPUT_AUDIO_PLACEHOLDER"
# Marqueur du `LoadVideo` relié (par `GetVideoComponents`) à `ref_videos.ref_video_0` du
# workflow ref2v « replace » (page Trend, banc 🎭 Remplacement) : entrée OBLIGATOIRE de ce workflow.
INPUT_VIDEO_PLACEHOLDER = "INPUT_VIDEO_PLACEHOLDER"
DEFAULT_LAST_FRAME_INSTRUCTION = (
    "Image prompt in English for the LAST frame of this scene's video, generated "
    "separately from the first: describe the whole photograph as it looks at the end "
    "of the video. Whatever it shares with the first image is described again in full."
)


def video_keyframes_of(tpl: dict) -> str:
    """Mode d'images-clés d'un template ou d'un job — "first" par défaut."""
    mode = tpl.get("video_keyframes") or "first"
    return mode if mode in VIDEO_KEYFRAMES else "first"


def uses_last_frame(tpl: dict) -> bool:
    """Le template, le job ou le story JSON fait générer une dernière image par scène."""
    return video_keyframes_of(tpl) in ("first_last", "chain")


def is_last_only(tpl: dict | None) -> bool:
    """Mode « dernière image seule » : l'image du post est l'ARRIVÉE de la vidéo (une scène)."""
    return video_keyframes_of(tpl or {}) == "last"


def scenes_use_last_frame(story: dict) -> bool:
    """Une publication Vidéo a-t-elle des scènes à dernière image ? Lu sur ses scènes
    (`last_image_prompt`, comme la cascade et la reprise) : le story JSON n'écrit
    `video_keyframes` qu'en mode chaîne. Décide du dossier de ses workflows vidéo."""
    return any((scene.get("last_image_prompt") or "").strip()
               for scene in (story.get("scenes") or []) if isinstance(scene, dict))


def story_video_mode(story: dict) -> str:
    """Mode d'images-clés d'une publication Vidéo, relu de son story JSON : "last" (marqué
    `video_keyframes`), "first_last" (scènes à dernière image, chaîne comprise) ou "first". Décide du
    dossier de ses workflows vidéo (`models.registry.workflows.video_workflows_for`)."""
    if story.get("video_keyframes") == "last":
        return "last"
    return "first_last" if scenes_use_last_frame(story) else "first"


def is_chain(tpl: dict) -> bool:
    """Mode chaîne : chaque scène après la première démarre sur l'arrêt précédent."""
    return video_keyframes_of(tpl) == "chain"


# Structure d'une vidéo telle que l'éditeur la propose : UN choix, là où le template
# stocke deux réglages (`video_keyframes`, `video_scene_count`) dont toutes les
# combinaisons n'ont pas de sens. Dérivée, jamais stockée.
VIDEO_STRUCTURES = ("single", "first_last", "last", "chain", "scenes", "music")


def _scene_count(value, low: int = 1) -> int:
    try:
        return max(low, min(10, int(value or low)))
    except (TypeError, ValueError):
        return low


def video_structure_of(tpl: dict) -> str:
    """Structure d'un template vidéo, relue de ses réglages stockés — le clip
    musical se reconnaît à ses réglages `music_clip` (§5.2bis G13)."""
    from generation.music_clip_settings import is_music_clip
    if is_music_clip(tpl):
        return "music"
    if is_chain(tpl):
        return "chain"
    if _scene_count(tpl.get("video_scene_count")) > 1:
        return "scenes"
    if is_last_only(tpl):
        return "last"
    return "first_last" if uses_last_frame(tpl) else "single"


def loop_allowed(tpl: dict) -> bool:
    """La boucle sans couture a-t-elle un sens pour cette structure ? (§5.20 VL5bis)

    Des scènes indépendantes sont montées en coupes franches : les fondre ou les
    passer en ping-pong changerait le montage. Une image → clip et une chaîne
    bouclent. Un clip musical non plus : sa durée est celle de l'extrait."""
    return video_structure_of(tpl) not in ("scenes", "music")


def carousel_anim_model(tpl: dict | None) -> str:
    """Modèle vidéo qui anime la première slide d'un carousel, "" si l'option est
    éteinte (§5.10 C18). Lu dans la copie du template que porte le job story
    (`meta_prompt`) : génération, scraping et reprise la portent tous."""
    tpl = tpl or {}
    if content_type_of(tpl) != "carousel" or not tpl.get("carousel_animate_first"):
        return ""
    return (tpl.get("video_model") or "").strip()


def carousel_anim_settings(tpl: dict | None) -> dict:
    """Champs de job de l'animation de la première slide — {} si l'option est
    éteinte : workflow vidéo et boucle sans couture (§5.10 C18, §5.20)."""
    model = carousel_anim_model(tpl)
    if not model:
        return {}
    return {
        "carousel_anim_model":    model,
        "video_loop":             (tpl.get("video_loop") or "").strip(),
        "video_loop_crossfade_s": float(tpl.get("video_loop_crossfade_s") or 0.5),
    }


def inject_image_prompt(tpl: dict | None) -> bool:
    """Le prompt de l'image est-il ajouté au prompt vidéo d'une animation d'image ?
    Coche `video_inject_image_prompt` du template, ABSENTE = oui (les templates
    et publications écrits avant elle l'ont donc activée). Jamais en mode « dernière image seule »
    (`video_keyframes = "last"`) : le prompt de l'image décrit l'ARRIVÉE, devant le prompt vidéo il
    ferait commencer H3 au plan final."""
    if is_last_only(tpl):
        return False
    return bool((tpl or {}).get("video_inject_image_prompt", True))


_MUSIC_LINE = re.compile(r"(?mi)^[ \t]*non_diegetic_music[ \t]*:.*(?:\n|$)")


def minimax_music(tpl: dict | None) -> bool:
    """La bande son est la musique de MiniMax H3 (option du menu Musique, `minimax_music`) : aucune
    musique générée à part, la vidéo porte la sienne."""
    return bool((tpl or {}).get("minimax_music"))


def with_music_line(prompt: str | None, family: str, music_text: str = "") -> str:
    """Prompt vidéo dont la ligne `non_diegetic_music:` est écrite par le code, jamais par le LLM :
    celle qu'il aurait écrite est retirée ; un workflow de la famille MiniMax H3 reçoit
    `non_diegetic_music: <music_text>` (l'instruction du modèle de musique MiniMax H3, quand le template
    choisit sa musique), sinon `non_diegetic_music: N/A` ; un autre modèle n'en reçoit aucune."""
    base = _MUSIC_LINE.sub("", prompt or "").rstrip()
    if family != "minimax_h3" or not base:
        return base
    return base + "\nnon_diegetic_music: " + (" ".join((music_text or "").split()) or "N/A")


_PHOTO_PREFIX = re.compile(
    r"^\s*(?:(?:this is )?an? )(?:photorealistic )?photograph(?: taken on a phone)?\s*[.\-–—:]+\s*",
    re.IGNORECASE)


def animation_prompt(image_prompt: str | None, video_prompt: str | None) -> str:
    """Prompt d'une animation d'image : « <image sans préfixe photo>\\n\\n<vidéo> ».

    Le préfixe statique de photo (« A PHOTOREALISTIC PHOTOGRAPH. », « THIS IS A
    PHOTOGRAPH. ») est retiré : en tête d'un prompt vidéo il fait inventer des
    photographies dans la scène à MiniMax H3. Un des deux seul s'il manque l'autre,
    "" s'ils manquent tous les deux."""
    image = _PHOTO_PREFIX.sub("", (image_prompt or "").strip(), count=1).strip()
    video = (video_prompt or "").strip()
    return "\n\n".join(part for part in (image, video) if part)


def keyframes_from_structure(structure: str, count=1, scenes_last: bool = False) -> tuple[str, int]:
    """(`video_keyframes`, `video_scene_count`) d'une structure choisie dans l'éditeur.

    `count` : arrêts d'une chaîne ou scènes indépendantes (2 à 10) ; `scenes_last` :
    une dernière image pour chaque scène indépendante."""
    if structure == "chain":
        return "chain", _scene_count(count, 2)
    if structure == "scenes":
        return ("first_last" if scenes_last else "first"), _scene_count(count, 2)
    if structure == "last":
        return "last", 1
    if structure == "music":
        # Un plan par tranche de l'extrait (`music_clip.plan_count`), un seul suffit.
        return "first", _scene_count(count, 1)
    return ("first_last" if structure == "first_last" else "first"), 1


# Sujet d'une publication : qui, fait quoi, où — rangé avec la publication et relu
# par les suivantes (option `gen_recent_posts`), jamais publié. Écrit par toute
# publication du mode génération, option cochée ou non (`write_subject`).
#
# La consigne se compose LIGNE PAR LIGNE (éditeur : section 🧭 Historique) :
# `<ligne 1> · <ligne 2> · ….` + « Not published. » — chevrons, séparateur et suffixe
# sont écrits par le code (`subject_text`), jamais saisis. Le champ stocké reste une
# chaîne : `subject_rows` la redécoupe. Une consigne en phrase libre d'avant ce
# format (« This post in a few words: … It is not published. ») ne se découpe pas :
# elle revient en UNE ligne, telle quelle, et `is_legacy_subject` la signale.
SUBJECT_SEPARATOR = " · "
SUBJECT_SUFFIX = "Not published."
DEFAULT_SUBJECT_INSTRUCTION = f"<who> · <doing what> · <where>. {SUBJECT_SUFFIX}"

def recent_posts_enabled(tpl: dict | None) -> bool:
    """Le rédacteur voit-il les publications récentes du template ? (option `gen_recent_posts`)

    SOURCE UNIQUE de lecture, cascade ET aperçu. Un template SANS textes à trous la lit telle quelle.
    Un template à textes à trous (`field_texts`) ne la stocke plus : l'historique est fait des sujets,
    et le sujet y est dérivé des trous marqués `subject` (`generation/holes`) — l'option vaut donc
    « au moins un trou `subject` de la publication » (un trou par slide / scène ne compte pas : il ne
    peut pas être le sujet)."""
    tpl = tpl or {}
    texts = tpl.get("field_texts")
    if isinstance(texts, dict) and texts:
        return any(isinstance(h, dict) and h.get("subject") and h.get("per") != "item"
                   for h in tpl.get("holes") or [])
    return bool(tpl.get("gen_recent_posts"))


_SUBJECT_ROW = re.compile(r"<([^<>]*)>")
_SUBJECT_TAIL = re.compile(r"\.?\s*not published\.?\s*$", re.IGNORECASE)
_SUBJECT_GLUE = re.compile(r"[\s.·\-–—]*")


def _parse_subject(text: str):
    """Lignes d'une consigne au format canonique ; None si elle est en phrase libre."""
    body = _SUBJECT_TAIL.sub("", (text or "").strip()).strip()
    if not body:
        return []
    rows = _SUBJECT_ROW.findall(body)
    if rows and _SUBJECT_GLUE.fullmatch(_SUBJECT_ROW.sub("", body)):
        return [r.strip() for r in rows if r.strip()]
    return None


def subject_rows(text: str) -> list[str]:
    """Les lignes de la consigne du sujet. Accepte les séparateurs « · », « - » et
    « — » entre `<…>`, retire les chevrons et le suffixe. Phrase libre : UNE ligne, le
    texte entier (`is_legacy_subject` la signale)."""
    parsed = _parse_subject(text)
    if parsed is None:
        return [text.strip()]
    return parsed


def is_legacy_subject(text: str) -> bool:
    """La consigne est une phrase libre que `subject_rows` ne sait pas découper."""
    return bool((text or "").strip()) and _parse_subject(text) is None


def subject_text(rows) -> str:
    """Consigne du sujet composée de ses lignes — `<a> · <b>. Not published.`. Aucune
    ligne non vide : `DEFAULT_SUBJECT_INSTRUCTION`."""
    cleaned = [r.strip().lstrip("<").rstrip(">").strip() for r in rows or []]
    cleaned = [r for r in cleaned if r]
    if not cleaned:
        return DEFAULT_SUBJECT_INSTRUCTION
    return SUBJECT_SEPARATOR.join(f"<{r}>" for r in cleaned) + f". {SUBJECT_SUFFIX}"


def subject_instruction(rows, original: str = "") -> str:
    """Chaîne à stocker pour les lignes de l'éditeur. Une consigne en phrase libre
    laissée telle quelle (une seule ligne, la sienne) n'est pas réécrite en silence."""
    cleaned = [r.strip() for r in rows or [] if r and r.strip()]
    if original and is_legacy_subject(original) and cleaned == [original.strip()]:
        return original.strip()
    return subject_text(cleaned)


FIELD_SPECS: list[FieldSpec] = [
    FieldSpec(
        key="story", json_key="story", label="Texte du post", icon="📝",
        always_on=True,
        help="Consignes de ton, de structure ou de longueur pour le texte du post. "
             "Vide : le LLM s'appuie sur le prompt principal.",
        default_by_format={"carousel": DEFAULT_STORY_INSTRUCTION_CAROUSEL,
                           "reel":     DEFAULT_STORY_INSTRUCTION_REEL},
        label_by_format={"carousel": "légende",
                         "reel":     "textes lus (segments)"},
    ),
    FieldSpec(
        # Texte affiché sur chaque slide : n'existe que si le carousel superpose du
        # texte (`carousel_text_overlay`). Sinon la slide n'a que son image_prompt.
        key="slide_text", json_key="slides[].text", label="Texte des slides",
        icon="📝", always_on=False, formats=("carousel",),
        help="Consignes pour le texte affiché sur chaque slide. Vide : la consigne "
             "par défaut.",
        default_instruction=DEFAULT_SLIDE_TEXT_INSTRUCTION_CAROUSEL,
    ),
    FieldSpec(
        key="image", json_key="image_prompt", label="Prompt image", icon="🎨",
        always_on=True,
        help="Consigne pour le LLM, qui rédige le prompt de l'image : ce qu'elle montre, "
             "comment elle est photographiée et éclairée. Vide : le LLM décide.",
        default_by_format={"carousel": DEFAULT_IMAGE_INSTRUCTION_CAROUSEL,
                           "carousel_plain": DEFAULT_IMAGE_INSTRUCTION_CAROUSEL_PLAIN,
                           "reel":     DEFAULT_IMAGE_INSTRUCTION_REEL},
        label_by_format={"carousel": "prompt image des slides",
                         "reel":     "prompt image de chaque plan"},
    ),
    FieldSpec(
        # Légende du reel : sources et hashtags, jamais lue à voix haute. Séparée du
        # texte lu des segments (`story`), qui est une autre consigne.
        key="outro", json_key="outro", label="Outro (sources et hashtags)",
        icon="🔗", always_on=True, formats=("reel",),
        help="Consignes pour l'outro, non lu à voix haute : sources et hashtags. "
             "Vide : la consigne par défaut.",
        default_instruction=DEFAULT_OUTRO_INSTRUCTION_REEL,
    ),
    FieldSpec(
        # Mode « première + dernière image » (`video_keyframes`). Placé entre l'image
        # et la vidéo : la grammaire fait écrire les propriétés dans l'ordre, le
        # modèle décide donc de l'arrivée AVANT d'écrire le chemin qui y mène.
        key="last_frame", json_key="last_image_prompt", label="Dernière image",
        icon="🏁", always_on=False, formats=("video",),
        help="Consigne pour le LLM, qui rédige le prompt de la dernière image de chaque "
             "vidéo, générée à part par le même modèle image. Vide : la consigne par "
             "défaut (la photo telle qu'elle est à la fin de la vidéo).",
        default_instruction=DEFAULT_LAST_FRAME_INSTRUCTION,
    ),
    FieldSpec(
        # Propre au format Vidéo, qui porte un prompt vidéo par scène. Carousel et
        # reel animent leurs plans en postprod ; une publication Image n'a pas de vidéo.
        key="video", json_key="video_prompt", label="Prompt vidéo", icon="🎬",
        always_on=True, formats=("video",),
        help="Consignes de mouvement/caméra pour la vidéo (ex : « fais-la marcher vers "
             "la caméra »). Vide : le LLM décide.",
    ),
    FieldSpec(
        key="music", json_key="music_prompt", label="Prompt musique", icon="🎵",
        always_on=False,
        help="Consignes de genre/ambiance pour la musique (format court, anglais, "
             "instrumental). Vide : le prompt générique par défaut est utilisé.",
        default_instruction=DEFAULT_MUSIC_INSTRUCTION,
    ),
    FieldSpec(
        # Option des comptes Histoire (`gen_publish_time`) : l'éditeur ne la
        # propose que dans ce mode, mais le champ lui-même vaut pour tout format.
        key="publish_time", json_key="publish_time", label="Heure de publication",
        icon="🕒", always_on=False,
        help="Consignes pour l'heure choisie. Vide : l'heure cohérente avec le "
             "moment montré.",
        default_instruction=DEFAULT_PUBLISH_TIME_INSTRUCTION,
    ),
    FieldSpec(
        # Jamais publié, relu par `generation/recent_posts` pour montrer au rédacteur
        # ce que le compte a déjà sorti (option `gen_recent_posts`).
        key="subject", json_key="subject", label="Sujet (publications récentes)",
        icon="🧭", always_on=False,
        help="Résumé court rangé avec la publication, montré aux générations suivantes.",
        default_instruction=DEFAULT_SUBJECT_INSTRUCTION,
    ),
]


def spec_for(key: str) -> FieldSpec:
    """Retourne le FieldSpec d'une clé (lève StopIteration si inconnue)."""
    return next(s for s in FIELD_SPECS if s.key == key)


# pub_format (sélecteur d'UI) → content_type canonique. Table unique : elle était
# recopiée à l'identique dans ui/tabs/templates.py et ui/tabs/generate.py, aux deux
# extrémités du même aller-retour écriture/lecture d'un template.
PUB_FORMAT_TO_CONTENT_TYPE = {"video": "video", "carousel": "carousel", "reel": "reel"}


def content_type_from_pub_format(pub_format: str) -> str:
    """Format d'UI (image/video/reel/carousel) → content_type canonique."""
    return PUB_FORMAT_TO_CONTENT_TYPE.get(pub_format, "story")


def is_photo(d: dict) -> bool:
    """True si ce template / job / story JSON produit un post à partir d'une PHOTO
    fournie (mode photo, §5.23) — SEUL point de dérivation, comme `content_type_of`.

    Trois clés selon l'étage, jamais recopiées ailleurs :
      - `photo_mode` : dérivé du mode du compte par l'UI (jamais stocké dans le
        template — l'activation d'un champ ne se stocke pas, anti-pattern C5) ;
      - `photo_path`  : la photo transportée par le job story ;
      - `photo_source`: la photo enregistrée dans le story JSON (post déjà produit).
    """
    return bool(d.get("photo_mode") or d.get("photo_path") or d.get("photo_source"))


def pub_format_options(current_mode: str) -> list:
    """Retourne les formats de publication disponibles selon le mode et le compte."""
    if current_mode == "histoire":
        # Les seuls formats qu'un showrunner peut décider (`histoire.templates.
        # FORMATS`). « Image » y était proposé sans qu'aucun chemin du mode Histoire
        # ne sache le publier. La vidéo reste proposée même sans workflow vidéo
        # installé : la retirer ferait réécrire en carousel un template vidéo
        # ouvert puis enregistré (§5.22 H5) — le bloc vidéo le signale.
        return ["video", "carousel"]
    opts = ["image"]
    if current_mode == "photo":
        # La photo EST le visuel : il n'y a rien à décliner en slides (un carousel
        # demanderait N photos par post) ni à lire à voix haute. Reste l'image telle
        # quelle ; une vidéo s'y ajoute depuis 📰 Publications (§5.23).
        return opts
    if current_mode == "scraping":
        # Le reel (TTS + karaoké) est le format d'un texte d'actualité LU à voix
        # haute : il n'a de sens qu'en scraping. Le mode Histoire publie des
        # vidéos générées, pas des reels.
        opts.append("reel")
    else:
        # Proposée même sans workflow vidéo installé, comme en mode Histoire : la
        # retirer faisait afficher « Image » pour un template vidéo, puis
        # l'enregistrer le réécrivait en image (audit dashboard 2/6 F3). Le bloc
        # vidéo le signale, et `validate_template` refuse de l'enfiler.
        opts.append("video")
    opts.append("carousel")
    return opts


def content_type_of(d: dict) -> str:
    """Format d'un template, d'un job ou d'un story JSON — SEUL point de dérivation
    (anti-pattern C5).

    Accepte n'importe quel dict portant ces clés : template GEN_N, descripteur de
    job et story JSON les nomment pareil. Ordre : `content_type` explicite, puis
    replis pour ce qui a été écrit avant l'introduction du format reel — présence de
    `segments` (story JSON déjà généré), puis `gen_reel` / `gen_carousel` (templates
    et jobs en vol). Réécrire cette précédence ailleurs la fait diverger : c'est
    déjà arrivé sur quatre sites.
    """
    ct = d.get("content_type") or ""
    if ct in CONTENT_TYPES:
        return ct
    if d.get("segments"):
        return "reel"
    if d.get("gen_carousel"):
        return "carousel"
    if d.get("gen_reel"):
        return "reel"
    return "story"


def default_instruction_for(spec: FieldSpec, content_type: str, overlay: bool = True) -> str:
    """Instruction par défaut d'un champ, consciente du format. `overlay` : le
    carousel superpose du texte aux slides (`carousel_text_overlay`) — sans lui, la
    consigne image ne parle ni de cadrage pour le texte ni du « text » de la slide."""
    if content_type == "carousel" and not overlay:
        plain = spec.default_by_format.get("carousel_plain")
        if plain:
            return plain
    return spec.default_by_format.get(content_type) or spec.default_instruction


# Story Histoire en carrousel : pas de légende visible, le texte des slides est la seule parole
# écrite. La première slide porte le contexte (18/11/2026 : texte « facultatif », les stories
# sortaient sans un mot ou avec « The view. », « The details. » — on ne savait pas ce qui se passait).
STORY_SLIDE_TEXT_INSTRUCTION = (
    "A story shows no caption: someone who sees only the images must still understand what is "
    "going on. The \"text\" of the FIRST slide is REQUIRED: one short line in her voice that says "
    "what is happening — where she is, what she is doing or what just happened, and with whom if "
    "someone is there (\"day 2 of scouting with Kaito, Neon District\"). It is the only writing the "
    "viewer gets, so it carries what the caption would have said; never a vague label such as "
    "\"The view.\" or \"The details.\". The \"text\" of the other slides is OPTIONAL: leave it an "
    "empty string unless that slide needs a few words of its own."
)


def slide_text_plan(content_type: str, placement: str, template_overlay: bool) -> tuple[bool, bool]:
    """`(texte activé, texte facultatif)` des slides d'UNE publication. Pur — SEUL décideur.

    Le template décide (`carousel_text_overlay`), sauf pour une story Histoire en carrousel
    (`placement == "story"`) : le texte y est toujours ACTIVÉ mais FACULTATIF (slide sans mot
    admise). Fil et autres formats : le réglage du template, rien d'optionnel. Lu par
    `generation.story.generate_posts`, qui sert aussi la voie Studio du carrousel Histoire."""
    if content_type == "carousel" and placement == "story":
        return True, True
    return bool(template_overlay), False


def label_for(spec: FieldSpec, content_type: str) -> str:
    """Libellé UI d'un champ, conscient du format (minuscule, pour composer
    « Instructions — <libellé> »)."""
    return spec.label_by_format.get(content_type) or spec.label.lower()


def enabled_field_keys(tpl: dict) -> list[str]:
    """Clés des champs actifs pour ce template, dans l'ordre de FIELD_SPECS.

    story + image : toujours (dans les formats où ils existent) — sauf l'image en
            mode photo, où elle est fournie et non générée.
    video : toujours, dans le seul format qui le porte (Vidéo).
    last_frame : format vidéo dont le mode d'images-clés a une dernière image
            (`uses_last_frame` : "first_last" et "chain").
    music : gen_music (le LLM écrit toujours le prompt de la musique).
    slide_text : carousel dont le texte est superposé aux slides
            (`carousel_text_overlay`, vrai par défaut). Sans lui la slide n'est
            que son image_prompt.
    outro : toujours, dans le seul format qui le porte (Reel).
    publish_time : gen_publish_time (option des templates Histoire).
    subject : gen_recent_posts, ou `write_subject` — posé par `fields_from_template`
            (mode génération), jamais stocké dans le template, comme `photo_mode`.
    """
    content_type         = content_type_of(tpl)
    photo                = is_photo(tpl)
    gen_music            = bool(tpl.get("gen_music"))

    keys: list[str] = []
    for spec in FIELD_SPECS:
        if content_type not in spec.formats:
            continue
        # Mode photo : l'image est fournie, pas générée — il n'y a donc AUCUN prompt
        # d'image à produire. Le champ disparaît du schéma, du prompt et de l'éditeur
        # par cette seule ligne (§5.23).
        if spec.key == "image" and photo:
            continue
        if spec.always_on:
            keys.append(spec.key)
        elif spec.key == "last_frame":
            if uses_last_frame(tpl):
                keys.append(spec.key)
        elif spec.key == "music":
            if gen_music:
                keys.append(spec.key)
        elif spec.key == "slide_text":
            if tpl.get("carousel_text_overlay", True):
                keys.append(spec.key)
        elif spec.key == "publish_time":
            if tpl.get("gen_publish_time"):
                keys.append(spec.key)
        elif spec.key == "subject":
            if recent_posts_enabled(tpl) or tpl.get("write_subject"):
                keys.append(spec.key)
    return keys


def prompt_fields_for_template(tpl: dict) -> dict:
    """{key: instruction} pour les champs actifs. SEUL point de dérivation — appelé
    par les 4 sites d'enqueue (génération mono/pool, scraping mono/pool, rescan).

    L'instruction est celle du template si présente, sinon la `default_instruction` du
    spec (vide pour story/image/video → le LLM décide ; prompt générique pour music).
    Filet backend : couvre aussi les templates non édités et le scraping, pas seulement
    le seed de l'éditeur UI.
    """
    instructions = tpl.get("field_instructions") or {}
    content_type = content_type_of(tpl)
    overlay = bool(tpl.get("carousel_text_overlay", True))
    out: dict = {}
    for key in enabled_field_keys(tpl):
        instr = (instructions.get(key) or "").strip()
        out[key] = instr or default_instruction_for(spec_for(key), content_type, overlay)
    return out


def relevant_instruction_keys(tpl: dict, mode: str = "") -> set[str]:
    """Clés de `field_instructions` qui servent ce template — les autres sont des
    consignes orphelines (un carousel n'a ni `video` ni `last_frame`).

    Un champ seulement désactivé par une CASE (musique, texte des slides) garde sa
    consigne : décocher ne doit pas la faire perdre. `publish_time` suit son option
    `gen_publish_time`, `subject` le mode (génération et photo l'écrivent, le
    scraping et l'Histoire ont leur propre mémoire) ; `mode` vide = inconnu, gardé."""
    content_type = content_type_of(tpl)
    keep: set[str] = set()
    for spec in FIELD_SPECS:
        if content_type not in spec.formats:
            continue
        if spec.key == "image" and (mode == "photo" or is_photo(tpl)):
            continue
        if spec.key == "last_frame" and not uses_last_frame(tpl):
            continue
        if spec.key == "publish_time" and not tpl.get("gen_publish_time"):
            continue
        if spec.key == "subject" and mode and mode not in ("generation", "photo"):
            continue
        keep.add(spec.key)
    return keep


def clean_field_instructions(instructions: dict, tpl: dict, mode: str = "") -> dict:
    """`field_instructions` sans les consignes orphelines (`relevant_instruction_keys`)."""
    keep = relevant_instruction_keys(tpl, mode)
    return {k: v for k, v in (instructions or {}).items() if k in keep}


_snapshot = None   # fn(tpl) -> dict | None, ou None = `generation.meta_prompt.snapshot`


def set_snapshot(fn) -> None:
    """Copie de version du template citée par `fields_from_template` (`meta_prompt`) : injectable pour
    une application sans git des templates (`generation.meta_prompt` tire `content.template_git`).
    `None` rend `generation.meta_prompt.snapshot`, le comportement du programme."""
    global _snapshot
    _snapshot = fn


def fields_from_template(tpl: dict, user_conf: dict, photo_mode: bool = False,
                         write_subject: bool = True) -> dict:
    """Dérive les champs de job (format + musique) depuis un template GEN_N.

    SOURCE UNIQUE des drapeaux de cascade d'un template (§5.14) : génération
    manuelle (mono et rotation de pool), scraping, et publication du Studio
    Histoire. Vit ICI et non dans `ui/tabs/generate.py` parce que le WORKER en a
    besoin : c'est lui qui enfile la publication d'une scène en mode « tout
    générer » (§17.55), et il tourne sans streamlit (§7).

    `photo_mode` (§5.23) : la photo remplace l'étape image — plus de prompt d'image
    à générer (`prompt_fields`), plus de job image à cascader (`gen_image`). Passé
    en paramètre plutôt que lu dans le template : c'est une propriété du COMPTE.

    `write_subject` : la publication écrit son `subject`, que le template montre ou
    non les publications récentes — la liste porte sur le COMPTE, et un template
    sans l'option n'y laissait que le début de sa légende. False en mode Histoire,
    qui a son lore ; le scraping ne passe pas par ici (§5.2bis G9).
    """
    if _snapshot is not None:
        meta_prompt = _snapshot(tpl)
    else:
        from generation.meta_prompt import snapshot
        meta_prompt = snapshot(tpl)
    # Une photo fournie donne une publication Image : c'est 📰 Publications qui lui
    # ajoute une vidéo (`content/video_post.to_video`), jamais la cascade (§5.23).
    tpl = {**tpl, "photo_mode": photo_mode, "content_type": "story"} if photo_mode else tpl
    tpl = {**tpl, "write_subject": True} if write_subject else tpl
    content_type = content_type_of(tpl)
    gen_carousel = content_type == "carousel"
    gen_video    = content_type == "video"
    gen_reel     = content_type == "reel"
    if   gen_carousel: pub_fmt = "carousel"
    elif gen_video:    pub_fmt = "video"
    elif gen_reel:     pub_fmt = "reel"
    else:              pub_fmt = "image"

    # Clip musical (§5.2bis G13) : la chanson EST la bande son — ni musique générée,
    # ni boucle ; un plan par tranche de l'extrait.
    from generation.music_clip_settings import plan_count, settings_of
    music_clip = settings_of(tpl) if gen_video else None
    gen_music            = bool(tpl.get("gen_music", False)) and not music_clip and not minimax_music(tpl)
    music_model          = tpl.get("music_model") or user_conf.get("MUSIC_MODEL", "stable_audio_3_medium")

    return {
        "name_prompt":  tpl.get("name", ""),
        "MODEL_NAME":   tpl.get("llm", ""),
        "model_json":   "" if photo_mode else tpl.get("image_model", ""),
        # Mode photo : aucun job image ne suit le job story — c'est lui qui installe
        # la photo en image_XXX.png (§5.23). Le `photo_path` est ajouté par l'appelant,
        # une photo par post.
        "gen_image":    not photo_mode,
        "photo_mode":   photo_mode,
        "gen_reel":     gen_reel,
        "gen_carousel": gen_carousel,
        "content_type": content_type,
        "carousel_text_overlay": bool(tpl.get("carousel_text_overlay", True)),
        "MODEL_VIDEO":  tpl.get("video_model") if gen_video else None,
        "video_scene_count": (_scene_count(plan_count(music_clip["total_s"], music_clip["plan_s"]))
                              if music_clip else
                              max(1, min(10, int(tpl.get("video_scene_count", 1) or 1)))),
        # Réglages du clip musical — la chanson est tirée par le job story, à
        # l'écriture de la publication (`music_clip.choose_for_publication`).
        "music_clip":       music_clip,
        # Première + dernière image : la cascade insère la dernière image entre
        # l'image et la vidéo de chaque scène (`video_scene_last_image`).
        "video_keyframes":  video_keyframes_of(tpl) if content_type == "video" else "first",
        # Boucle sans couture (§5.20) — propagée story → image → video par la
        # cascade, appliquée par generate_videos avant le calcul de la musique.
        "video_loop":             ((tpl.get("video_loop") or "")
                                   if gen_video and loop_allowed(tpl) else ""),
        "video_loop_crossfade_s": float(tpl.get("video_loop_crossfade_s") or 0.5),
        "gen_video_karaoke":      gen_video and bool(tpl.get("gen_video_karaoke", False)),
        "no_think":     bool(tpl.get("no_think", False)),
        # Publications récentes du compte montrées au rédacteur — lues par le
        # worker au moment d'écrire (`generation/recent_posts`).
        "recent_posts": recent_posts_enabled(tpl),
        # GEN v2 — champs générés en une passe (schéma + prompt agrégé côté worker)
        "prompt_fields":         prompt_fields_for_template(tpl),
        "gen_music":             gen_music,
        "music_model":           music_model,
        "gen_image_music_video": gen_music and pub_fmt == "image",
        "gen_video_music":       gen_music and pub_fmt == "video",
        "gen_reel_music":        gen_music and pub_fmt == "reel",
        # Copie intégrale du template, recopiée dans le story JSON (📈 Performances).
        "meta_prompt":           meta_prompt,
    }
