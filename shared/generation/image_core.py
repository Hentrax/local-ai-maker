"""Cœur de la génération d'une image (txt2img) : préparer le workflow ComfyUI, le faire exécuter.

Module du paquet commun (`core/shared_package`) : ni LocalCompute, ni file de jobs, ni lanceur
ComfyUI. Le programme (`generation/image.py`) garde ses enveloppes — réservation du moteur,
copie des images d'entrée, déplacement de la sortie, stats — et appelle ces fonctions ; le lecteur
public (Local AI Maker) les appelle avec SON exécuteur ComfyUI :

    `execute(workflow: dict, stem: str) -> list[str]` : envoie le workflow, attend la fin de
    l'exécution, rend les chemins des fichiers de sortie dont le nom commence par `stem` (vide si
    ComfyUI a échoué).

Source unique de « quel prompt, quelle taille, quelle graine » pour l'image de publication, la
slide d'un carrousel et l'image de départ d'une scène vidéo (équivalence cascade ↔ post-hoc, §5.14).
"""
import json
from typing import Callable, Optional

from generation.comfy_client import fill_ref_images, fill_workflow, needs_ref_images
from generation.formats import size_for

Executor = Callable[[dict, str], list]


def load_workflow(path: str) -> dict:
    """Workflow ComfyUI d'un fichier `.json`, enveloppé `{"prompt": …}` s'il ne l'est pas."""
    with open(path, "r", encoding="utf-8-sig") as f:
        workflow = json.load(f)
    return workflow if "prompt" in workflow else {"prompt": workflow}


def prepare_image_workflow(workflow: dict, *, prompt: str, stem: str, size: tuple,
                           seed: Optional[int] = None, input_name: Optional[str] = None,
                           ref_names: Optional[list] = None) -> dict:
    """Remplit EN PLACE le workflow d'UNE génération d'image : prompt, préfixe de sortie, image
    d'entrée d'un workflow d'édition (`input_name`, DÉJÀ dans ComfyUI/input), taille du latent,
    graine (None : tirée au hasard), images à composer (`ref_names`, marqueurs REF_IMAGE_k)."""
    replacements = {"PROMPT_TO_MODIFY": prompt, "OUTPUT_FILENAME_PLACEHOLDER": stem}
    if input_name:
        replacements["INPUT_IMAGE_PLACEHOLDER"] = input_name
    fill_workflow(workflow, replacements, size=size, seed=seed)
    if ref_names:
        fill_ref_images(workflow, ref_names)
    return workflow


def image_request(story: dict, content_type: str, *, slide_index: Optional[int] = None,
                  scene_index: Optional[int] = None) -> tuple:
    """`(prompt, destination)` de l'image à générer d'après le story JSON : l'image de la
    publication (`image_prompt`), une slide de carrousel, ou l'image de départ d'une scène vidéo.
    La taille se lit avec `generation.formats.size_for(destination)`."""
    if slide_index is not None:
        return (story.get("slides") or [])[slide_index].get("image_prompt", ""), "carousel_slide"
    if scene_index is not None:
        return (story.get("scenes") or [])[scene_index].get("image_prompt", ""), "post_video"
    return story.get("image_prompt", ""), "post_video" if content_type == "video" else "post_image"


def txt2img(workflow_path: str, *, prompt: str, stem: str, destination: str, execute: Executor,
            seed: Optional[int] = None) -> Optional[str]:
    """Génère UNE image : charge le workflow, le prépare à la taille de `destination`, l'envoie à
    `execute`. Rend le chemin de la sortie (la dernière si plusieurs), None si rien n'est sorti.
    Un workflow qui compose plusieurs images ou attend une image d'entrée n'est pas du txt2img :
    refusé (`RuntimeError`)."""
    workflow = load_workflow(workflow_path)
    if needs_ref_images(workflow) or "INPUT_IMAGE_PLACEHOLDER" in json.dumps(workflow):
        raise RuntimeError(f"Le workflow {workflow_path} attend une image d'entrée : hors txt2img.")
    prepare_image_workflow(workflow, prompt=prompt, stem=stem, size=size_for(destination), seed=seed)
    outputs = execute(workflow, stem)
    return outputs[-1] if outputs else None
