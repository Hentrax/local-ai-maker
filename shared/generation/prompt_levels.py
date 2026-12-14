"""Niveaux d'instructions d'un template : TYPE puis MODÈLE (CLAUDE.md §5.2bis G17).

Les instructions se rangent par niveaux — TYPE (la forme de la publication : un nœud de l'arbre du
catalogue), MODÈLE (image, vidéo, musique), COMPTE (`content/voice`), TEMPLATE (ses textes et ses
notes). Chacune s'écrit UNE fois à son niveau ; rien n'en est recopié dans les templates.

Ici, les deux premiers niveaux : des fichiers `.prompt.md` EN ANGLAIS du programme, injectés tels quels
dans les notes de chaque champ par `prompt_builder.build_prompt` (paramètre `level_notes`), pour tous
les templates et dans l'aperçu 👁️ :
  type   : `docs/templates/formats/<nœud>.prompt.md` ;
  modèle : `docs/templates/modeles/<image|video|musique>/<famille>.prompt.md` (la famille d'un workflow
           est celle que `docs/templates/modeles/families.json` lui donne, à défaut celle de la fiche
           dont le nom est dans le sien : `template_catalog.model_family`).
Un fichier absent n'ajoute rien. Module PUR et LÉGER (aucun streamlit, règle d'or 11).
"""
import os

from core.file_lock import open_shared
from generation import template_catalog as catalog

_IMAGE_FIELDS = ("image", "last_frame")
_DEFAULT_MUSIC = "stable_audio_3_medium"
_cache: dict[str, tuple] = {}            # chemin → (signature mtime/taille, texte)
_source = None                           # fn(kind, name) -> str, ou None = disque


def set_source(fn) -> None:
    """Source injectable des textes d'instruction (autre application que le programme, sans `docs/templates`).
    `fn(kind, name) -> str` avec kind = "formats" (name = nœud de type) ou "image" / "video" / "musique"
    (name = famille du modèle) ; "" = pas de texte. `None` rend la lecture disque. Ne concerne que la
    LECTURE injectée : l'édition (`type_entries`, `family_entries`, `write_text`…) reste sur les fichiers."""
    global _source
    _source = fn


def _instruction(kind: str, name: str) -> str:
    """Texte d'instruction d'un nœud de type ou d'une famille de modèle : la source injectée si posée,
    sinon le fichier `.prompt.md` du programme."""
    if _source is not None:
        return (_source(kind, name) or "").strip()
    return _read(os.path.join(catalog.DOCS_DIR, kind if kind == "formats" else os.path.join("modeles", kind),
                              name + catalog.PROMPT_SUFFIX))


def _read(path: str) -> str:
    """Texte d'un fichier d'instruction, "" s'il n'existe pas ; relu seulement s'il a changé."""
    try:
        st = os.stat(path)
    except OSError:
        _cache.pop(path, None)
        return ""
    sig = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        with open_shared(path) as f:
            text = f.read().strip()
    except OSError:
        return ""
    _cache[path] = (sig, text)
    return text


def type_nodes(tpl: dict) -> list[tuple[str, str]]:
    """[(nœud de type, champ)] de la structure de ce template, dans l'ordre d'injection de chaque champ."""
    st = catalog.structure_of(tpl)
    ct = st["content_type"]
    if ct == "story":
        return [("photo", "image")]
    if ct == "carousel":
        return [("carousel", "image")]
    mode = st["video_keyframes"]
    if mode == "last":
        # Dernière image seule : l'image du post est l'ARRIVÉE de la vidéo (une scène, jamais de chaîne).
        return [("closing_frame", "image"), ("video", "video"), ("last", "video")]
    out = [("opening_frame", "image"), ("video", "video")]
    if st["video_scene_count"] >= 2:
        out.append(("multi_scene", "video"))
    if mode == "chain":
        out.append(("chain", "video"))
    if mode == "first_last":
        out.append(("first_last", "last_frame"))
    return out


def _music_model(tpl: dict) -> str:
    if tpl.get("music_model"):
        return tpl["music_model"]
    try:
        from core.pipeline_settings import load_config
        return load_config().get("MUSIC_MODEL") or _DEFAULT_MUSIC
    except Exception:
        return _DEFAULT_MUSIC


def model_texts(tpl: dict) -> list[tuple[str, str, str]]:
    """[(champ, genre de modèle, nom du modèle)] que ce template cite : l'image sert `image` et
    `last_frame`, la vidéo `video`, la musique `music`."""
    out = [(f, "image", tpl.get("image_model") or "") for f in _IMAGE_FIELDS]
    out.append(("video", "video", tpl.get("video_model") or ""))
    out.append(("music", "musique", _music_model(tpl)))
    return out


def _model_title(kind: str, family: str) -> str:
    """Titre de la fiche d'une famille (première ligne `# …` de son `.md`), à défaut son nom. Avec une
    source injectée (`set_source`), le titre est `fn("title:<genre>", famille)`."""
    if _source is not None:
        return (_source("title:" + kind, family) or "").strip() or family
    first = _read(os.path.join(catalog.DOCS_DIR, "modeles", kind, family + ".md")).partition("\n")[0]
    return first.lstrip("# ").strip() or family


def level_items(tpl: dict | None) -> list[dict]:
    """Les textes de type puis de modèle de ce template, dans l'ordre d'injection, avec de quoi les
    montrer et les modifier : {field, level: "type" | "model", label, text, node (type) | kind + family
    (modèle)}. Vide pour un reel ou un clip musical (hors périmètre des niveaux). SOURCE UNIQUE de
    `level_parts` (l'injection) et de l'éditeur de 🎬 Générer (panneau « Injecté avant ce champ »)."""
    if not tpl or tpl.get("music_clip") or tpl.get("gen_reel"):
        return []
    out: list[dict] = []
    for node, field in type_nodes(tpl):
        text = _instruction("formats", node)
        if text:
            out.append({"field": field, "level": "type", "node": node, "text": text,
                        "label": "Type : " + _type_label(node)})
    for field, kind, model in model_texts(tpl):
        family = catalog.model_family(kind, model)
        if family:
            text = _instruction(kind, family)
            if text:
                out.append({"field": field, "level": "model", "kind": kind, "family": family,
                            "text": text, "label": "Modèle : " + _model_title(kind, family)})
    return out


def level_parts(tpl: dict | None) -> list[tuple[str, str, str]]:
    """[(champ, "type" | "model", texte)] — textes de type puis de modèle, dans l'ordre d'injection.
    Vide pour un reel ou un clip musical (hors périmètre des niveaux)."""
    return [(i["field"], i["level"], i["text"]) for i in level_items(tpl)]


def level_notes(tpl: dict | None) -> dict[str, list[str]]:
    """{clé de champ : [textes]} — texte(s) de type puis texte du modèle, pour ce template."""
    out: dict[str, list[str]] = {}
    for field, _kind, text in level_parts(tpl):
        out.setdefault(field, []).append(text)
    return out


def joined(tpl: dict | None) -> dict[str, str]:
    """{clé de champ : paragraphes de type et de modèle}, un paragraphe par niveau — la forme que
    `build_prompt(level_notes=)` attend."""
    return {k: "\n\n".join(v) for k, v in level_notes(tpl).items()}


VISUAL_FIELDS = ("image", "video", "last_frame")


def joined_for(tpl: dict | None, *, studio: bool = False) -> dict[str, str]:
    """`joined`, pour une rédaction : celle d'une scène Histoire (`studio` : Studio ou carrousel retenu)
    n'écrit aucun prompt d'image ni de vidéo — le Studio les fabrique —, elle ne reçoit donc que les
    instructions des autres champs (la musique)."""
    out = joined(tpl)
    return {k: v for k, v in out.items() if k not in VISUAL_FIELDS} if studio else out


def merge_notes(level: str, notes: str) -> str:
    """Les notes d'un champ : niveaux d'abord, puis les notes du template."""
    return "\n\n".join(t for t in ((level or "").strip(), (notes or "").strip()) if t)


# ── Lecture et écriture depuis 🧠 Services (G17) ───────────────────────────────

_TARGETS = {"image": "prompt d'image", "video": "prompt vidéo", "last_frame": "dernière image"}
_NODE_FIELDS = {"photo": "image", "opening_frame": "image", "closing_frame": "image", "carousel": "image",
                "video": "video", "multi_scene": "video", "first_last": "last_frame", "chain": "video",
                "last": "video"}


def _type_label(node: str) -> str:
    if node == "photo":
        return catalog.value_label("content_type", "story")
    if node in ("carousel", "video"):
        return catalog.value_label("content_type", node)
    if node in ("first_last", "chain", "last"):
        return catalog.value_label("video_keyframes", node)
    if node == "opening_frame":
        return "Première image d'une vidéo"
    if node == "closing_frame":
        return "Image d'arrivée d'une vidéo"
    return "Plusieurs scènes"          # multi_scene


def type_entries() -> list[dict]:
    """[{node, label, target, path}] : un bloc par nœud de type, dans l'ordre de l'arbre ; `label` du
    catalogue, `target` = le champ où le texte s'injecte."""
    return [{"node": n, "label": _type_label(n), "target": _TARGETS[f],
             "path": os.path.join(catalog.DOCS_DIR, "formats", n + catalog.PROMPT_SUFFIX)}
            for n, f in _NODE_FIELDS.items()]


def family_entries(kind: str, workflows: list[str]) -> list[dict]:
    """[{family, workflows, path}] : les familles du genre `kind` — celles qui ont une fiche `.md`, un
    texte `.prompt.md` ou un workflow rangé dedans dans `families.json` —, avec ceux des `workflows`
    donnés qui en relèvent (`model_family`), par ordre alphabétique."""
    folder = os.path.join(catalog.DOCS_DIR, "modeles", kind)
    try:
        files = sorted(os.listdir(folder))
    except OSError:
        files = []
    out: dict[str, list] = {}
    for f in files:
        if f.endswith(catalog.PROMPT_SUFFIX):
            out[f[:-len(catalog.PROMPT_SUFFIX)]] = []
        elif f.endswith(".md") and f != "index.md":
            out[f[:-3]] = []
    for fam in catalog.assigned_families(kind).values():
        out.setdefault(fam, [])
    for name in workflows:
        fam = catalog.model_family(kind, name)
        if fam in out:
            out[fam].append(name)
    return [{"family": f, "workflows": sorted(w),
             "path": os.path.join(folder, f + catalog.PROMPT_SUFFIX)} for f, w in sorted(out.items())]


def unassigned(kind: str, workflows: list[str]) -> list[str]:
    """Les `workflows` donnés qui n'ont aucune famille (ni rangement, ni fiche dont le nom les cite)."""
    return sorted(w for w in workflows if not catalog.model_family(kind, w))


def set_family(kind: str, workflow: str, family: str) -> str:
    """Range `workflow` dans `family` (écriture atomique de `families.json`) ; renvoie le fichier écrit."""
    return catalog.set_family(kind, workflow, family)


def video_music_line(tpl: dict | None, video_model: str) -> tuple[str, str]:
    """(famille du workflow vidéo, texte de la ligne `non_diegetic_music`) pour `prompt_fields.with_music_line` :
    le texte est l'instruction du modèle de musique MiniMax H3 (`modeles/musique/minimax_h3.prompt.md`,
    éditée dans 🧠 Services), suivie de la note Musique du template (`field_instructions.music`, texte fixe, jamais
    écrit par le LLM), quand le template choisit la musique de MiniMax, sinon "" (N/A)."""
    from generation.prompt_fields import minimax_music
    family = catalog.model_family("video", video_model or "")
    text = ""
    if family == "minimax_h3" and minimax_music(tpl):
        text = _instruction("musique", "minimax_h3")
        note = ((tpl or {}).get("field_instructions") or {}).get("music") or ""
        text = " ".join(part.strip() for part in (text, note) if part.strip())
    return family, text


def read_text(path: str) -> str:
    """Texte d'un fichier d'instruction ("" s'il n'existe pas) — le cache de l'injection."""
    return _read(path)


def write_text(path: str, text: str) -> None:
    """Écrit un fichier d'instruction, atomique, un seul retour à la ligne final. Le cache à signature
    mtime / taille voit la modification à la lecture suivante, sans redémarrage."""
    import tempfile
    from core.file_lock import replace_file_with_retry
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=os.path.basename(path) + ".tmp.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write((text or "").strip() + "\n")
    replace_file_with_retry(tmp, path, label="prompt_levels")
