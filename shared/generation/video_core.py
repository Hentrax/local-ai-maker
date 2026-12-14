"""Cœur de la génération d'une vidéo i2v / fl2v (MiniMax H3, LTX…) : préparer le workflow ComfyUI,
vérifier ce qu'il attend, retrouver la sortie.

Module du paquet commun (`core/shared_package`) : ni LocalCompute, ni file de jobs, ni lanceur
ComfyUI. `generation/video.py` (enveloppe du programme : réservation du moteur, copie des entrées
dans ComfyUI/input, publication de la sortie) et le lecteur public (Local AI Maker) appellent ces
fonctions ; le lecteur y injecte son exécuteur ComfyUI. Aucun comportement propre au programme ici :
chaque fonction est celle que `generation/video.py` portait avant son extraction.
"""
import glob
import json
import os
import re
import shutil
import time
from typing import Optional

from core.log_utils import make_logger
from generation.comfy_client import fill_workflow
from generation.prompt_fields import (INPUT_AUDIO_PLACEHOLDER, INPUT_VIDEO_PLACEHOLDER,
                                      LAST_IMAGE_PLACEHOLDER, animation_prompt,
                                      inject_image_prompt, with_music_line)
from generation.prompt_levels import video_music_line

_log = make_logger("GEN")

# Noms des entrées posées dans ComfyUI/input/ (écrasées à chaque génération).
INPUT_IMAGE_NAME = "input_video_source.png"
LAST_IMAGE_NAME = "input_video_last.png"
INPUT_AUDIO_NAME = "input_video_audio.wav"
INPUT_VIDEO_NAME = "input_video_ref.mp4"

# Entrées autogrow du nœud MiniMaxH3ReferenceToVideo (ComfyUI, nodes_minimax_h3).
_REF_IMAGE_PREFIX = "ref_image_"
_REF_IMAGE_PATH_PREFIX = f"ref_images.{_REF_IMAGE_PREFIX}"
_REF_IMAGE_MAX    = 9

# Jeton admis dans une liste `ref_images` a la place du chemin de l'image-guide.
# Le contrat H3 fait de `<Picture 1>` la frame 0 EXACTE : ce doit donc etre
# l'image reellement envoyee au modele — la version rembourree au ratio video
# (§5.7 R9), construite dans un dossier temporaire au moment du rendu. Un chemin
# ecrit d'avance dans le story JSON aurait designe une image voisine mais
# differente, sans qu'aucune erreur ne le signale.
GUIDE_REF_TOKEN = "__guide__"

# Phrase d'alignement FL2VA, mot pour mot du guide officiel
# (MiniMaxAI/MiniMax-H3, docs/VIDEO_PROMPT_WRITING_GUIDE_base_en.md §2.1) : première
# ligne du prompt, suivie d'une ligne vide. Écrite par le CODE et non par le LLM —
# elle est mécanique (durée effective, dernier plan) et le LLM n'a pas la durée.
_FL2V_ALIGNMENT = (
    "How the reference pictures align with the target video — Picture 1 (from Shot 1) "
    "aligns with the 0.00-second mark of the target video; Picture 2 (from Shot {shot}) "
    "aligns with the {seconds:.2f}-second mark of the target video."
)
# Premières lignes d'instruction qu'un template a pu faire écrire au LLM (gabarit
# I2V) : remplacées, jamais doublées.
_ALIGNMENT_PREFIXES = ("For the target video", "How the reference pictures align")


# -----------------------------
# PREMIÈRE + DERNIÈRE IMAGE (FL2VA)
# -----------------------------

def h3_frame_count(seconds: float, fps: int = 24) -> int:
    """Nombre de frames réellement généré par H3 pour une durée demandée.

    Même calcul que le nœud « Expression mathématique » des workflows minimax :
    arrondi, puis montée sur la grille 17k+5 du modèle.
    """
    frames = max(5, round(seconds * fps))
    return frames + (5 - frames % 17) % 17


def workflow_duration_s(workflow: dict) -> Optional[float]:
    """Durée EFFECTIVE de la vidéo d'un workflow minimax, None si illisible.

    Lit le `PrimitiveFloat` titré « duration » et le `fps` du `CreateVideo`.
    """
    setting = workflow_duration_setting(workflow)
    if setting is None:
        return None
    seconds, fps = setting
    return h3_frame_count(seconds, int(fps)) / fps


def workflow_duration_setting(workflow: dict) -> Optional[tuple]:
    """(durée demandée en secondes, fps) d'un workflow minimax, None si illisible —
    la valeur nominale du `PrimitiveFloat` « duration », avant l'arrondi de H3."""
    nodes = workflow.get("prompt", workflow)
    seconds, fps = None, 24
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        title = ((node.get("_meta") or {}).get("title") or "").lower()
        inputs = node.get("inputs") or {}
        if node.get("class_type") == "PrimitiveFloat" and "duration" in title:
            seconds = inputs.get("value")
        elif node.get("class_type") == "CreateVideo" and isinstance(inputs.get("fps"), (int, float)):
            fps = inputs["fps"]
    if not isinstance(seconds, (int, float)) or seconds <= 0 or fps <= 0:
        return None
    return float(seconds), fps


def with_fl2v_alignment(prompt: str, duration_s: float) -> str:
    """Préfixe le prompt de la phrase d'alignement FL2VA.

    La dernière image tombe sur le DERNIER plan (`[Shot N]` le plus élevé du
    prompt, 1 s'il n'en nomme aucun) à la fin de la vidéo. Une première ligne
    d'instruction déjà écrite (gabarit I2V) est retirée.
    """
    lines = (prompt or "").strip().splitlines()
    if lines and lines[0].strip().startswith(_ALIGNMENT_PREFIXES):
        lines = lines[1:]
    body = "\n".join(lines).strip()
    shot = max((int(n) for n in re.findall(r"\[Shot (\d+)\]", body)), default=1)
    return _FL2V_ALIGNMENT.format(shot=shot, seconds=duration_s) + "\n\n" + body


# -----------------------------
# IMAGES DE RÉFÉRENCE (ref2v)
# -----------------------------

def inject_ref_images(workflow: dict, image_names: list) -> int:
    """Câble N images de référence sur les entrées autogrow du nœud ref2v.

    Le nombre de références varie d'une scène à l'autre (1 à 9) : aucun JSON
    statique ne peut le porter, d'où cette injection — même principe que
    `_inject_character_lora` (generation/lora/service.py).

    Une entrée `io.Autogrow` se sérialise avec son chemin dynamique qualifié —
    `ref_images.ref_image_0` … `ref_images.ref_image_8`. ComfyUI regroupe alors
    ces clés côté serveur dans le dict `ref_images` reçu par `execute()`.

    image_names : noms de fichiers DÉJÀ présents dans ComfyUI/input/, dans
    l'ordre où le prompt les désigne (`<Picture 1>` = image_names[0], …).
    Retourne le nombre d'images câblées (0 si le workflow n'a pas de nœud ref2v).
    """
    nodes = workflow.get("prompt", workflow)

    target = next(
        (nid for nid, n in nodes.items()
         if isinstance(n, dict) and n.get("class_type") == "MiniMaxH3ReferenceToVideo"),
        None,
    )
    if target is None:
        return 0

    inputs = nodes[target].setdefault("inputs", {})
    # Repart d'une base propre : le workflow peut déjà porter des références
    # câblées à la main dans ComfyUI, qui s'ajouteraient aux nôtres. On retire
    # aussi les LoadImage qui les alimentaient, sinon ils resteraient orphelins.
    for key in [
        k for k in inputs
        if (
            k.startswith(_REF_IMAGE_PREFIX)
            and k.removeprefix(_REF_IMAGE_PREFIX).isdigit()
        ) or (
            k.startswith(_REF_IMAGE_PATH_PREFIX)
            and k.removeprefix(_REF_IMAGE_PATH_PREFIX).isdigit()
        )
    ]:
        src = inputs.pop(key)
        # Seulement NOS nœuds : un LoadImage câblé à la main peut alimenter
        # autre chose dans le workflow, le supprimer le casserait.
        if isinstance(src, list) and len(src) == 2 and str(src[0]).startswith("refimg"):
            nodes.pop(src[0], None)

    if len(image_names) > _REF_IMAGE_MAX:
        _log("WARN", f"{len(image_names)} images de référence fournies — "
                     f"le nœud ref2v en accepte {_REF_IMAGE_MAX}, les suivantes sont ignorées.")

    for i, name in enumerate(image_names[:_REF_IMAGE_MAX]):
        node_id = f"refimg{i}"
        while node_id in nodes:
            node_id += "_"
        nodes[node_id] = {
            "inputs": {"image": name},
            "class_type": "LoadImage",
            "_meta": {"title": f"Référence {i + 1} (injectée)"},
        }
        inputs[f"{_REF_IMAGE_PATH_PREFIX}{i}"] = [node_id, 0]

    return min(len(image_names), _REF_IMAGE_MAX)



def copy_ref_images(ref_images: Optional[list], input_dir: str) -> list:
    """Copie les références sans jamais modifier leur ordre implicite.

    Une référence absente ou illisible invalide toute la scène : continuer
    décalerait les labels ``<Subject N>`` vers les mauvaises images.
    """
    ref_paths = list(ref_images or [])[:_REF_IMAGE_MAX]
    missing = [path for path in ref_paths if not os.path.isfile(path)]
    if missing:
        raise FileNotFoundError(
            "Image(s) de référence introuvable(s) : " + ", ".join(missing)
        )

    ref_names = []
    for k, ref_path in enumerate(ref_paths):
        ref_name = f"input_video_ref_{k}{os.path.splitext(ref_path)[1].lower()}"
        try:
            shutil.copy2(ref_path, os.path.join(input_dir, ref_name))
        except Exception as exc:
            raise RuntimeError(
                f"Copie de la référence {k + 1} impossible : {ref_path}"
            ) from exc
        ref_names.append(ref_name)
    return ref_names



def set_workflow_duration(workflow: dict, seconds: float) -> bool:
    """Fixe la durée demandée d'un workflow minimax (`PrimitiveFloat` « duration », d'où
    H3 tire sa `length` sur la grille 17k+5, `h3_frame_count`) — un plan de Trend de
    moins de 15 s. Retourne False si le workflow ne porte pas ce réglage."""
    nodes = workflow.get("prompt", workflow)
    done = False
    for node in nodes.values():
        if (isinstance(node, dict) and node.get("class_type") == "PrimitiveFloat"
                and "duration" in ((node.get("_meta") or {}).get("title") or "").lower()):
            node["inputs"]["value"] = float(seconds)
            done = True
    return done


def drop_unused_audio(workflow: dict) -> int:
    """Retire l'entrée audio facultative d'un workflow ref2v lancé sans audio.

    Un workflow de `models/ref2v/` peut porter un `LoadAudio` à
    `INPUT_AUDIO_PLACEHOLDER` relié à `ref_audios.ref_audio_0` : le clip musical
    (§5.2bis G13) y câble la tranche de chanson du plan, le Studio Histoire lance le
    MÊME workflow sans audio. Le nœud et ses liens sont alors retirés — un fichier
    introuvable ferait échouer le prompt côté ComfyUI. Retourne le nombre de nœuds
    retirés."""
    nodes = workflow.get("prompt", workflow)
    loaders = [nid for nid, n in nodes.items()
               if isinstance(n, dict) and n.get("class_type") == "LoadAudio"
               and (n.get("inputs") or {}).get("audio") == INPUT_AUDIO_PLACEHOLDER]
    for nid in loaders:
        del nodes[nid]
    for node in nodes.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        for key in [k for k, v in inputs.items()
                    if isinstance(v, list) and v and str(v[0]) in loaders]:
            del inputs[key]
    return len(loaders)


def workflow_dir_for(prog_path: str, model: str, last_frame: bool) -> str:
    """Dossier du workflow vidéo `model` : `models/video_flf/` (première + dernière image),
    sinon `models/video/`, avec repli sur `models/video_l2v/` (dernière image seule) puis `models/ref2v/` pour un workflow ref2v H3 (Studio, clip
    musical, Trend — décision utilisateur du 05/11/2026). Introuvable : `models/video/`, d'où
    la même erreur qu'avant."""
    if last_frame:
        return os.path.join(prog_path, "models", "video_flf")
    video_dir = os.path.join(prog_path, "models", "video")
    if not os.path.isfile(os.path.join(video_dir, f"{model}.json")):
        # `models/video_l2v/` : dernière image seule (`video_keyframes = "last"`), l'image du post
        # est son unique entrée (`INPUT_IMAGE_PLACEHOLDER`) — pas de dernière image à fournir.
        for folder in ("video_l2v", "ref2v"):
            other = os.path.join(prog_path, "models", folder)
            if os.path.isfile(os.path.join(other, f"{model}.json")):
                return other
    return video_dir



# -----------------------------
# VÉRIFICATION ET PRÉPARATION DU WORKFLOW
# -----------------------------

def check_inputs(workflow: dict, *, model: str, last_image: Optional[str] = None,
                 ref_audio: Optional[str] = None, ref_video: Optional[str] = None,
                 duration_of=workflow_duration_s) -> tuple:
    """`(erreur, durée FL2VA)` : ce que le workflow attend face aux entrées fournies, tranché AVANT
    tout accès GPU. `erreur` est None quand tout va ensemble, sinon le message (une dernière image
    sans workflow flf, un audio ou une vidéo de référence qui ne vont pas, une durée illisible).
    La durée est celle de la vidéo d'un workflow à dernière image (phrase d'alignement)."""
    text = json.dumps(workflow)
    wants_last = LAST_IMAGE_PLACEHOLDER in text
    if wants_last and not last_image:
        return (f"Le workflow {model} attend une dernière image : "
                f"aucune fournie (template en mode « première image » ?).", None)
    if last_image and not wants_last:
        return (f"Dernière image fournie mais le workflow {model} n'en prend "
                f"pas : le ranger hors de models/video_flf/.", None)
    if ref_audio:
        if INPUT_AUDIO_PLACEHOLDER not in text:
            return (f"Extrait audio fourni mais le workflow {model} n'a pas "
                    f"d'entrée audio (LoadAudio à {INPUT_AUDIO_PLACEHOLDER}).", None)
        if not os.path.isfile(ref_audio):
            return f"Extrait audio introuvable : {ref_audio}", None
    wants_video = INPUT_VIDEO_PLACEHOLDER in text
    if wants_video != bool(ref_video):
        return (f"Workflow {model} : vidéo de référence "
                f"{'attendue mais absente' if wants_video else 'fournie mais non prise'} "
                f"({INPUT_VIDEO_PLACEHOLDER}).", None)
    if ref_video and not os.path.isfile(ref_video):
        return f"Vidéo de référence introuvable : {ref_video}", None
    fl2v_duration = None
    if last_image:
        if not os.path.isfile(last_image):
            return f"Dernière image introuvable : {last_image}", None
        fl2v_duration = duration_of(workflow)
        if fl2v_duration is None:
            return (f"Durée illisible dans {model} (PrimitiveFloat « duration ») : "
                    f"phrase d'alignement FL2VA impossible.", None)
    return None, fl2v_duration


def prepare_video_workflow(workflow: dict, *, prompt: str, stem: str, model: str = "",
                           ref_names: Optional[list] = None, has_audio: bool = False,
                           duration_s: Optional[float] = None,
                           fl2v_duration: Optional[float] = None,
                           seed: Optional[int] = None) -> dict:
    """Prépare EN PLACE le workflow d'UNE vidéo (enveloppé `{"prompt": …}` s'il ne l'est pas) et le
    rend : phrase d'alignement FL2VA devant le prompt si `fl2v_duration`, entrée audio facultative
    retirée sans `has_audio`, durée imposée (`duration_s`), marqueurs remplacés (prompt, sortie
    `stem`, entrées de `INPUT_*_NAME`), graines vidéo, références câblées (`ref_names`, déjà dans
    ComfyUI/input)."""
    if "prompt" not in workflow:
        workflow = {"prompt": workflow}
    custom_prompt = prompt
    if fl2v_duration is not None:
        custom_prompt = with_fl2v_alignment(custom_prompt, fl2v_duration)
    if not has_audio and drop_unused_audio(workflow):
        _log("DBG", f"{model} : entrée audio facultative retirée (aucun extrait).")
    if duration_s and not set_workflow_duration(workflow, duration_s):
        _log("WARN", f"{model} : pas de réglage « duration », durée du workflow gardée.")
    fill_workflow(workflow, {
        "PROMPT_TO_MODIFY": custom_prompt,
        "OUTPUT_FILENAME_PLACEHOLDER": stem,
        # Permet au workflow de référencer l'image d'entrée par nom
        "INPUT_IMAGE_PLACEHOLDER": INPUT_IMAGE_NAME,
        LAST_IMAGE_PLACEHOLDER: LAST_IMAGE_NAME,
        INPUT_AUDIO_PLACEHOLDER: INPUT_AUDIO_NAME,
        INPUT_VIDEO_PLACEHOLDER: INPUT_VIDEO_NAME,
    }, seeds="video", seed=seed)
    if ref_names:
        wired = inject_ref_images(workflow, ref_names)
        _log("INFO", f"ref2v — {wired} image(s) de référence câblée(s).")
    return workflow


# -----------------------------
# PROMPT D'UNE SCÈNE
# -----------------------------

def animated_prompt(tpl: dict, scene_image_prompt: str, video_prompt: str, prompt: str) -> str:
    """Prompt vidéo précédé du prompt de l'image de la scène si le template le veut
    (`video_inject_image_prompt`), sinon `prompt`."""
    if not inject_image_prompt(tpl):
        return prompt
    return animation_prompt(scene_image_prompt, video_prompt)


def with_template_music_line(prompt: str, tpl: dict, model: str) -> str:
    """Ligne `non_diegetic_music` de MiniMax H3 : la musique de MiniMax si le template la choisit,
    sinon N/A ; aucune ligne pour un autre modèle. Écrite par le code, jamais par le LLM."""
    return with_music_line(prompt, *video_music_line(tpl, model))


def single_scene_prompt(tpl: dict, scene: dict, model: str) -> str:
    """Prompt envoyé au workflow vidéo d'une vidéo à UNE scène sans référence (v1) : prompt vidéo
    de la scène (repli : son prompt d'image), précédé du prompt d'image si le template le veut,
    puis la ligne de musique du modèle."""
    video_prompt = scene.get("video_prompt") or ""
    prompt = video_prompt or scene.get("image_prompt") or ""
    prompt = animated_prompt(tpl, scene.get("image_prompt"), video_prompt, prompt)
    return with_template_music_line(prompt, tpl, model)


# -----------------------------
# SORTIE
# -----------------------------

# Vidéos : plusieurs centaines de Mo, ComfyUI écrit en continu — une seule mesure stable ne suffit
# pas. On exige STABLE_CHECKS mesures consécutives identiques espacées de STABLE_INTERVAL secondes,
# puis un délai de sécurité avant de toucher au fichier.
STABLE_CHECKS = 5
STABLE_INTERVAL = 1.0
POST_STABLE_WAIT = 2.0


def find_stable_output(pattern: str, prompt_done) -> Optional[str]:
    """Sortie mp4 de ComfyUI (`pattern`, glob) une fois STABLE. `prompt_done` : la fin d'exécution
    du prompt est signalée (`wait_comfyui_prompt_done`) ; faux ou None : rien n'est scanné (le
    prompt a échoué ou dépassé le délai) et la fonction rend None."""
    output_file_temp = None
    # Le prompt est terminé (fichier final écrit) : la boucle trouve le mp4 au 1er tour.
    for _ in range(1000 if prompt_done else 0):
        files = glob.glob(pattern)
        if files:
            candidate = max(files, key=os.path.getmtime)
            stable_count = 0
            last_size = -1

            for _ in range(STABLE_CHECKS * 10):
                try:
                    size = os.path.getsize(candidate)
                except OSError:
                    stable_count = 0
                    last_size = -1
                    time.sleep(STABLE_INTERVAL)
                    continue

                if size > 0 and size == last_size:
                    stable_count += 1
                    _log("DBG", f"Stabilité vidéo {stable_count}/{STABLE_CHECKS} ({size / 1024 / 1024:.1f} Mo)")
                    if stable_count >= STABLE_CHECKS:
                        _log("DBG", f"Fichier stable — attente de sécurité ({POST_STABLE_WAIT}s)...")
                        time.sleep(POST_STABLE_WAIT)
                        output_file_temp = candidate
                        break
                else:
                    if size != last_size and last_size != -1:
                        _log("DBG", f"Taille en cours : {size / 1024 / 1024:.1f} Mo")
                    stable_count = 0

                last_size = size
                time.sleep(STABLE_INTERVAL)

            if output_file_temp:
                break
        time.sleep(1)
    return output_file_temp
