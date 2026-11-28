# generation/video_loop.py
"""
Boucle sans couture de la vidéo d'un post (CLAUDE.md §5.20).

Deux effets EXCLUSIFS, appliqués après le rendu ComfyUI et AVANT tout mux
musique :
  - « crossfade » : la fin est fondue par-dessus le début  → durée − fondu ;
  - « pingpong »  : la vidéo est suivie de son miroir      → durée × 2.

Les deux suppriment le saut visuel au rebouclage automatique d'Instagram, où se
joue l'essentiel de la rétention d'un clip de 5-10 s.

INVARIANT — la boucle est appliquée à `video_XXX.mp4` AVANT que `plan_cascade`
ne lise `get_mp4_duration` pour dimensionner la musique. La durée de la musique
suit donc la vidéo transformée **par construction** : il n'y a pas de second
calcul de durée à tenir synchronisé entre la cascade et le chemin post-hoc
(§5.14). Ne jamais déplacer la transformation après l'enqueue de la musique.

Ajouter un type de boucle = une entrée `LOOP_KINDS` + une branche dans
`_filter_chains`. Ne jamais retoucher une branche existante pour en ajouter une :
c'est ce qui rend le retour arrière réel (même règle que les transitions de reel,
§5.7 R9).
"""
import os
import shutil
import subprocess

from core.pipeline_settings import ffmpeg_path
from content.paths import (
    get_mp4_duration, video_has_audio_stream,
    video_path, story_path, source_video_path, loop_tmp_path,
)
from content.story import update_story_json
from core.file_lock import replace_file_with_retry
from core.log_utils import make_logger

_log = make_logger("GEN")


# Types de boucle : id → libellé UI. L'id est stocké dans le template GEN_N,
# porté par le job vidéo, et écrit dans le story JSON (clé `video_loop`).
LOOP_KINDS = {
    "crossfade": "Crossfade",
    "pingpong":  "Ping-pong",
}

DEFAULT_CROSSFADE_S = 0.5
MIN_CROSSFADE_S     = 0.1
# Le fondu mange de la durée utile : au-delà d'un tiers du clip il ne reste plus
# de corps net entre deux fondus. Borne haute appliquée en silence.
_MAX_CROSSFADE_RATIO = 1 / 3


def clamp_crossfade(crossfade_s: float, duration: float) -> float:
    """Fondu effectivement applicable à un clip de `duration` secondes."""
    return max(MIN_CROSSFADE_S, min(float(crossfade_s), duration * _MAX_CROSSFADE_RATIO))


def predicted_duration(duration: float, kind: str, crossfade_s: float = DEFAULT_CROSSFADE_S) -> float:
    """Durée du clip après application de `kind` — pour l'affichage UI uniquement.

    La valeur qui fait foi reste la durée RÉELLE relue sur le mp4 transformé
    (`get_mp4_duration`) : c'est elle qui dimensionne la musique.
    """
    if duration <= 0 or kind not in LOOP_KINDS:
        return duration
    if kind == "pingpong":
        return duration * 2
    return duration - clamp_crossfade(crossfade_s, duration)


def current_loop(story: dict) -> str:
    """Type de boucle appliqué à la vidéo du post — "" si aucune."""
    kind = ((story or {}).get("video_loop") or "").strip()
    return kind if kind in LOOP_KINDS else ""


def current_crossfade(story: dict) -> float:
    """Durée de fondu enregistrée sur le post, ou le défaut."""
    try:
        return float((story or {}).get("video_loop_crossfade_s") or DEFAULT_CROSSFADE_S)
    except (TypeError, ValueError):
        return DEFAULT_CROSSFADE_S


# ---------------------------------------------------------------------------
# Filtres FFmpeg
# ---------------------------------------------------------------------------

def _filter_chains(kind: str, duration: float, fade: float, has_audio: bool):
    """(chaînes filter_complex, maps) pour le type de boucle demandé."""

    if kind == "pingpong":
        chains = [
            "[0:v]split[pp_a][pp_b]",
            # `reverse` réémet la dernière frame en tête : sans ce trim elle
            # apparaîtrait deux fois au retournement (micro-freeze visible).
            # Reste une frame doublée à la jonction de boucle (fin du miroir =
            # frame 0 = début du clip suivant) : elle tombe sur l'autre point de
            # retournement, où la vitesse du mouvement est nulle — imperceptible.
            "[pp_b]reverse,trim=start_frame=1,setpts=PTS-STARTPTS[pp_r]",
            "[pp_a][pp_r]concat=n=2:v=1[v]",
        ]
        maps = ["[v]"]
        if has_audio:
            # L'audio n'est pas trimmé d'une frame comme la vidéo → ~33 ms de
            # décalage cumulé en fin de miroir, inaudible sur de l'ambiance.
            chains += [
                "[0:a]asplit[pp_c][pp_d]",
                "[pp_d]areverse[pp_ar]",
                "[pp_c][pp_ar]concat=n=2:v=0:a=1[a]",
            ]
            maps.append("[a]")
        return chains, maps

    if kind == "crossfade":
        body_end = duration - fade
        chains = [
            "[0:v]split=3[cf_h][cf_m][cf_t]",
            f"[cf_h]trim=0:{fade:.4f},setpts=PTS-STARTPTS[cf_head]",
            f"[cf_t]trim={body_end:.4f}:{duration:.4f},setpts=PTS-STARTPTS[cf_tail]",
            # La queue s'efface sous le début : à T=0 on voit exactement la frame
            # `body_end` (donc raccord parfait avec la fin du corps), à T=fade
            # exactement la frame `fade`. C'est ce qui rend le bouclage invisible.
            f"[cf_tail][cf_head]blend=all_expr='A*(1-T/{fade:.4f})+B*(T/{fade:.4f})'[cf_xf]",
            f"[cf_m]trim={fade:.4f}:{body_end:.4f},setpts=PTS-STARTPTS[cf_rest]",
            # ORDRE : corps PUIS fondu — jamais l'inverse. La frame 0 du fichier
            # est la miniature Instagram (même invariant que §5.7 R7). Fondu en
            # tête, elle valait `src(D − fondu)` : la toute dernière frame du
            # clip, celle qui a le plus dérivé de l'image source en i2v. Ici elle
            # vaut `src(fondu)`, l'optimum : le flux entrant du fondu doit
            # atterrir sur la frame de out(0), donc out(0) = src(a) avec un
            # entrant src(a − fondu … a) — d'où a ≥ fondu, src(0) inatteignable.
            "[cf_rest][cf_xf]concat=n=2:v=1[v]",
        ]
        maps = ["[v]"]
        if has_audio:
            chains += [
                "[0:a]asplit=3[cf_ah][cf_am][cf_at]",
                f"[cf_ah]atrim=0:{fade:.4f},asetpts=PTS-STARTPTS[cf_ahead]",
                f"[cf_at]atrim={body_end:.4f}:{duration:.4f},asetpts=PTS-STARTPTS[cf_atail]",
                f"[cf_atail][cf_ahead]acrossfade=d={fade:.4f}[cf_axf]",
                f"[cf_am]atrim={fade:.4f}:{body_end:.4f},asetpts=PTS-STARTPTS[cf_arest]",
                # Même ordre que la vidéo, sans quoi l'audio dérive d'un `fondu`.
                "[cf_arest][cf_axf]concat=n=2:v=0:a=1[a]",
            ]
            maps.append("[a]")
        return chains, maps

    raise ValueError(f"type de boucle inconnu : {kind!r}")


def apply_loop(src: str, dst: str, kind: str, crossfade_s: float = DEFAULT_CROSSFADE_S) -> None:
    """Écrit dans `dst` la version bouclée de `src`. Lève si ffmpeg échoue.

    Transformation pure src → dst (jamais en place) : c'est l'appelant qui gère
    la sauvegarde et le remplacement atomique.
    """
    duration = get_mp4_duration(src) or 0.0
    if duration <= 0:
        raise ValueError(f"durée illisible, boucle impossible : {src}")

    fade = clamp_crossfade(crossfade_s, duration)
    chains, maps = _filter_chains(kind, duration, fade, video_has_audio_stream(src))

    ffmpeg = ffmpeg_path()
    cmd = [ffmpeg, "-y", "-i", src, "-filter_complex", ";".join(chains)]
    for m in maps:
        cmd += ["-map", m]
    cmd += [
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    ]
    if len(maps) > 1:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    cmd.append(dst)

    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        raise RuntimeError(f"ffmpeg (boucle {kind}) a échoué : {(r.stdout or '')[-800:]}")

    _log("OK", f"Boucle {kind} appliquée ({duration:.2f}s → "
                f"{predicted_duration(duration, kind, fade):.2f}s)")


# ---------------------------------------------------------------------------
# Orchestration (source unique cascade ↔ postprod, §5.14)
# ---------------------------------------------------------------------------

def set_loop(base_dir: str, idx: int, kind: str,
             crossfade_s: float = DEFAULT_CROSSFADE_S) -> bool:
    """Pose, change ou retire la boucle de `video_XXX.mp4`. True si traité.

    Rendue depuis la source figée (`sourcevideo_XXX.mp4`) et inscrite dans la
    recette de post-production : un rebuild ultérieur (musique, karaoké, clôture)
    la rejoue de lui-même. Appelée par l'assemblage, AVANT que la cascade ne lise
    la durée du mp4 pour la musique (§5.20 VL2). Plus aucune copie intermédiaire :
    la source et la recette suffisent à tout reconstruire.
    """
    from generation.postprocess import set_effect

    vid, source = video_path(base_dir, idx), source_video_path(base_dir, idx)
    if not os.path.exists(vid) or not os.path.exists(source):
        return False
    kind = (kind or "").strip()
    tmp = loop_tmp_path(base_dir, idx)
    try:
        if kind:
            apply_loop(source, tmp, kind, crossfade_s)
        else:
            shutil.copy2(source, tmp)
        replace_file_with_retry(tmp, vid, label="boucle")
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
    set_effect(base_dir, idx, "loop", {"enabled": bool(kind), "kind": kind,
                                       "crossfade_s": float(crossfade_s)})
    update_story_json(story_path(base_dir, idx), {
        "video_loop":             kind or None,
        "video_loop_crossfade_s": float(crossfade_s) if kind else None,
    })
    return True
