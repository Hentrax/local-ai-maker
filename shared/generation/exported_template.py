"""Lecture d'un template exporté (Local AI Maker) : le fichier suffit à refaire le prompt et le schéma.

Module du paquet commun (`core/shared_package`) : pur, sans disque ni git des templates. Le
programme CONSTRUIT le fichier (`content/template_export`), le lecteur public le LIT ici. Les
instructions de type et de modèle, les familles de workflows et le texte du compte viennent du
fichier (`levels`, `account_text`) ; le prompt agrégé et le schéma sortent du MÊME chemin que celui
du programme (`generation.prompt_builder`, `generation.publication_writer`).
"""
from generation import holes as _holes
from generation import prompt_builder, prompt_levels
from generation import template_catalog as catalog
from generation.prompt_fields import (content_type_of, prompt_fields_for_template,
                                      video_keyframes_of)
from generation.publication_writer import PublicationWriter

FORMAT_VERSION = "1.0"          # version écrite par défaut
READER_VERSIONS = ("1.0", "1.1")  # lues par ce lecteur (1.1 : GGUF en plusieurs parties)


class UnsupportedVersion(ValueError):
    """Le fichier a été écrit dans un format plus récent que ce lecteur."""


def _major(version) -> int:
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        raise UnsupportedVersion(f"format_version illisible : {version!r}") from None


def check_version(doc: dict) -> None:
    """Refuse un fichier dont la version MAJEURE dépasse celle que ce lecteur connaît."""
    if _major((doc or {}).get("format_version")) > _major(READER_VERSIONS[-1]):
        raise UnsupportedVersion(
            f"format_version {doc.get('format_version')} : ce lecteur connaît {READER_VERSIONS[-1]} — "
            "mets-le à jour.")


def install_levels(doc: dict) -> None:
    """Branche les coutures de `prompt_levels` et `template_catalog` sur le fichier : textes
    d'instruction (`levels.texts`), titres de fiches (`levels.titles`), familles de workflows
    (`levels.families`). Aucune lecture de `docs/templates`. Global au processus (comme
    `prompt_levels.set_source`) : à appeler une fois par fichier ouvert."""
    levels = (doc or {}).get("levels") or {}
    texts, titles, families = (levels.get(k) or {} for k in ("texts", "titles", "families"))

    def source(kind: str, name: str) -> str:
        if kind.startswith("title:"):
            return (titles.get(kind[6:]) or {}).get(name, "")
        return (texts.get(kind) or {}).get(name, "")

    prompt_levels.set_source(source)
    catalog.set_family_source(lambda kind, model: (families.get(kind) or {}).get(model, ""))


def writer_for(doc: dict, *, account_text: str | None = None) -> PublicationWriter:
    """Le `PublicationWriter` d'UNE publication de ce template : le lecteur appelle `write(...)` avec son
    LLM, `prompt_and_schema` n'en montre que le prompt et le schéma. `account_text` : le texte du compte
    de l'utilisateur ; à défaut, celui du fichier. Appelle `install_levels` d'abord. Ni historique de
    publications ni contexte de sujet : le lecteur n'en a pas (le programme y ajoute `recent_context`
    quand `gen_recent_posts` est actif)."""
    check_version(doc)
    install_levels(doc)
    tpl = doc["template"]
    content_type = content_type_of(tpl)
    fields = prompt_fields_for_template({**tpl, "write_subject": True})
    overlay = bool(tpl.get("carousel_text_overlay", True))
    if content_type == "carousel" and overlay and "slide_text" not in fields:
        fields = {**fields, "slide_text": ""}
    video = content_type == "video"
    keyframes = video_keyframes_of(tpl) if video else "first"
    hole_spec = None
    if _holes.texts_of(tpl):
        _holes.require_valid(tpl)
        hole_spec = _holes.spec(tpl, fields)
    check = prompt_builder.source_check_args(None)
    check["priority_grid"] = ""
    return PublicationWriter(
        prompt_fields=fields, content_type=content_type, check=check, hole_spec=hole_spec,
        level_notes=prompt_levels.joined_for(tpl),
        account_text=(doc.get("account_text") or "") if account_text is None else account_text,
        video_scene_count=max(1, min(10, int(tpl.get("video_scene_count", 1) or 1))),
        chain=video and keyframes == "chain", carousel_text_overlay=overlay)


def prompt_and_schema(doc: dict, *, account_text: str | None = None) -> tuple[str, dict]:
    """`(prompt agrégé, schéma structured output)` d'UNE publication de ce template, au format du
    programme (voir `writer_for`)."""
    writer = writer_for(doc, account_text=account_text)
    return writer.prompt(), writer.schema
