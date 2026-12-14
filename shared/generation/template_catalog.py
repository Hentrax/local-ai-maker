"""Catalogue des options d'un template — l'arbre que l'assistant 🪄 montre au LLM (CLAUDE.md §5.2bis G16).

Module PUR et LÉGER (aucun streamlit, règle d'or 11) : lu par l'assistant (`generation/template_assistant`),
affichable par `scripts/template_catalog.py` (JSON ou Markdown, pour le skill `/template`) et utilisable
par l'éditeur. Pour chaque option : sa clé de template, une phrase de sens (anglais, pour le LLM), ses
valeurs possibles CALCULÉES (workflows installés, jamais une liste recopiée), sa condition d'existence et
les champs de texte qu'elle fait naître.

La STRUCTURE d'un template (ce dont les textes dépendent) :
  story    : le format seul ;
  carousel : `carousel_text_overlay` (fait naître le texte `slide_text`), `carousel_animate_first`
             (la première slide est animée : exige `video_model`, dossier `models/video/`) ;
  video    : `video_scene_count` (1 à 4), `video_keyframes` ("first", "first_last" — fait naître
             `last_frame` —, "chain" — au moins 2 scènes —, "last" — dernière image seule, UNE scène : l'image du post est l'arrivée
             de la vidéo), `video_model` (dossier de son mode d'images-clés).
Le reel, le clip musical et le Studio Histoire restent hors périmètre (comme pour les textes à trous).
Les AUTRES options (`image_model`, `music`, `video_loop`, `gen_video_karaoke`) ne changent aucun texte.
`music` est UN choix sans modèle (« Aucune », « Musique générée », « Musique de la vidéo (MiniMax H3) ») qui
se traduit en trois clés du template (`gen_music`, `music_model`, `minimax_music`) par `music_keys`.

L'arbre de l'écran ne demande AUCUN modèle (image, vidéo, musique) : `majority_models` les PROPOSE (le modèle
le plus utilisé par les templates du compte, à défaut le défaut du catalogue) et l'assistant peut en retenir un
autre. Les nœuds de modèle portent `screen: False` : le catalogue les connaît, l'arbre de l'écran les saute.

Aucune règle recopiée : les champs exigés sont ceux de `prompt_fields.enabled_field_keys`, les dossiers
de workflows ceux de `models.registry.workflows.video_workflows_for`, la boucle permise celle de
`prompt_fields.loop_allowed`.
"""
import os

from generation.prompt_fields import (
    VIDEO_KEYFRAMES, content_type_of, enabled_field_keys, loop_allowed, uses_last_frame,
)

# Fiches et instructions écrites pour qui écrit un template : `docs/templates/` (§5.2bis G16, G17).
DOCS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "templates")
PROMPT_SUFFIX = ".prompt.md"         # instruction injectée telle quelle au LLM, à côté de la fiche `.md`
MODEL_KINDS = ("image", "video", "musique")

FORMATS = ("story", "carousel", "video")
MAX_SCENES = 4
_LOOP_VALUES = ["", "crossfade", "pingpong"]

# Options (clé, formats — None : tous —, sens, structurelle ?). Les valeurs et la condition d'existence
# se calculent (`tree`) : elles dépendent des workflows installés et de la structure choisie.
NODES = [
    {"key": "content_type", "label": "Format", "formats": None, "structural": True,
     "meaning": "the format of the post: \"story\" (one photograph), \"carousel\" (several slides, each "
                "one photograph) or \"video\" (one or several clips)"},
    {"key": "carousel_text_overlay", "label": "Texte sur les slides", "formats": ["carousel"], "structural": True,
     "meaning": "each slide carries a short text written over its photograph"},
    {"key": "carousel_animate_first", "label": "Première slide animée", "formats": ["carousel"], "structural": True,
     "meaning": "the first slide is animated into a short clip by a video model (needs video_model)"},
    {"key": "video_scene_count", "label": "Nombre de scènes", "formats": ["video"], "structural": True,
     "meaning": "how many scenes (clips) the video has, cut one after the other"},
    {"key": "video_keyframes", "label": "Images-clés", "formats": ["video"], "structural": True,
     "meaning": "how each scene is anchored: \"first\" = the clip starts from one image; \"first_last\" = "
                "from a first image to a last image; \"chain\" = each scene starts where the previous one "
                "stopped (at least 2 scenes); \"last\" = the clip arrives on one image (the post's image is its LAST "
                "frame, the video model invents the start; one scene only)"},
    {"key": "video_model", "label": "Modèle vidéo", "formats": ["carousel", "video"], "structural": True,
     "screen": False,
     "meaning": "the video model that animates the clips (its folder depends on the keyframes mode)"},
    {"key": "image_model", "label": "Modèle d'image", "formats": None, "structural": False, "screen": False,
     "meaning": "the image model that draws every photograph of the post"},
    {"key": "music", "label": "Musique", "formats": None, "structural": False,
     "meaning": "the soundtrack of the post: \"\" none; \"generated\" a music model composes it, then it is "
                "laid over the post (see music_model); \"__minimax__\" the music of MiniMax H3, composed "
                "inside the video (only a video, or a carousel whose first slide is animated, whose video "
                "model is of the MiniMax H3 family; it falls back to none if the video model changes family)"},
    {"key": "music_model", "label": "Modèle de musique", "formats": None, "structural": False, "screen": False,
     "meaning": "the music model that composes the soundtrack when music is \"generated\""},
    {"key": "video_loop", "label": "Boucle sans couture", "formats": ["video"], "structural": False,
     "meaning": "the video loops without a seam: \"\" none, \"crossfade\" or \"pingpong\""},
    {"key": "gen_video_karaoke", "label": "Karaoké", "formats": ["video"], "structural": False,
     "meaning": "the spoken words are shown as karaoke subtitles"},
]
_BY_KEY = {n["key"]: n for n in NODES}

# Libellés français des valeurs (l'arbre de l'écran 🎬 Générer ; les valeurs calculées — workflows — se
# montrent telles quelles, les booléens par Oui / Non, les entiers par leur chiffre).
VALUE_LABELS = {
    "content_type": {"story": "Image", "carousel": "Carousel", "video": "Vidéo"},
    "video_keyframes": {"first": "Une image de départ", "first_last": "Première et dernière image",
                        "chain": "Chaîne (chaque scène reprend où la précédente finit)",
                        "last": "Une image d'arrivée"},
    "video_loop": {"": "Aucune", "crossfade": "Fondu enchaîné", "pingpong": "Aller-retour"},
    "music": {"": "Aucune", "generated": "Musique générée", "__minimax__": "Musique de la vidéo (MiniMax H3)"},
}
AUTO = "__auto__"                    # « 🪄 Au choix de l'assistant » : l'option n'est pas imposée


# ── Famille d'un modèle ────────────────────────────────────────────────────────

FAMILIES_FILE = "families.json"      # {"<genre>": {"<workflow>": "<famille>"}}, dans `docs/templates/modeles/`
_families_cache: dict[str, tuple] = {}


def families_path(root: str | None = None) -> str:
    """Le fichier qui range les workflows en familles (`root` : un autre dossier `modeles`, tests)."""
    return os.path.join(root or os.path.join(DOCS_DIR, "modeles"), FAMILIES_FILE)


def load_families(root: str | None = None) -> dict:
    """{genre: {workflow: famille}} ; {} si le fichier manque ou est illisible. Relu seulement s'il a changé."""
    from core.file_lock import open_shared
    import json
    path = families_path(root)
    try:
        st = os.stat(path)
    except OSError:
        _families_cache.pop(path, None)
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    hit = _families_cache.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        with open_shared(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    data = data if isinstance(data, dict) else {}
    _families_cache[path] = (sig, data)
    return data


def assigned_families(kind: str, root: str | None = None) -> dict[str, str]:
    """{workflow: famille} rangés à la main pour ce genre."""
    d = load_families(root).get(kind)
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(d, dict) else {}


def with_family(data: dict, kind: str, workflow: str, family: str) -> dict:
    """`data` (le contenu de `families.json`) avec `workflow` rangé dans `family` ; "" le retire du
    rangement (retour à la déduction par le nom). Fonction pure : renvoie une copie."""
    out = {k: dict(v) for k, v in (data or {}).items() if isinstance(v, dict)}
    kind_map = out.setdefault(kind, {})
    if family:
        kind_map[workflow] = family
    else:
        kind_map.pop(workflow, None)
    if not kind_map:
        out.pop(kind)
    return dict(sorted((k, dict(sorted(v.items()))) for k, v in out.items()))


def set_family(kind: str, workflow: str, family: str, root: str | None = None) -> str:
    """Range `workflow` dans `family` : écriture atomique de `families.json`, dont le chemin est renvoyé."""
    from core.file_lock import atomic_write_json
    path = families_path(root)
    atomic_write_json(path, with_family(load_families(root), kind, workflow.strip(), (family or "").strip()))
    return path


_family_source = None                 # fn(kind, model) -> str, ou None = disque


def set_family_source(fn) -> None:
    """Source injectable de la famille d'un workflow (autre application que le programme, sans
    `docs/templates` : la famille vient du fichier exporté). `fn(kind, model) -> str` ; `None` rend la
    lecture disque. Ne vaut que pour `model_family` appelé sans `folder`."""
    global _family_source
    _family_source = fn


def model_family(kind: str, model: str, folder: str | None = None) -> str:
    """Famille d'un workflow / modèle : `families.json` d'abord (`docs/templates/modeles/`, rangé à la
    main depuis 🧠 Services), puis, pour un workflow qui n'y est pas, le nom (sans extension) de sa
    fiche dans `docs/templates/modeles/<kind>/` ("image", "video", "musique") : `krea2.md` pour
    `krea2_turbo`, `minimax_h3.md` pour `video_minimax_h3_fl2v_pika_flex_flf`, `stable_audio_3.md` pour
    `stable_audio_3_medium` — la fiche sert quand son nom se retrouve dans celui du workflow. "" sans
    rangement ni fiche. SOURCE UNIQUE : l'assistant (fiche) et `prompt_levels` (instruction du modèle)
    la partagent. `folder` : un autre dossier de fiches (tests ; `families.json` est alors son parent)."""
    if _family_source is not None and folder is None:
        return (_family_source(kind, model or "") or "") if model else ""
    folder = folder or os.path.join(DOCS_DIR, "modeles", kind)
    name = (model or "").lower()
    if not name:
        return ""
    assigned = assigned_families(kind, os.path.dirname(folder))
    if model in assigned:
        return assigned[model]
    for wf, fam in assigned.items():
        if wf.lower() == name:
            return fam
    try:
        files = sorted(os.listdir(folder))
    except OSError:
        return ""
    for fname in files:
        if not fname.endswith(".md") or fname.endswith(PROMPT_SUFFIX):
            continue
        stem = fname[:-3]
        if stem != "index" and stem in name:
            return stem
    return ""


# ── Workflows installés ────────────────────────────────────────────────────────

def installed_models() -> dict:
    """{"image", "video", "video_flf", "video_l2v", "music"} : workflows installés (et modèles de musique, par id).
    L'image sans les workflows qui chargent le LoRA d'un personnage (comptes Histoire) ; la vidéo jamais de
    `models/ref2v/` (Studio et clip)."""
    from models.registry.music import list_music_models
    from models.registry.workflows import character_lora, image_workflows, video_workflows_for
    return {"image": sorted(n for n in image_workflows() if not character_lora(n)),
            "video": list(video_workflows_for("first")), "video_flf": list(video_workflows_for("first_last")),
            "video_l2v": list(video_workflows_for("last")),
            "music": [m["id"] for m in list_music_models()]}


def _models(models: dict | None) -> dict:
    return installed_models() if models is None else {"image": [], "video": [], "video_flf": [], "video_l2v": [], "music": [],
                                                      **models}


# ── Musique : UN choix, trois clés ─────────────────────────────────────────────

MUSIC_MINIMAX = "__minimax__"        # la musique de MiniMax H3, dans la vidéo
MUSIC_GENERATED = "generated"        # la musique d'un modèle de musique, posée sur la publication
MINIMAX_FAMILY = "minimax_h3"


def minimax_music_allowed(content_type: str, animate_first: bool, video_model: str) -> bool:
    """La musique de MiniMax H3 se propose pour une vidéo, ou un carousel à première slide animée, dont le
    workflow vidéo est de la famille MiniMax H3. SOURCE UNIQUE : l'éditeur et l'arbre."""
    animated = content_type == "video" or (content_type == "carousel" and bool(animate_first))
    return animated and model_family("video", video_model or "") == MINIMAX_FAMILY


def music_values(content_type: str, animate_first: bool, video_model: str, model_ids: list[str]) -> list[str]:
    """Valeurs du choix Musique : "" (aucune), chaque modèle de musique, puis MiniMax H3 s'il est permis."""
    values = ["", *model_ids]
    if minimax_music_allowed(content_type, animate_first, video_model):
        values.append(MUSIC_MINIMAX)
    return values


def music_kinds(content_type: str, animate_first: bool, video_model: str, has_models: bool) -> list[str]:
    """Valeurs du choix Musique SANS modèle (l'arbre, l'assistant) : "", « generated » s'il y a un modèle de
    musique installé, MiniMax H3 s'il est permis (`minimax_music_allowed`)."""
    values = [""] + ([MUSIC_GENERATED] if has_models else [])
    if minimax_music_allowed(content_type, animate_first, video_model):
        values.append(MUSIC_MINIMAX)
    return values


def music_kind_of(tpl: dict) -> str:
    """Le choix Musique d'un template, sans modèle : MiniMax, « generated » ou ""."""
    return MUSIC_MINIMAX if tpl.get("minimax_music") else MUSIC_GENERATED if tpl.get("gen_music") else ""


def is_music_model(choice) -> bool:
    """Le choix génère une musique à part (« generated » ou un id de modèle) : ni « aucune » ni MiniMax."""
    return bool(choice) and choice != MUSIC_MINIMAX


def music_choice_of(tpl: dict, values: list[str]) -> str:
    """Le choix Musique d'un template, parmi `values` : MiniMax si `minimax_music`, le `music_model` si
    `gen_music`, sinon "". Un choix qui n'est plus permis (modèle absent, MiniMax pour un autre modèle
    vidéo) devient le premier modèle de musique s'il y avait une musique générée, sinon ""."""
    now = (MUSIC_MINIMAX if tpl.get("minimax_music")
           else str(tpl.get("music_model") or "") if tpl.get("gen_music") else "")
    if now in values:
        return now
    models = [v for v in values if is_music_model(v)]
    return models[0] if now and now != MUSIC_MINIMAX and models else ""


def music_keys(choice: str) -> dict:
    """Les clés du template que pose un choix Musique — jamais contradictoires. Un id de modèle (menu de
    l'éditeur) pose aussi `music_model` ; « generated », « aucune » et MiniMax laissent celui qui y est."""
    keys = {"gen_music": is_music_model(choice), "minimax_music": choice == MUSIC_MINIMAX}
    if is_music_model(choice) and choice != MUSIC_GENERATED:
        keys["music_model"] = choice
    return keys


def apply_options(tpl: dict, options: dict) -> dict:
    """Copie de `tpl` avec `options` posées : `music` devient ses trois clés (`music_keys`). Une musique
    MiniMax devenue impossible pour la structure du template (autre format, autre modèle vidéo) est éteinte."""
    out = dict(tpl)
    for key, value in (options or {}).items():
        if key == "music":
            out.update(music_keys(value))
        else:
            out[key] = value
    if out.get("minimax_music"):
        s = structure_of(out)
        if not minimax_music_allowed(s["content_type"], s.get("carousel_animate_first", False),
                                     s.get("video_model", "")):
            out["minimax_music"] = False
    return out


# ── Structure ──────────────────────────────────────────────────────────────────

def _int(value, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return low


def structure_of(tpl: dict) -> dict:
    """Structure d'un template, normalisée : seulement les clés de son format. Comparable (`==`)."""
    ct = content_type_of(tpl)
    out: dict = {"content_type": ct}
    if ct == "carousel":
        animate = bool(tpl.get("carousel_animate_first"))
        out["carousel_text_overlay"] = bool(tpl.get("carousel_text_overlay", True))
        out["carousel_animate_first"] = animate
        if animate:
            out["video_model"] = str(tpl.get("video_model") or "")
    elif ct == "video":
        out["video_scene_count"] = _int(tpl.get("video_scene_count", 1), 1, MAX_SCENES)
        mode = tpl.get("video_keyframes") or "first"
        out["video_keyframes"] = mode if mode in VIDEO_KEYFRAMES else "first"
        out["video_model"] = str(tpl.get("video_model") or "")
    return out


def apply_structure(tpl: dict, structure: dict) -> dict:
    """Copie de `tpl` dont la structure est `structure` : les clés structurelles d'un autre format sont
    retirées, celles du format posées."""
    out = {k: v for k, v in tpl.items() if k not in ("video_scene_count", "video_keyframes",
                                                     "carousel_text_overlay", "carousel_animate_first",
                                                     "video_model", "gen_video", "gen_carousel")}
    out.update(structure)
    out["content_type"] = structure["content_type"]
    return out


def required_fields(structure: dict) -> list[str]:
    """Clés de texte (`field_texts` / `field_instructions`) qu'exige cette structure, dans l'ordre des
    champs : ceux de `prompt_fields.enabled_field_keys` pour un template qui n'a que cette structure."""
    return enabled_field_keys(apply_structure({}, structure))


_KEYFRAMES_SHORT = {"first": "première image", "first_last": "première et dernière image", "chain": "chaîne",
                   "last": "dernière image seule"}


def structure_summary(tpl: dict) -> str:
    """La structure d'un template en une ligne (éditeur de 🎬 Générer) : format, scènes, images-clés, texte de
    slide, animation, puis modèles d'image et de vidéo. Ex. « Vidéo · 1 scène · première image · krea2 · h3 »."""
    from generation.prompt_fields import video_structure_of

    s = structure_of(tpl)
    ct = s["content_type"]
    parts = [value_label("content_type", ct) if ct in VALUE_LABELS["content_type"] else ct.capitalize()]
    video_model = ""
    if ct == "carousel":
        parts.append("texte sur les slides" if s["carousel_text_overlay"] else "sans texte")
        if s["carousel_animate_first"]:
            parts.append("première slide animée")
            video_model = s.get("video_model", "")
    elif ct == "video":
        n = max(1, int(tpl.get("video_scene_count") or 1))
        if video_structure_of(tpl) == "music":
            parts.append(f"clip musical · {n} plan{'s' if n > 1 else ''}")
        else:
            parts.append(f"{n} scène{'s' if n > 1 else ''}")
            parts.append(_KEYFRAMES_SHORT[s["video_keyframes"]])
        video_model = s.get("video_model", "")
    parts += [m for m in (str(tpl.get("image_model") or ""), video_model) if m]
    return " · ".join(parts)


# Ordre où l'éditeur montre les textes d'un template : les images, puis les vidéos, le texte des slides, la
# légende ; la musique vient en dernier, décidée par l'éditeur (son texte dépend de la source du prompt).
_TEXT_ORDER = ("image", "last_frame", "video", "slide_text", "story", "outro", "publish_time")


def text_fields(tpl: dict, *, studio: bool = False) -> list[str]:
    """Champs de texte (clés de `field_instructions`) que l'éditeur montre pour ce template, dans l'ordre
    du pipeline. Ceux de `prompt_fields.enabled_field_keys` : un champ qui n'existe pas pour la structure
    n'y est pas. `studio` : template vidéo d'un compte Histoire, dont le Studio fabrique le visuel — la
    légende et l'heure de publication seulement. Hors liste : le sujet (dérivé, section 🧭 Historique) et la
    musique."""
    keys = set(enabled_field_keys(tpl))
    return [k for k in _TEXT_ORDER if k in keys and (not studio or k in ("story", "publish_time"))]


def editor_blocks() -> list[str]:
    """Blocs de la vue éditeur de 🎬 Générer, de haut en bas : le journal et le texte du compte (à lire
    AVANT de modifier), la structure et les réglages, les textes de chaque sortie (chacun précédé de ce
    qu'y injectent le type et le modèle), les trous (qui citent ces textes, donc après eux), l'aperçu,
    le rapport de l'assistant. L'en-tête précède toujours la liste. Plus de bloc « contexte » (supprimé
    le 23/11/2026) : les demandes vivent dans les notes des champs, le texte du compte et, en scraping,
    la grille de priorités."""
    return ["account_context", "structure", "texts", "holes", "preview", "report"]


def video_models_for(structure: dict, models: dict | None = None) -> list[str]:
    """Workflows vidéo proposables pour cette structure : le dossier des images-clés d'une vidéo (première
    + dernière image : `video_flf` ; dernière image seule : `video_l2v`), `models/video/` pour une vidéo à une image et pour la première slide
    animée d'un carousel ; [] pour un story."""
    m = _models(models)
    ct = structure.get("content_type")
    if ct == "carousel":
        return list(m["video"])
    if ct == "video":
        mode = structure.get("video_keyframes")
        if mode == "last":
            return list(m.get("video_l2v", []))
        return list(m["video_flf"] if uses_last_frame({"video_keyframes": mode}) else m["video"])
    return []


def correct(structure: dict, *, models: dict | None = None, fallback: dict | None = None) -> tuple[dict, list[str]]:
    """(structure valide, notes) : la structure choisie ramenée à la plus proche valide. Une chaîne à une
    seule scène passe à 2 scènes (comme `prompt_fields.keyframes_from_structure`) ; un format inconnu
    reprend celui de `fallback` ; un modèle vidéo hors de son dossier devient celui de `fallback` s'il y
    est valide, sinon le premier du dossier. Chaque correction est une note lisible (français)."""
    m = _models(models)
    fallback = fallback or {}
    raw = structure if isinstance(structure, dict) else {}
    notes: list[str] = []
    ct = raw.get("content_type")
    if ct not in FORMATS:
        ct = fallback.get("content_type") if fallback.get("content_type") in FORMATS else "story"
        notes.append(f"format « {raw.get('content_type')} » inconnu : « {ct} » gardé.")
    out: dict = {"content_type": ct}
    if ct == "carousel":
        out["carousel_text_overlay"] = bool(raw.get("carousel_text_overlay", True))
        out["carousel_animate_first"] = bool(raw.get("carousel_animate_first", False))
    elif ct == "video":
        n = _int(raw.get("video_scene_count", 1), 1, MAX_SCENES)
        if raw.get("video_scene_count") != n:
            notes.append(f"nombre de scènes {raw.get('video_scene_count')!r} hors de 1 à {MAX_SCENES} : {n}.")
        mode = raw.get("video_keyframes")
        if mode not in VIDEO_KEYFRAMES:
            notes.append(f"images-clés « {mode} » inconnues : « first » gardé.")
            mode = "first"
        if mode == "chain" and n < 2:
            n = 2
            notes.append("une chaîne demande au moins 2 scènes : 2 scènes.")
        if mode == "last" and n > 1:
            n = 1
            notes.append("une dernière image seule n'a qu'une scène : 1 scène.")
        out["video_scene_count"], out["video_keyframes"] = n, mode
    if ct == "video" or (ct == "carousel" and out["carousel_animate_first"]):
        allowed = video_models_for(out, m)
        chosen = str(raw.get("video_model") or "")
        if chosen not in allowed:
            old = str(fallback.get("video_model") or "")
            pick = old if old in allowed else (allowed[0] if allowed else "")
            folder = ("models/video_l2v/" if ct == "video" and out.get("video_keyframes") == "last"
                      else "models/video_flf/" if ct == "video" and uses_last_frame(out)
                      else "models/video/")
            notes.append(f"modèle vidéo « {chosen} » absent de {folder} : « {pick} » gardé."
                         if pick else f"aucun workflow vidéo installé dans {folder}.")
            chosen = pick
        out["video_model"] = chosen
    return out, notes


# ── Arbre ──────────────────────────────────────────────────────────────────────

def _makes(key: str, values: list) -> dict:
    """{valeur : champs qu'elle fait naître} — calculé en comparant `required_fields` des valeurs."""
    base_video = {"content_type": "video", "video_scene_count": 2, "video_keyframes": "first"}
    base_car = {"content_type": "carousel", "carousel_text_overlay": False, "carousel_animate_first": False}
    out = {}
    for v in values:
        if key == "carousel_text_overlay":
            got = required_fields({**base_car, key: v})
            ref = required_fields(base_car)
        elif key == "video_keyframes":
            got = required_fields({**base_video, key: v})
            ref = required_fields(base_video)
        else:
            return {}
        new = [f for f in got if f not in ref]
        if new:
            out[str(v) if not isinstance(v, bool) else str(v).lower()] = new
    return out


def tree(models: dict | None = None) -> list[dict]:
    """L'arbre des options : une entrée par option — {key, structural, formats, meaning, values, when,
    makes, needs}. `values` est une liste ; pour `video_model`, {"carousel": […], "video:first": […],
    "video:first_last": […]} (les images-clés d'une chaîne suivent `first_last`). `when` dit quand
    l'option existe, `makes` quels champs de texte chaque valeur fait naître, `needs` ce qu'elle exige."""
    m = _models(models)
    out = []
    for node in NODES:
        key = node["key"]
        item = {**node, "when": "", "makes": {}, "needs": []}
        if key == "content_type":
            item["values"] = list(FORMATS)
        elif key == "video_scene_count":
            item["values"] = list(range(1, MAX_SCENES + 1))
            item["when"] = "\"chain\" needs at least 2 scenes"
        elif key == "video_keyframes":
            item["values"] = list(VIDEO_KEYFRAMES)
        elif key == "video_model":
            item["values"] = {"carousel": list(m["video"]), "video:first": list(m["video"]),
                              "video:first_last": list(m["video_flf"]),
                              "video:last": list(m.get("video_l2v", []))}
            item["when"] = "carousel: only when carousel_animate_first is true"
        elif key == "image_model":
            item["values"] = list(m["image"])
        elif key == "music":
            item["values"] = ["", MUSIC_GENERATED, MUSIC_MINIMAX]
            item["when"] = "\"__minimax__\" only when the video model is of the MiniMax H3 family"
        elif key == "music_model":
            item["values"] = list(m["music"])
            item["when"] = "only when music is \"generated\""
        elif key == "video_loop":
            item["values"] = list(_LOOP_VALUES)
            item["when"] = "not for a video of several independent scenes"
        else:
            item["values"] = [True, False]
        if key == "carousel_animate_first":
            item["needs"] = ["video_model"]
        item["makes"] = _makes(key, item["values"] if isinstance(item["values"], list) else [])
        out.append(item)
    return out


def options_for(structure: dict, current: dict | None = None, models: dict | None = None) -> list[dict]:
    """Options NON structurelles permises pour cette structure : [{name, meaning, current, values}].
    `current` : le template dont on lit les valeurs actuelles. Le modèle d'image actuel reste proposé
    même s'il n'est plus installé."""
    m = _models(models)
    current = current or {}
    ct = structure.get("content_type")
    probe = apply_structure(current, structure)
    out = []
    for node in NODES:
        key = node["key"]
        if node["structural"] or (node["formats"] and ct not in node["formats"]):
            continue
        if key in ("music", "music_model") and current.get("music_clip"):
            continue                                      # la chanson EST la bande son
        if key == "video_loop" and not loop_allowed(probe):
            continue
        if key == "image_model":
            now = str(current.get("image_model") or "")
            values = list(m["image"])
            if now and now not in values:
                values.insert(0, now)
            if not values:
                continue
        elif key == "music":
            values = music_kinds(ct, structure.get("carousel_animate_first", False),
                                 structure.get("video_model", ""), bool(m["music"]))
            if len(values) < 2:
                continue                                  # rien à choisir : aucun modèle, pas de MiniMax
            now = music_kind_of(current)
            now = now if now in values else ""
        elif key == "music_model":
            values = list(m["music"])
            if not values:
                continue
            now = str(current.get("music_model") or "")
            now = now if now in values else values[0]
        elif key == "video_loop":
            now, values = str(current.get("video_loop") or ""), list(_LOOP_VALUES)
        else:
            now, values = bool(current.get(key, False)), [True, False]
        out.append({"name": key, "meaning": node["meaning"], "current": now, "values": values})
    return out


# ── L'arbre de décision de l'écran (🎬 Générer → ➕ Créer un template) ──────────

def value_label(key: str, value) -> str:
    """Libellé français d'une valeur d'option (`VALUE_LABELS`, Oui / Non, le chiffre, ou la valeur)."""
    if value == AUTO:
        return "🪄 Au choix de l'assistant"
    if isinstance(value, bool):
        return "Oui" if value else "Non"
    return VALUE_LABELS.get(key, {}).get(value, str(value))


MODEL_KEYS = ("image_model", "video_model", "music_model")


def _majority(values: list, valid: list, fallback: str = "") -> str:
    """La valeur la plus fréquente de `values` parmi les `valid` (à égalité, la première rencontrée) ;
    à défaut `fallback` s'il est valide, sinon le premier des `valid`."""
    counts: dict = {}
    for v in values:
        if v in valid:
            counts[v] = counts.get(v, 0) + 1
    if counts:
        return max(counts, key=lambda k: (counts[k], -list(counts).index(k)))
    return fallback if fallback in valid else (valid[0] if valid else "")


def majority_models(templates: list[dict], structure: dict, models: dict | None = None,
                    default_music: str = "") -> dict:
    """Les modèles que le PROGRAMME propose pour cette structure : {"image_model", "video_model",
    "music_model"} — le plus utilisé par les templates du compte, parmi ceux qui sont valides ici (image
    installée ; vidéo du dossier du mode d'images-clés choisi ; musique des templates qui en génèrent une).
    Sans template qui convienne : le premier workflow valide, et `default_music` (réglage `MUSIC_MODEL`) pour
    la musique. "" quand le format n'a pas de modèle vidéo. Fonction pure, jamais l'imposition d'un modèle."""
    m = _models(models)
    templates = [t for t in templates or [] if isinstance(t, dict)]
    ct = structure.get("content_type")
    video_valid = video_models_for(structure, m) if ct == "video" or (
        ct == "carousel" and structure.get("carousel_animate_first")) else []
    return {
        "image_model": _majority([t.get("image_model") for t in templates], m["image"]),
        "video_model": _majority([t.get("video_model") for t in templates], video_valid),
        "music_model": _majority([t.get("music_model") for t in templates if t.get("gen_music")],
                                 m["music"], default_music),
    }


def tree_steps(choices: dict | None, models: dict | None = None, templates: list[dict] | None = None,
               default_music: str = "") -> dict:
    """Ce que l'arbre montre pour les choix déjà faits : {"nodes", "structure", "options", "proposal"}.

    `nodes` : dans l'ordre — le format, les options structurelles de CE format, puis les autres options
    (boucle, karaoké, musique) —, [{key, label, structural, values, value}] ; AUCUN modèle (image, vidéo,
    musique : `screen: False`). Un nœud qui n'existe pas pour les choix faits (scènes pour un carousel, boucle
    pour des scènes indépendantes…) n'y est pas. `value` est le choix effectif : une valeur absente de
    `choices` ou qui n'est plus permise prend le défaut — 1 scène, « first », texte sur les slides ; `AUTO`
    pour une option non structurelle (elle est alors absente de `options`, l'assistant la décide).
    `structure` : la structure SANS modèle vidéo ; `options` : les seules options imposées (non `AUTO`) ;
    `proposal` : les modèles proposés (`majority_models`) — la musique de MiniMax H3 n'est offerte que si le
    modèle vidéo proposé est de sa famille."""
    m = _models(models)
    choices = choices or {}
    nodes: list[dict] = []

    def add(key: str, values: list, default, structural: bool) -> object:
        values = list(values)
        if not structural:
            values = [AUTO] + values
        value = choices.get(key, default)
        if value not in values:
            value = default
        nodes.append({"key": key, "label": _BY_KEY[key]["label"], "structural": structural,
                      "values": values, "value": value})
        return value

    ct = add("content_type", FORMATS, "story", True)
    structure: dict = {"content_type": ct}
    if ct == "carousel":
        structure["carousel_text_overlay"] = add("carousel_text_overlay", [True, False], True, True)
        structure["carousel_animate_first"] = add("carousel_animate_first", [True, False], False, True)
    elif ct == "video":
        n = add("video_scene_count", range(1, MAX_SCENES + 1), 1, True)
        modes = [k for k in VIDEO_KEYFRAMES if (k != "chain" or n >= 2) and (k != "last" or n == 1)]
        structure["video_scene_count"] = n
        structure["video_keyframes"] = add("video_keyframes", modes, "first", True)
    full, _ = correct(structure, models=m)
    proposal = majority_models(templates or [], full, m, default_music)
    if proposal["video_model"]:
        full["video_model"] = proposal["video_model"]
    options: dict = {}
    for opt in options_for(full, {}, m):
        if opt["name"] in MODEL_KEYS:
            continue
        value = add(opt["name"], opt["values"], AUTO, False)
        if value != AUTO:
            options[opt["name"]] = value
    return {"nodes": nodes, "structure": {k: v for k, v in full.items() if k != "video_model"},
            "options": options, "proposal": proposal}


# ── Texte pour le LLM, Markdown, JSON ──────────────────────────────────────────

def _fmt(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)


def structure_text(structure: dict) -> str:
    """La structure en une ligne par option, pour le prompt."""
    return "\n".join(f"- {k}: {_fmt(v)}" for k, v in structure.items())


def tree_text(models: dict | None = None, formats: tuple = FORMATS) -> str:
    """L'arbre, lisible par le LLM (anglais) : une ligne par option avec ses valeurs possibles, ce
    qu'elle fait naître et ce qu'elle exige."""
    lines = []
    for n in tree(models):
        if n["formats"] and not set(n["formats"]) & set(formats):
            continue
        where = "all formats" if not n["formats"] else "format " + "/".join(n["formats"])
        if isinstance(n["values"], dict):
            vals = "; ".join(f"{k}: " + (", ".join(_fmt(v) for v in vs) or "none installed")
                             for k, vs in n["values"].items())
        else:
            vals = ", ".join(_fmt(v) for v in n["values"]) or "none installed"
        line = f"- {n['key']} ({where}): {n['meaning']}. Values: {vals}."
        if n["when"]:
            line += f" Condition: {n['when']}."
        for value, fields in n["makes"].items():
            line += f" Value {value} adds the text \"{', '.join(fields)}\"."
        if n["needs"]:
            line += f" Needs: {', '.join(n['needs'])}."
        lines.append(line)
    return "\n".join(lines)


def to_markdown(models: dict | None = None) -> str:
    """Le catalogue en Markdown (skill `/template`, CLI)."""
    lines = ["# Template options catalog", ""]
    for n in tree(models):
        kind = "structure" if n["structural"] else "option"
        lines.append(f"## `{n['key']}` ({kind})")
        lines.append(n["meaning"])
        if isinstance(n["values"], dict):
            for k, vs in n["values"].items():
                lines.append(f"- values for {k}: " + (", ".join(f"`{v}`" for v in vs) or "none installed"))
        else:
            lines.append("- values: " + (", ".join(f"`{_fmt(v)}`" for v in n["values"]) or "none installed"))
        lines.append("- formats: " + ("all" if not n["formats"] else ", ".join(n["formats"])))
        if n["when"]:
            lines.append(f"- condition: {n['when']}")
        for value, fields in n["makes"].items():
            lines.append(f"- value `{value}` adds the text field: {', '.join(fields)}")
        if n["needs"]:
            lines.append(f"- needs: {', '.join(n['needs'])}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


# ── Structure la plus proche ───────────────────────────────────────────────────

def _compared_keys(structure: dict) -> list[str]:
    """Options structurelles qui comptent dans la ressemblance pour ce format (hors format et modèle
    vidéo : le modèle suit le mode d'images-clés)."""
    return [k for k in structure if k not in ("content_type", "video_model")]


def similarity(target: dict, other: dict) -> tuple[int, list[str]]:
    """(score, écarts) : le score est le nombre d'options structurelles du format de `target` (hors
    format et modèle vidéo) que `other` a identiques ; les écarts, les clés qui diffèrent. -1 si le
    format n'est pas le même."""
    if target.get("content_type") != other.get("content_type"):
        return -1, []
    keys = _compared_keys(target)
    gaps = [k for k in keys if target.get(k) != other.get(k)]
    return len(keys) - len(gaps), gaps


def nearest_structure(target: dict, candidates: list[dict]) -> dict | None:
    """Le candidat dont la structure est la plus proche de `target`, ou None s'il n'y en a aucun du même
    format. `candidates` : [{"tpl", "account", "same_account"}]. Ordre : même format (obligatoire), puis
    le plus d'options structurelles identiques (`similarity`), puis, à score égal, le compte du
    template écrit avant les autres, puis le nom ; rend {"candidate", "score", "max", "gaps"} (`max` : le score d'une
    structure identique)."""
    best, best_key = None, None
    for cand in candidates or []:
        score, gaps = similarity(target, structure_of(cand["tpl"]))
        if score < 0:
            continue
        key = (score, bool(cand.get("same_account")), str(cand["tpl"].get("name") or ""))
        if best_key is None or key[:2] > best_key[:2] or (key[:2] == best_key[:2] and key[2] < best_key[2]):
            best, best_key = {"candidate": cand, "score": score, "max": len(_compared_keys(target)),
                              "gaps": gaps}, key
    return best
