"""Textes à trous d'un template : chaque sortie est un TEXTE dont le LLM n'écrit que les TROUS.

Un template porte, facultativement :
  - `field_texts` : {clé de champ : "texte avec {{trou}}"} — mêmes clés que `field_instructions`
    (`image`, `video`, `last_frame`, `slide_text`, `story`, `music`, `subject`) ; la consigne de
    `field_instructions[clé]` devient alors les NOTES du champ (lues par le rédacteur, jamais
    copiées dans la sortie) ;
  - `holes` : [{"name", "hint", "vary", "subject", "per"}], dans l'ordre de décision ; un même trou
    peut servir plusieurs textes (image ET vidéo : même valeur, cohérence par construction).
    `per` : « post » (défaut : une valeur pour toute la publication, recopiée identique dans chaque
    slide / scène : le modèle d'image ne voit qu'une slide à la fois) ou « item » (une valeur par
    slide d'un carousel ou par scène d'une vidéo).

Un champ « libre » d'avant est un texte réduit à un seul trou : il n'y a qu'un chemin de code.
Sans `field_texts`, rien ne change (schéma et prompt identiques octet pour octet).

Le LLM décide les trous : `holes` en tête du schéma (trous de la publication), puis `holes` en tête
de chaque slide / scène (trous « item »). `apply` assemble les textes à la place habituelle
(`image_prompt`, `scenes[].video_prompt`, `slides[].image_prompt`, `caption`…), de sorte que tout
l'aval reste inchangé. `leaks` repère un trou qui n'en est pas un (consigne recopiée, balise, retour
à la ligne…) : la rédaction est relancée une fois, puis la publication porte `hole_leaks`.

Formats : image, carousel, reel (ses segments jouent le rôle des slides : `segments[].text` lu à
voix haute et `segments[].image_prompt`), vidéo (une ou plusieurs scènes, images-clés, mode chaîne).
Refusés (`validate`) : clip musical, Studio Histoire.

Module LÉGER (aucun streamlit) : importé par le worker.
"""
import re

from generation.prompt_fields import (
    SUBJECT_SEPARATOR, content_type_of, video_keyframes_of)

NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
PLACEHOLDER = re.compile(r"\{\{([^{}]*)\}\}")

# Champs qui acceptent un texte, par format.
_KEYS = {"story": ("story", "image", "music", "subject"),
         "carousel": ("story", "image", "slide_text", "music", "subject"),
         "reel": ("story", "image", "music", "subject"),
         "video": ("story", "image", "video", "last_frame", "music", "subject")}

# Champs écrits dans CHAQUE élément (slide, scène) : {format : {clé du texte : champ du story JSON}}.
_ELEMENT_FIELDS = {"carousel": {"image": "image_prompt", "slide_text": "text"},
                   "reel": {"story": "text", "image": "image_prompt"},
                   "video": {"image": "image_prompt", "last_frame": "last_image_prompt",
                             "video": "video_prompt"}}
_ELEMENTS_KEY = {"carousel": "slides", "reel": "segments", "video": "scenes"}
_ITEM_WORD = {"carousel": "slide", "reel": "segment", "video": "scene"}
_PER = ("post", "item")

# Balises légitimes dans la valeur d'un trou (prompt vidéo ref2v H3).
_ALLOWED_TAGS = re.compile(r"</?d>|<(?:Picture|Subject|Video|Audio) \d+>")

_MIN_HINT, _MIN_PHRASE = 20, 40


# ── Lecture du template ────────────────────────────────────────────────────────

def texts_of(tpl: dict | None) -> dict:
    """{clé : texte} des `field_texts` bien formés (clé et texte en chaînes)."""
    raw = (tpl or {}).get("field_texts")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


def holes_of(tpl: dict | None) -> list[dict]:
    """Trous déclarés, normalisés : {name, hint, vary, subject} (+ `per: "item"` pour un trou par
    slide / scène : un trou de la publication n'écrit pas `per`). Une entrée mal formée est ignorée
    ici (`validate` la signale)."""
    out = []
    for h in (tpl or {}).get("holes") or []:
        if isinstance(h, dict) and isinstance(h.get("name"), str):
            # « Varie » et « sujet » sont UN drapeau (23/11/2026) : ce qui doit varier d'une
            # publication à l'autre entre dans le sujet, seul moyen pour le LLM de voir les valeurs
            # récentes. Un trou par slide / scène n'entre pas dans le sujet : ni l'un ni l'autre.
            item = h.get("per") == "item"
            flag = not item and bool(h.get("vary") or h.get("subject"))
            hole = {"name": h["name"], "hint": str(h.get("hint") or "").strip(),
                    "vary": flag, "subject": flag}
            if item:
                hole["per"] = "item"
            out.append(hole)
    return out


def is_item(hole: dict) -> bool:
    """Le trou a une valeur par slide / par scène."""
    return hole.get("per") == "item"


def _scene_count(tpl: dict | None) -> int:
    try:
        return max(1, int((tpl or {}).get("video_scene_count", 1) or 1))
    except (TypeError, ValueError):
        return 1


def has_items(tpl: dict | None) -> bool:
    """Le format a des éléments qui portent chacun leurs trous : un carousel, un reel, une vidéo à
    plusieurs scènes (hors clip musical)."""
    ct = content_type_of(tpl or {})
    if ct in ("carousel", "reel"):
        return True
    return ct == "video" and _scene_count(tpl) > 1 and not (tpl or {}).get("music_clip")


def element_keys(content_type: str) -> tuple[str, ...]:
    """Clés des textes écrits dans CHAQUE slide / scène du format (vide pour une image)."""
    return tuple(_ELEMENT_FIELDS.get(content_type, {}))


def item_word(tpl: dict | None) -> str:
    """« slide » (carousel), « segment » (reel) ou « scene » (vidéo) ; vide pour un format sans éléments à trous."""
    return _ITEM_WORD.get(content_type_of(tpl or {}), "") if has_items(tpl) else ""


def cited(text: str) -> list[str]:
    """Noms de trous cités dans un texte, dans l'ordre, sans doublon."""
    seen: list[str] = []
    for m in PLACEHOLDER.finditer(text or ""):
        name = m.group(1).strip()
        if name not in seen:
            seen.append(name)
    return seen


def fixed_segments(text: str) -> list[str]:
    """Le texte fixe d'un champ : ce qui reste quand on retire les trous."""
    return [s.strip() for s in PLACEHOLDER.split(text or "")[::2] if s.strip()]


# ── Validation (éditeur ET génération) ─────────────────────────────────────────

def validate(tpl: dict, mode: str = "") -> tuple[list[str], list[str]]:
    """(erreurs, avertissements) des textes à trous d'un template. Rien à valider sans `field_texts`
    ni `holes`. `mode` : mode du compte (« histoire » : le Studio fabrique les vidéos)."""
    errors: list[str] = []
    warnings: list[str] = []
    raw_texts = tpl.get("field_texts")
    raw_holes = tpl.get("holes")
    if not raw_texts and not raw_holes:
        return errors, warnings
    texts = texts_of(tpl)
    if raw_texts and (not isinstance(raw_texts, dict) or len(texts) != len(raw_texts)):
        errors.append("`field_texts` doit associer une clé de champ à un texte.")

    declared: list[str] = []
    for h in raw_holes or []:
        name = h.get("name") if isinstance(h, dict) else None
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            errors.append(f"nom de trou invalide : « {name} » (lettres minuscules, chiffres et _, "
                          "en commençant par une lettre).")
        elif name in declared:
            errors.append(f"trou déclaré deux fois : « {name} ».")
        else:
            declared.append(name)
        if isinstance(h, dict) and h.get("per") not in (None, *_PER):
            errors.append(f"`per` invalide pour le trou « {name} » : « {h.get('per')} » "
                          "(« post » ou « item »).")
    item_holes = [h for h in holes_of(tpl) if is_item(h)]
    items = {h["name"] for h in item_holes}
    ct = content_type_of(tpl)

    if texts or items:
        if ct == "video":
            if tpl.get("music_clip"):
                errors.append("les textes à trous ne sont pas encore pris en charge pour le clip musical.")
            if mode == "histoire":
                errors.append("les textes à trous ne sont pas encore pris en charge pour le Studio Histoire.")
    if items and not has_items(tpl):
        errors.append("un trou par slide ou par scène n'a de sens que pour un carousel, un reel ou une "
                      "vidéo à plusieurs scènes : " + ", ".join(f"« {n} »" for n in sorted(items)) + ".")
    if texts:
        if ct in _KEYS:
            for key in texts:
                if key not in _KEYS[ct]:
                    errors.append(f"les textes à trous ne sont pas encore pris en charge pour le champ « {key} ».")
        if ct == "video" and "last_frame" in texts and video_keyframes_of(tpl) in ("first", "last"):
            warnings.append("le texte de « last_frame » est ignoré : ce template n'a pas de dernière image "
                            "(images-clés).")
        for key, text in texts.items():
            if not text.strip():
                errors.append(f"le texte du champ « {key} » est vide.")
    used: set[str] = set()
    for key, text in texts.items():
        element_level = key in _ELEMENT_FIELDS.get(ct, {})
        for name in cited(text):
            used.add(name)
            if name not in declared:
                errors.append(f"trou « {name} » cité dans le texte de « {key} » mais non déclaré.")
            elif name in items and not element_level:
                errors.append(f"trou « {name} » (par slide / par scène) cité dans le texte de « {key} », "
                              "qui est écrit une fois pour toute la publication.")
    for name in declared:
        if name not in used:
            warnings.append(f"trou « {name} » déclaré mais jamais cité dans un texte.")
    return errors, warnings


class UnsupportedHoles(ValueError):
    """Le template porte des textes à trous que ce format ne sait pas encore faire."""


def require_valid(tpl: dict, mode: str = "") -> None:
    """Lève `UnsupportedHoles` (message lisible) si le template n'est pas exploitable."""
    errors, _ = validate(tpl, mode)
    if errors:
        raise UnsupportedHoles("Textes à trous : " + " ; ".join(errors))


# ── Spécification d'une génération ─────────────────────────────────────────────

def spec(tpl: dict | None, prompt_fields: dict) -> dict | None:
    """{holes, texts, derived_subject, content_type, scene_count, chain, item_word} d'une génération ;
    None sans texte à trous.

    `texts` ne garde que les champs réellement demandés (`prompt_fields`) : en mode photo il n'y a
    pas de prompt image, hors génération pas de sujet. Le sujet est DÉRIVÉ des trous de la
    publication marqués `subject` quand le champ est écrit et n'a pas de texte à lui."""
    texts = {k: v for k, v in texts_of(tpl).items() if k in (prompt_fields or {})}
    if not texts:
        return None
    tpl = tpl or {}
    holes = holes_of(tpl)
    ct = content_type_of(tpl)
    derived = ("subject" in (prompt_fields or {}) and "subject" not in texts
               and any(h["subject"] and not is_item(h) for h in holes))
    return {"holes": holes, "texts": texts, "derived_subject": derived, "content_type": ct,
            "scene_count": _scene_count(tpl) if ct == "video" else 1,
            "chain": ct == "video" and video_keyframes_of(tpl) == "chain",
            "item_word": item_word(tpl)}


def hidden_keys(hole_spec: dict | None) -> set[str]:
    """Champs que le LLM n'écrit pas (le code les assemble)."""
    if not hole_spec:
        return set()
    return set(hole_spec["texts"]) | ({"subject"} if hole_spec["derived_subject"] else set())


def _split(hole_spec: dict) -> tuple[list[dict], list[dict]]:
    """(trous de la publication, trous par slide / scène), dans l'ordre déclaré."""
    holes = hole_spec["holes"]
    return [h for h in holes if not is_item(h)], [h for h in holes if is_item(h)]


# ── Schéma ─────────────────────────────────────────────────────────────────────

def _object_of(holes: list[dict]) -> dict:
    return {"type": "object",
            "properties": {h["name"]: {"type": "string"} for h in holes},
            "required": [h["name"] for h in holes]}


def _shape_element(element: dict, dropped: set[str], item_schema: dict | None) -> dict:
    """Une slide / scène : ses `holes` en tête, sans les champs que le code assemble."""
    props = {k: v for k, v in element.get("properties", {}).items() if k not in dropped}
    if item_schema:
        props = {"holes": item_schema, **props}
    return {**element, "properties": props,
            "required": [k for k in ["holes", *element.get("required", [])] if k in props]}


def shape_schema(schema: dict, hole_spec: dict | None, content_type: str) -> dict:
    """Schéma du LLM avec `holes` en tête (et `holes` en tête de chaque slide / scène pour les trous
    par élément), sans les champs assemblés par le code."""
    if not hole_spec:
        return schema
    hidden = hidden_keys(hole_spec)
    post, per_item = _split(hole_spec)
    props = {k: v for k, v in schema["properties"].items()}
    required = list(schema["required"])

    def drop(name: str) -> None:
        props.pop(name, None)
        if name in required:
            required.remove(name)

    if "story" in hidden:
        drop("caption" if content_type == "carousel" else "story")
    if "image" in hidden and content_type not in ("video", "carousel", "reel"):
        drop("image_prompt")
    if "music" in hidden:
        drop("music_prompt")
    if "subject" in hidden:
        drop("subject")
    fields = _ELEMENT_FIELDS.get(content_type, {})
    key = _ELEMENTS_KEY.get(content_type)
    if key in props:
        dropped = {field for k, field in fields.items() if k in hidden}
        item_schema = _object_of(per_item) if per_item else None
        array = props[key]
        if "prefixItems" in array:
            shaped = [_shape_element(el, dropped, item_schema) for el in array["prefixItems"]]
            array = {**array, "prefixItems": shaped}
        else:
            shaped = [_shape_element(array["items"], dropped, item_schema)]
            array = {**array, "items": shaped[0]}
        # Une vidéo sans plus rien à écrire par scène sort du schéma (le code en refait N) ; les
        # slides restent : le LLM en décide le nombre.
        if content_type == "video" and not any(el["properties"] for el in shaped):
            drop(key)
        else:
            props[key] = array
    lead = {"holes": _object_of(post)} if post or not per_item else {}
    return {**schema, "properties": {**lead, **props},
            "required": [*lead, *required]}


# ── Prompt ─────────────────────────────────────────────────────────────────────

_VARY = "unlike the recent posts"


def _hole_line(h: dict) -> str:
    line = f"- {h['name']}"
    if h["hint"]:
        line += f": {h['hint']}"
    if h["vary"] and _VARY not in (h["hint"] or ""):
        line += f" ({_VARY})"
    return line


def hole_lines(tpl: dict | None) -> list[str]:
    """Les lignes d'indication des trous, telles que `prompt_section` les écrit."""
    return [_hole_line(h) for h in holes_of(tpl)]


def prompt_section(hole_spec: dict, prompt_fields: dict, names: dict) -> str:
    """Section « trous » de OUTPUT FIELDS. `names` : {clé de champ : nom JSON affiché}."""
    post, per_item = _split(hole_spec)
    word = hole_spec.get("item_word") or "item"
    plural = _ELEMENTS_KEY.get(hole_spec.get("content_type", ""), word + "s")
    lines: list[str] = []
    if post or not per_item:
        lines += ['▸ "holes"',
                  "Decide these first, in this order. Each value is the words that go in its place, "
                  "never an instruction:"]
        lines += [_hole_line(h) for h in post]
        if per_item:
            lines.append(f"These hold for the whole post: they are the same in every {word}.")
    if per_item:
        if lines:
            lines.append("")
        lines += [f'▸ "{plural}[].holes"',
                  f"For each {word}, decide these in this order, for that {word} only. Each value is "
                  "the words that go in its place, never an instruction:"]
        lines += [_hole_line(h) for h in per_item]
    # Sans le marqueur « ▸ » des champs à écrire : un texte assemblé présenté comme un champ
    # faisait hésiter le modèle entre « seulement les trous » et les autres champs (audit du
    # 28/11/2026, relu jusqu'à 23 fois).
    lines += ["",
              "The program writes the texts below itself, each hole in its {{place}}: they are not "
              "fields of your answer, never write them. Your answer is the holes and the other "
              "fields of Shape."]
    for key, text in hole_spec["texts"].items():
        lines += ["", f"Text of {names.get(key, key)}, written by the program:", text.strip()]
        notes = (prompt_fields.get(key) or "").strip()
        if notes:
            lines.append(f"Notes: {notes}")
    if hole_spec["derived_subject"]:
        marked = ", ".join(h["name"] for h in post if h["subject"])
        lines += ["", f"The subject kept with the post is made by the program from: {marked}."]
    return "\n".join(lines)


# ── Assemblage ─────────────────────────────────────────────────────────────────

def fill(text: str, values: dict) -> str:
    """Le texte avec chaque `{{trou}}` remplacé par sa valeur (vide si le LLM l'a oubliée).
    Un trou qui finit par un point devant la ponctuation du texte fixe perd ce point :
    le LLM clôt souvent sa phrase, le texte fixe la continue (« ., until », « .. »)."""
    def value(m):
        v = str(values.get(m.group(1).strip(), "")).strip()
        if text[m.end():m.end() + 1] in (".", ",", ";", ":"):
            v = v.rstrip(".").rstrip()
        return v
    return PLACEHOLDER.sub(value, text)


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", (s or "").casefold()).strip()


def _reason(h: dict, value, fixed: list[str], embedded: set[str]) -> str:
    """Pourquoi la valeur d'un trou n'en est pas une (vide si tout va bien)."""
    value = value if isinstance(value, str) else ("" if value is None else str(value))
    if not value.strip():
        return "valeur vide"
    if "{{" in value or "}}" in value:
        return "contient « {{ » ou « }} »"
    if ("\n" in value or "\r" in value) and h["name"] in embedded:
        return "contient un saut de ligne"
    if "<" in _ALLOWED_TAGS.sub("", value):
        return "contient une balise « < »"
    norm = _norm(value)
    hint = _norm(h["hint"])
    if len(hint) >= _MIN_HINT and hint in norm:
        return "recopie son indication"
    if len(norm) >= _MIN_PHRASE and any(
            seg[i:i + _MIN_PHRASE] in norm
            for seg in fixed for i in range(len(seg) - _MIN_PHRASE + 1)):
        return "recopie le texte fixe d'un champ"
    return ""


def leaks(values: dict, hole_spec: dict, items: list | None = None) -> list[dict]:
    """[{hole, reason}] — un trou dont la valeur n'est pas une valeur. `items` : les valeurs propres
    à chaque slide / scène (dans l'ordre) ; une fuite d'élément porte son numéro (`item`, depuis 1)."""
    out: list[dict] = []
    fixed = [_norm(seg) for text in hole_spec["texts"].values() for seg in fixed_segments(text)]
    fixed = [f for f in fixed if len(f) >= _MIN_PHRASE]
    # Un trou qui EST tout le texte d'un champ (champ libre : la légende, ses hashtags sur la
    # dernière ligne) peut contenir des sauts de ligne ; un trou entouré de texte fixe, non.
    embedded = {n for text in hole_spec["texts"].values() if fixed_segments(text)
                for n in cited(text)}
    post, per_item = _split(hole_spec)
    for h in post:
        reason = _reason(h, values.get(h["name"]), fixed, embedded)
        if reason:
            out.append({"hole": h["name"], "reason": reason})
    for number, own in enumerate(items or [], 1):
        own = own if isinstance(own, dict) else {}
        for h in per_item:
            reason = _reason(h, own.get(h["name"]), fixed, embedded)
            if reason:
                out.append({"hole": h["name"], "reason": reason, "item": number})
    return out


def _elements(parsed: dict, hole_spec: dict, content_type: str, build: bool) -> list[dict]:
    """Les slides / scènes de la sortie. Une vidéo dont le schéma ne demandait plus rien par scène
    n'en a pas : le programme en fait autant que le template en veut (`build`)."""
    key = _ELEMENTS_KEY[content_type]
    found = parsed.get(key)
    if not isinstance(found, list) or (content_type == "video" and not found):
        if not (build and content_type == "video"):
            return []
        found = [{} for _ in range(max(1, int(hole_spec.get("scene_count") or 1)))]
    parsed[key] = found = [el if isinstance(el, dict) else {} for el in found]
    return found


def apply(parsed: dict, hole_spec: dict, content_type: str) -> list[dict]:
    """Assemble les textes dans `parsed` (à la place habituelle de chaque champ) et rend les fuites.
    `parsed["holes"]` reste, comme `holes` de chaque slide / scène : les valeurs sont rangées dans le
    story JSON."""
    values = parsed.get("holes") if isinstance(parsed.get("holes"), dict) else {}
    parsed["holes"] = values
    texts = hole_spec["texts"]
    element_fields = _ELEMENT_FIELDS.get(content_type, {})
    for key, text in texts.items():
        if key in element_fields:
            continue
        value = fill(text, values)
        if key == "story":
            parsed["caption" if content_type == "carousel" else "story"] = value
        elif key == "music":
            parsed["music_prompt"] = value
        elif key == "subject":
            parsed["subject"] = value
        elif key == "image":
            parsed["image_prompt"] = value
    own_values: list[dict] = []
    mine = [k for k in texts if k in element_fields]
    if mine or any(is_item(h) for h in hole_spec["holes"]):
        for position, el in enumerate(_elements(parsed, hole_spec, content_type, bool(mine))):
            own = el.get("holes") if isinstance(el.get("holes"), dict) else {}
            own_values.append(own)
            for key in mine:
                # Mode chaîne : seule la première scène a une image d'ouverture.
                if key == "image" and hole_spec.get("chain") and position > 0:
                    continue
                el[element_fields[key]] = fill(texts[key], {**values, **own})
    if hole_spec["derived_subject"]:
        # Valeur du sujet, comme le LLM l'écrit : « a · b · c. » (sans chevrons ni « Not published. »,
        # qui sont la forme de la CONSIGNE).
        rows = [str(values.get(h["name"], "")).strip().rstrip(".")
                for h in hole_spec["holes"] if h["subject"] and not is_item(h)]
        rows = [r for r in rows if r]
        parsed["subject"] = SUBJECT_SEPARATOR.join(rows) + "." if rows else ""
    return leaks(values, hole_spec, own_values)
