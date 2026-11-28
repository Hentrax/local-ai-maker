# generation/comfy_client.py
"""
Client ComfyUI : préparer un workflow, l'envoyer, attendre sa fin.

Sans lanceur ni coordination (LocalCompute) : stdlib + `requests` + `core.log_utils`
seulement, pour être partagé avec une application qui pilote un ComfyUI déjà lancé.
Le lancement, la réutilisation et l'arrêt du moteur restent dans `generation/comfyui.py`,
qui ré-exporte tout ce module (les appelants et les tests ne changent pas).
"""
import glob
import json
import os
import random
import subprocess
import time
from typing import Optional

import requests

from core.log_utils import make_logger

_log = make_logger("GEN")

# Injoignabilité HTTP continue (en secondes) au-delà de laquelle ComfyUI est
# considéré crashé quand aucun proc n'est disponible (instance réutilisée).
UNREACHABLE_TIMEOUT_S = 30


MAX_SEED = 9223372036854775807


def fill_workflow(workflow, replacements: dict, *, seeds: str = "image", size=None,
                  max_seed: int = MAX_SEED, seed: int | None = None) -> None:
    """Prépare un workflow ComfyUI pour UNE génération, en place.

    `replacements` : valeur-marqueur → valeur (`PROMPT_TO_MODIFY`,
    `OUTPUT_FILENAME_PLACEHOLDER`, `INPUT_IMAGE_PLACEHOLDER`…). Un marqueur absent
    du dict reste tel quel : l'appelant n'y met que ce qu'il fournit.

    `seeds` — les deux familles de workflows ne tirent pas leurs graines pareil :
      - "image" : toute entrée `seed` / `noise_seed` d'un nœud ;
      - "video" : `noise_seed` des nœuds de sampling, plus le seed de l'enhancer de
        prompt LTX2 (`sampling_mode.seed`, figé à 0 dans le workflow → réécritures
        identiques d'un run à l'autre).

    `size` = (largeur, hauteur) : imposée aux nœuds latents (ceux qui portent
    `width`, `height` et `batch_size`). None : dimensions du workflow gardées — en
    vidéo, les forcer aux dimensions image casserait le latent.

    `seed` : None → chaque graine est tirée au hasard (comportement historique) ;
    un entier est imposé à TOUTES les entrées que `seeds` fait tirer — rejouer une
    frame, afficher la graine d'un rendu.
    """
    def draw():
        return seed if seed is not None else random.randint(1, max_seed)

    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str):
                    if v in replacements:
                        obj[k] = replacements[v]
                else:
                    walk(v)
            inp = obj.get("inputs", {})
            if seeds == "video":
                if obj.get("class_type") in ("KSampler", "KSamplerAdvanced", "RandomNoise"):
                    obj["inputs"]["noise_seed"] = draw()
                if "sampling_mode.seed" in inp:
                    obj["inputs"]["sampling_mode.seed"] = draw()
            elif isinstance(inp, dict):
                if "seed" in inp:
                    inp["seed"] = draw()
                if "noise_seed" in inp:
                    inp["noise_seed"] = draw()
            if size is not None and isinstance(inp, dict)                     and all(x in inp for x in ("width", "height", "batch_size")):
                inp["width"], inp["height"] = size
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(workflow)


# Marqueurs d'un workflow qui reçoit PLUSIEURS images (composition de la frame 0 d'un personnage à
# LoRA, §5.28 SH17) : un `LoadImage` par marqueur, relié à l'entrée `ref_images.ref_image_{k-1}` du
# nœud H3. Le nombre d'images varie d'une vidéo à l'autre : ceux qu'on ne fournit pas sont RETIRÉS du
# graphe avec leur entrée (un fichier introuvable ferait échouer le prompt), comme
# `video.drop_unused_audio` pour l'audio.
REF_IMAGE_MAX = 9


def ref_image_marker(k: int) -> str:
    return f"REF_IMAGE_{k}_PLACEHOLDER"


def needs_ref_images(workflow: dict) -> bool:
    """Le workflow attend-il des images sur ses marqueurs `REF_IMAGE_k_PLACEHOLDER` ?"""
    return ref_image_marker(1) in json.dumps(workflow)


def fill_ref_images(workflow: dict, names: list[str]) -> int:
    """Pose `names` (fichiers DÉJÀ dans ComfyUI/input, `<Picture 1>` = names[0]…) sur les marqueurs
    `REF_IMAGE_k_PLACEHOLDER` et retire les marqueurs non fournis. Rend le nombre d'images posées.

    Lève `RuntimeError` si le workflow n'a pas assez de marqueurs : une image ignorée en silence
    donnerait une composition fausse sans rien dire."""
    nodes = workflow.get("prompt", workflow)
    if len(names) > REF_IMAGE_MAX:
        raise RuntimeError(f"{len(names)} images fournies ; le workflow en accepte {REF_IMAGE_MAX}.")
    loaders = {}
    for node_id, node in nodes.items():
        if isinstance(node, dict) and node.get("class_type") == "LoadImage":
            marker = (node.get("inputs") or {}).get("image")
            for k in range(1, REF_IMAGE_MAX + 1):
                if marker == ref_image_marker(k):
                    loaders[k] = node_id
    missing = [k for k in range(1, len(names) + 1) if k not in loaders]
    if missing:
        raise RuntimeError(
            f"Ce workflow n'a pas de marqueur {ref_image_marker(missing[0])} : il ne reçoit que "
            f"{len(loaders)} image(s), {len(names)} fournie(s).")
    removed = set()
    for k, node_id in loaders.items():
        if k <= len(names):
            nodes[node_id]["inputs"]["image"] = names[k - 1]
        else:
            nodes.pop(node_id)
            removed.add(str(node_id))
    _drop_dependents(nodes, removed)
    return len(names)


# Nœuds qu'on retire d'une chaîne en reliant leurs consommateurs à cette entrée : un maillon
# `ReferenceLatent` sans image laisse passer le conditionnement du maillon précédent.
_PASS_THROUGH = {"ReferenceLatent": "conditioning"}


def _drop_dependents(nodes: dict, removed: set) -> None:
    """Retire ce qui dépendait des nœuds `removed`, de proche en proche.

    Une entrée à point (`ref_images.ref_image_3`, emplacement facultatif d'un nœud
    autogrow) est seulement effacée ; un autre nœud qui perd une entrée part en entier
    (mise à l'échelle, encodage d'une image absente) — et un maillon de `_PASS_THROUGH`
    est court-circuité : ses consommateurs reprennent son entrée de passage."""
    links = lambda v: isinstance(v, list) and len(v) == 2 and str(v[0]) in removed  # noqa: E731
    changed = True
    while changed:
        changed = False
        for node_id in list(nodes):
            node = nodes[node_id]
            inputs = node.get("inputs") if isinstance(node, dict) else None
            if not isinstance(inputs, dict):
                continue
            for key in [k for k, v in inputs.items() if "." in k and links(v)]:
                del inputs[key]
            lost = [k for k, v in inputs.items() if links(v)]
            if not lost:
                continue
            through = _PASS_THROUGH.get(node.get("class_type"))
            if through and through not in lost and isinstance(inputs.get(through), list):
                source = inputs[through]
                for other in nodes.values():
                    other_inputs = other.get("inputs") if isinstance(other, dict) else None
                    if isinstance(other_inputs, dict):
                        for k, v in other_inputs.items():
                            if isinstance(v, list) and len(v) == 2 and str(v[0]) == str(node_id):
                                other_inputs[k] = list(source)
            nodes.pop(node_id)
            removed.add(str(node_id))
            changed = True


def post_prompt(server_url: str, workflow: dict) -> str:
    """Envoie un workflow à ComfyUI et rend son `prompt_id`.

    Point UNIQUE d'envoi, parce que `raise_for_status()` nu jette le corps de la
    réponse — et c'est là que ComfyUI dit POURQUOI il refuse : nœud inconnu
    (pack non installé), fichier de modèle absent, entrée manquante
    (`error` + `node_errors`). Sans lui, tout refus se lit « 400 Bad Request »,
    et un workflow dont un nœud n'est pas installé ne se distingue pas d'une
    panne réseau. Même leçon que `_check` côté Meta (§5.6 Pb6sexies).

    Le type d'exception reste `requests.HTTPError` : les appelants qui le
    rattrapent n'ont rien à changer.
    """
    resp = requests.post(f"{server_url}/prompt", json=workflow, timeout=30)
    if resp.status_code >= 400:
        detail = resp.text
        try:
            body = resp.json()
            reasons = [(body.get("error") or {}).get("message", "")]
            for node_id, node in (body.get("node_errors") or {}).items():
                for err in node.get("errors") or []:
                    reasons.append(f"[{node_id} {node.get('class_type', '')}] "
                                   f"{err.get('message', '')} {err.get('details', '')}".strip())
            detail = " | ".join(r for r in reasons if r) or detail
        except ValueError:
            pass
        _log("FAIL", f"ComfyUI refuse le workflow ({resp.status_code}) : {detail[:600]}")
    resp.raise_for_status()
    return resp.json()["prompt_id"]


def try_post_prompt(server_url: str, workflow: dict) -> Optional[str]:
    """`post_prompt` pour les appelants qui SAUTENT l'élément au lieu d'échouer.

    Rend le `prompt_id`, ou None si ComfyUI a refusé — le refus est déjà journalisé
    avec sa raison par `post_prompt` (nœud absent, modèle manquant). Existe pour que
    ces appelants n'aient pas à refaire un `requests.post` nu, qui ne dit jamais
    POURQUOI ComfyUI refuse.
    """
    try:
        return post_prompt(server_url, workflow)
    except Exception as exc:
        _log("WARN", f"ComfyUI a refusé le workflow : {exc}")
        return None


def _wait_comfyui_output(pattern: str, max_iterations: int = 400,
                         server_url: Optional[str] = None,
                         prompt_id: Optional[str] = None) -> Optional[str]:
    """Poll un dossier ComfyUI output pour le pattern donné.
    Retourne le chemin du fichier stable (10 mesures consécutives de taille
    identique espacées de 0.1s), ou None si timeout.

    Si server_url ET prompt_id sont fournis, attend d'abord la fin d'exécution
    du prompt via /history AVANT de scanner : la stabilité de taille seule peut
    copier un stub ouvert (cf. wait_comfyui_prompt_done / video_19203). Retourne
    None si le prompt échoue ou timeout.
    """
    if server_url and prompt_id:
        if not wait_comfyui_prompt_done(server_url, prompt_id, timeout_s=max_iterations):
            return None
    for _ in range(max_iterations):
        files = glob.glob(pattern)
        if files:
            candidate = max(files, key=os.path.getmtime)
            last_size = -1
            for _ in range(10):
                size = os.path.getsize(candidate)
                if size == last_size:
                    return candidate
                last_size = size
                time.sleep(0.1)
        time.sleep(1)
    return None


def wait_comfyui_prompt_done(server_url: str, prompt_id: str, timeout_s: float,
                             proc: Optional[subprocess.Popen] = None) -> Optional[bool]:
    """Attend la fin d'exécution d'un prompt via GET /history/{prompt_id}.

    Retourne True (succès), False (erreur d'exécution / crash ComfyUI) ou None
    (timeout). Tant que True n'est pas rendu, il ne faut PAS toucher aux fichiers
    de sortie : ComfyUI peut tenir un stub ouvert pendant tout le calcul. Une
    fois `status.completed` vrai, tous les fichiers sont entièrement écrits
    et fermés (fin de la race de copie — précédent : LTX SaveVideo gardait un
    stub ftyp de 48 o ouvert pendant le decode audio ~334 s, la boucle de
    stabilité de taille le copiait avant l'écriture réelle, cf. video_19203).

    Détection de crash : une exception C-level ("Fatal Python error: Aborted")
    tue tout le process ComfyUI, thread HTTP compris. `proc` (si fourni)
    permet une détection immédiate via poll() ; sinon (instance réutilisée) on
    se rabat sur l'injoignabilité HTTP prolongée. Le thread HTTP tournant
    indépendamment du sampling, une injoignabilité soutenue = process mort,
    pas un calcul en cours. Sans ça, la boucle poll /history pendant tout le
    timeout (jusqu'à 30 min en vidéo) au lieu de rendre la main (précédent :
    crash LTX du 13/07/2026, worker bloqué 12 min).
    """
    deadline = time.time() + timeout_s
    first_error_at = None
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            _log("FAIL", f"ComfyUI s'est arrêté (code retour {proc.returncode}) — "
                         f"prompt {prompt_id} avorté.")
            return False
        try:
            r = requests.get(f"{server_url}/history/{prompt_id}", timeout=10)
            if r.status_code == 200:
                first_error_at = None
                entry = r.json().get(prompt_id)
                if entry:
                    status = entry.get("status", {})
                    if status.get("completed") or status.get("status_str") == "success":
                        return True
                    if status.get("status_str") == "error":
                        return False
        except requests.RequestException:
            # Seuil temporel, pas un compteur d'erreurs : un timeout gèle chaque
            # tentative à 10s, donc « 30 erreurs » = ~5 min avant détection quand
            # le process crashé fige le socket (WerFault) au lieu de le fermer
            # (RST instantané). On mesure l'injoignabilité continue en secondes —
            # un ComfyUI sain répond /history en <10s même en plein sampling (le
            # thread HTTP tourne indépendamment), donc 30s continu = process mort.
            now = time.time()
            if first_error_at is None:
                first_error_at = now
            elif now - first_error_at > UNREACHABLE_TIMEOUT_S:
                _log("FAIL", f"ComfyUI injoignable depuis >{UNREACHABLE_TIMEOUT_S}s — "
                             f"process probablement crashé, prompt {prompt_id} avorté.")
                return False
        time.sleep(1)
    return None
