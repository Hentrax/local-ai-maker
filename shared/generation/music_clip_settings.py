"""Réglages `music_clip` d'un template (§5.2bis G13) : lecture normalisée, test, nombre de plans.

Fonctions PURES, sans import lourd (ni `generation.video` ni ComfyUI) : `generation/prompt_fields` les
lit pour dériver les champs d'un template. Ré-exportées par `generation/music_clip`, qui reste le point
d'entrée des appelants.
"""

# Tolérance sur « l'extrait est un multiple de la durée d'un plan ».
_EPS = 1e-3


def settings_of(tpl: dict | None) -> dict | None:
    """Réglages `music_clip` d'un template ou d'un job, normalisés — None si la
    structure n'est pas un clip musical (pas de source)."""
    raw = (tpl or {}).get("music_clip")
    if not isinstance(raw, dict) or not str(raw.get("source") or "").strip():
        return None
    def _num(key, default=0.0):
        try:
            return max(0.0, float(raw.get(key) or default))
        except (TypeError, ValueError):
            return default
    return {"source": str(raw["source"]).strip(), "start_s": _num("start_s"),
            "total_s": _num("total_s"), "plan_s": _num("plan_s")}


def is_music_clip(tpl: dict | None) -> bool:
    return settings_of(tpl) is not None


def plan_count(total_s: float, plan_s: float) -> int:
    """Nombre de plans d'un extrait — 0 si l'extrait n'est pas un multiple entier
    (et non nul) de la durée d'un plan."""
    if plan_s <= 0 or total_s <= 0:
        return 0
    n = round(total_s / plan_s)
    return n if n >= 1 and abs(n * plan_s - total_s) < _EPS else 0
