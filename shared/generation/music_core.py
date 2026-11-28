"""Cœur de la génération d'une musique par un workflow ComfyUI (`stable_audio_3_comfy`).

Module du paquet commun (`core/shared_package`) : ni LocalCompute, ni file de jobs, ni lanceur
ComfyUI. `generation/music/service._generate_comfy` (enveloppe du programme : réservation du
moteur, poids, délai `MUSIC_TIMEOUT`, nettoyage) et le lecteur public (Local AI Maker) appellent
ces fonctions ; le lecteur y injecte son exécuteur ComfyUI :

    `execute(workflow: dict, stem: str) -> list[str]` : envoie le workflow, attend la fin, rend les
    chemins des FLAC de sortie dont le nom commence par `stem` (vide si ComfyUI a échoué).

Chaîne complète : `render_comfy_music` (workflow, exécution, FLAC -> WAV, contrôle) puis
`normalize_wav_lufs` (`generation.audio_mux`) ; le mux dans l'image, la vidéo ou le carrousel est
celui de `generation.audio_mux`.
"""
import copy
import os
from typing import Callable, Optional

from core.log_utils import make_logger
from generation.audio_mux import flac_to_wav, validate_wav
from generation.comfy_client import fill_workflow

_log = make_logger("GEN")


def prepare_comfy_workflow(workflow: dict, prompt: str, duration: int, stem: str,
                           seed: Optional[int]) -> dict:
    """Workflow ComfyUI d'une musique, prêt à envoyer (copie profonde de `workflow`, enveloppé
    `{"prompt": …}`) : texte et préfixe de sortie par les marqueurs (`fill_workflow`, graine
    comprise — None tire au hasard), durée sur le nœud `EmptyLatentAudio`."""
    graph = copy.deepcopy(workflow)
    graph = graph if "prompt" in graph else {"prompt": graph}
    fill_workflow(graph, {"PROMPT_TO_MODIFY": prompt, "OUTPUT_FILENAME_PLACEHOLDER": stem}, seed=seed)
    latents = [n for n in graph["prompt"].values()
               if isinstance(n, dict) and n.get("class_type") == "EmptyLatentAudio"]
    if not latents:
        raise RuntimeError("Workflow musique sans nœud EmptyLatentAudio : durée impossible à poser.")
    for node in latents:
        node["inputs"]["seconds"] = int(duration)
    return graph


def render_comfy_music(workflow: dict, *, prompt: str, duration: int, stem: str, output_wav: str,
                       execute: Callable[[dict, str], list], seed: Optional[int] = None,
                       sample_rate: int = 44100, channels: int = 2) -> float:
    """Génère UNE musique : prépare le workflow, le fait exécuter, convertit le FLAC en WAV
    (`output_wav`) et le contrôle. Rend la durée du WAV ; lève `RuntimeError` si ComfyUI n'a rien
    rendu, si ffmpeg échoue ou si le WAV est invalide. Le FLAC de sortie est supprimé."""
    graph = prepare_comfy_workflow(workflow, prompt, duration, stem, seed)
    flacs = execute(graph, stem)
    if not flacs:
        raise RuntimeError("ComfyUI n'a pas rendu la musique (délai dépassé ou échec).")
    try:
        flac_to_wav(flacs[-1], output_wav, sample_rate, channels)
    finally:
        for flac in flacs:
            try:
                os.remove(flac)
            except OSError:
                pass
    seconds = validate_wav(output_wav)
    if seconds is None:
        try:
            os.remove(output_wav)
        except OSError:
            pass
        raise RuntimeError(f"WAV invalide ou corrompu : {output_wav}")
    return seconds
