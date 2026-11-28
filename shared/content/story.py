import json
import os
from core.file_lock import (
    CorruptJsonError, FileLock, atomic_write_json, open_shared, quarantine_corrupt,
)


# Marqueur posé sur le story JSON d'une publication rendue à Valider par le contrôle de cohérence
# (raison, horaire d'origine) : lu par la liste de Valider (« ⛔ Revenues du contrôle », en tête) et
# par la fiche. Écrit par `histoire/caption_check` (§5.22 H17).
CHECK_RETURNED_KEY = "check_returned"


def update_story_json(path: str, updates: dict) -> dict:
    """Read-modify-write atomique sur un fichier story_{i}.json."""
    with FileLock(path):
        try:
            # open_shared, jamais open() : le verrou n'empêche que les écrivains
            # qui le prennent — un lecteur ordinaire, lui, interdirait à
            # `atomic_write_json` de remplacer le fichier (WinError 5).
            with open_shared(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        except json.JSONDecodeError as e:
            data = None
            reason = str(e)
        if data is None or not isinstance(data, dict):
            # Réécrire `updates` seul remplacerait la publication entière par un
            # JSON partiel : on refuse, après en avoir gardé une copie (F21).
            copy = quarantine_corrupt(path, reason if data is None else "racine non objet")
            raise CorruptJsonError(f"{os.path.basename(path)} illisible — non réécrit "
                                   f"(copie : {copy})")
        data.update(updates)
        atomic_write_json(path, data)
    return data


def read_image_prompt(story: dict) -> str:
    """image_prompt d'un post, quel que soit son format. "" si absent.

    Source unique : le champ n'est à la racine que pour un post image — un carousel
    le range dans `slides[]`, un reel dans `segments[]`, une vidéo dans `scenes[]`. Sans le repli
    reel, le job `music_prompt` (et le pré-remplissage du panneau musique) sortait
    vide sur tout reel, annulant la cascade musique sans message dans l'UI.
    """
    prompt = (story.get("image_prompt") or "").strip()
    if not prompt:
        for key in ("slides", "segments", "scenes"):
            items = story.get(key) or []
            if items:
                prompt = (items[0].get("image_prompt") or "").strip()
                if prompt:
                    break
    return prompt


def read_story_json(path: str) -> dict | None:
    """Lecture safe d'un story_{i}.json. Retourne None si fichier absent ou invalide."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open_shared(path) as f:
            return json.load(f)
    except Exception:
        return None
