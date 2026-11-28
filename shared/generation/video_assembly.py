"""Assemblage FFmpeg réutilisable des vidéos finales."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile

from core.pipeline_settings import ffmpeg_path
from core.file_lock import replace_file_with_retry
from core.log_utils import make_logger

_log = make_logger("GEN")


# ── Raccords d'une chaîne (§5.2bis G11) ───────────────────────────────────────
# Le clip qui arrive se fige sur sa dernière image, et celui qui repart tient la
# MÊME image un instant avant de bouger. Mesuré sur deux publications : 0,7 à 1,4 s
# d'image arrêtée avant la coupe, 0,4 à 0,7 s après — un gel visible à chaque
# raccord. Ces bords immobiles sont détectés et retirés à l'assemblage.
STATIC_NOISE = 0.012          # tolérance de `freezedetect` : « quasi immobile »
STATIC_MIN_S = 0.1
EDGE_MARGIN_S = 0.08          # deux images gardées de chaque côté du raccord
MAX_HEAD_TRIM_S = 1.5
MAX_TAIL_TRIM_S = 2.5
MIN_KEPT_S = 2.0              # un clip n'est jamais rogné en dessous
# Un clip qui arrive encore en mouvement ne finit pas exactement sur l'image d'où
# le suivant repart (pose, couleurs) : un fondu enchaîné court couvre l'écart.
JUNCTION_CROSSFADE_S = 0.12
# Un bord « immobile » ne l'est pas vraiment : le clip dérive lentement vers son
# image d'arrêt, puis s'en éloigne lentement. Le COUPER faisait sauter l'image
# (mesuré sur une publication : similarité 0,48 entre les deux points de coupe,
# contre 0,94 entre la vraie dernière image et la vraie première). Il est donc
# ACCÉLÉRÉ : toute la dérive est jouée, en ce temps-là, et le raccord reste à la
# vraie jointure des deux clips.
JUNCTION_EDGE_S = 0.15
_STREAM_MARGIN_S = 0.05      # le flux décodé peut être plus court que le conteneur

_FREEZE_RE = re.compile(r"freeze_(start|end): ([0-9.]+)")


def parse_freezes(log: str) -> list[tuple[float, float | None]]:
    """Segments immobiles lus dans la sortie de `freezedetect`. Le dernier n'a pas
    de fin quand l'image reste figée jusqu'au bout du fichier."""
    out: list[tuple[float, float | None]] = []
    for kind, value in _FREEZE_RE.findall(log or ""):
        if kind == "start":
            out.append((float(value), None))
        elif out and out[-1][1] is None:
            out[-1] = (out[-1][0], float(value))
    return out


def static_edges_from(freezes: list, duration: float) -> tuple[float, float]:
    """(début, fin) immobiles d'un clip, en secondes à retirer. Seuls comptent les
    segments qui TOUCHENT un bord ; des segments contigus n'en font qu'un."""
    if not freezes or duration < MIN_KEPT_S:
        return 0.0, 0.0
    spans = [(start, duration if end is None else end) for start, end in freezes]
    head = 0.0
    for start, end in spans:
        if start > head + 0.05:
            break
        head = end
    tail_start = duration
    if spans[-1][1] >= duration - 0.1:
        for start, end in reversed(spans):
            if end < tail_start - 0.05:
                break
            tail_start = start
    head = min(max(0.0, head - EDGE_MARGIN_S), MAX_HEAD_TRIM_S)
    tail = min(max(0.0, duration - tail_start - EDGE_MARGIN_S), MAX_TAIL_TRIM_S)
    if duration - head - tail < MIN_KEPT_S:
        return 0.0, 0.0
    return head, tail


def static_edges(path: str) -> tuple[float, float]:
    """Bords immobiles d'un clip (`freezedetect`). (0, 0) si la mesure échoue : un
    raccord non rogné vaut mieux qu'un assemblage qui tombe."""
    from content.paths import get_mp4_duration

    duration = get_mp4_duration(path)
    if not duration:
        return 0.0, 0.0
    try:
        result = subprocess.run(
            [ffmpeg_path(), "-hide_banner", "-i", os.path.abspath(path),
             "-vf", f"freezedetect=n={STATIC_NOISE}:d={STATIC_MIN_S}", "-an", "-f", "null", "-"],
            capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return 0.0, 0.0
    return static_edges_from(parse_freezes(result.stderr), duration)


def inner_trims(edges: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Rognage d'une chaîne : seuls les bords INTÉRIEURS partent. L'immobilité
    voulue de l'ouverture et la fin de la dernière vidéo restent."""
    last = len(edges) - 1
    return [(head if i > 0 else 0.0, tail if i < last else 0.0)
            for i, (head, tail) in enumerate(edges)]


def junction_trims(video_paths: list[str]) -> list[tuple[float, float]]:
    trims = inner_trims([static_edges(path) for path in video_paths])
    _log("INFO", "Raccords : bords lents accélérés (début, fin) — "
                 + ", ".join(f"({head:.2f} s, {tail:.2f} s)" for head, tail in trims))
    return trims


def concat_filters(count: int, trims: list | None = None, durations: list | None = None,
                   crossfade_s: float = 0.0) -> list[str]:
    """Graphe de filtres de la concaténation.

    `trims` : (début, fin) lents de chaque clip. Chaque bord plus long que
    `JUNCTION_EDGE_S` est ACCÉLÉRÉ pour tenir en ce temps-là — toutes ses images
    sont jouées, le raccord reste à la vraie jointure ; le son garde la part du bord
    la plus proche du corps du clip. `crossfade_s` > 0 : fondu enchaîné court à la
    jointure, image (`xfade`) et son (`acrossfade`). Sans `trims` : coupes franches."""
    trimmed = bool(trims and durations and all(durations))
    filters, lengths = [], []
    scale = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
             "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30")
    for i in range(count):
        if not trimmed:
            filters.append(f"[{i}:v]{scale}[v{i}]")
            filters.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo[a{i}]")
            continue
        end = durations[i] - _STREAM_MARGIN_S
        head = trims[i][0] if trims[i][0] > JUNCTION_EDGE_S else 0.0
        tail = trims[i][1] if trims[i][1] > JUNCTION_EDGE_S else 0.0
        # (début, fin, facteur d'accélération) de chaque morceau du clip.
        parts = [(0.0, head, head / JUNCTION_EDGE_S)] if head else []
        parts.append((head, end - tail, 1.0))
        if tail:
            parts.append((end - tail, end, tail / JUNCTION_EDGE_S))
        labels = [f"p{i}_{k}" for k in range(len(parts))]
        if len(parts) > 1:
            filters.append(f"[{i}:v]split={len(parts)}" + "".join(f"[s{label}]" for label in labels))
        for label, (start, stop, speed) in zip(labels, parts):
            source = f"[s{label}]" if len(parts) > 1 else f"[{i}:v]"
            filters.append(f"{source}trim=start={start:.3f}:end={stop:.3f},"
                           f"setpts=(PTS-STARTPTS)/{speed:.4f}[{label}]")
        joined = "".join(f"[{label}]" for label in labels)
        merge = f"{joined}concat=n={len(parts)}:v=1:a=0," if len(parts) > 1 else joined
        filters.append(f"{merge}{scale},settb=AVTB[v{i}]")
        audio_start = head - JUNCTION_EDGE_S if head else 0.0
        audio_end = end - tail + (JUNCTION_EDGE_S if tail else 0.0)
        filters.append(f"[{i}:a]atrim=start={audio_start:.3f}:end={audio_end:.3f},"
                       f"asetpts=PTS-STARTPTS,aresample=44100,aformat=channel_layouts=stereo[a{i}]")
        lengths.append(audio_end - audio_start)

    if trimmed and crossfade_s > 0 and min(lengths) > 2 * crossfade_s:
        video, audio, total = "v0", "a0", lengths[0]
        for i in range(1, count):
            last = i == count - 1
            out_v, out_a = ("v" if last else f"x{i}"), ("a" if last else f"y{i}")
            filters.append(f"[{video}][v{i}]xfade=transition=fade:duration={crossfade_s:.3f}:"
                           f"offset={total - crossfade_s:.3f}[{out_v}]")
            filters.append(f"[{audio}][a{i}]acrossfade=d={crossfade_s:.3f}[{out_a}]")
            video, audio = out_v, out_a
            total += lengths[i] - crossfade_s
        return filters
    streams = "".join(f"[v{i}][a{i}]" for i in range(count))
    filters.append(streams + f"concat=n={count}:v=1:a=1[v][a]")
    return filters


def concat_videos(video_paths: list[str], output_path: str,
                  trims: list | None = None, crossfade_s: float = 0.0) -> str:
    """Concatène des clips avec image et son, après normalisation en 1080×1920/30 fps.

    `trims` (chaîne) : bords immobiles à retirer de chaque clip (`junction_trims`),
    reliés par un fondu enchaîné de `crossfade_s`."""
    if not video_paths:
        raise ValueError("Aucun clip à concaténer")
    if len(video_paths) == 1:
        copy_video(video_paths[0], output_path, "copie vidéo scène")
        return output_path

    ffmpeg = ffmpeg_path()
    durations = None
    if trims:
        from content.paths import get_mp4_duration
        durations = [get_mp4_duration(path) for path in video_paths]
    filters = concat_filters(len(video_paths), trims, durations, crossfade_s)

    fd, tmp = tempfile.mkstemp(prefix="concat_", suffix=".mp4", dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        cmd = [ffmpeg, "-y"]
        for path in video_paths:
            cmd += ["-i", os.path.abspath(path)]
        cmd += [
            "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            _log("FAIL", result.stderr[-2000:])
            raise RuntimeError("FFmpeg concat a échoué")
        replace_file_with_retry(tmp, output_path, label="concat scènes vidéo")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _log("OK", f"Concaténation {len(video_paths)} scène(s) → {output_path}")
    return output_path


# Cadre d'une vidéo verticale publiée : 1080x1920, 30 images/s (clips musicaux G13 et chantés).
VERTICAL_30FPS = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
                  "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30")


def music_clip_filters(count: int, plan_s: float) -> list[str]:
    """Graphe de filtres d'un clip musical (§5.2bis G13) : chaque plan ramené à
    EXACTEMENT `plan_s` — H3 génère un peu plus long (grille de frames), un plan
    plus court est prolongé sur sa dernière image et son son sur du silence — puis
    les plans en coupes franches, chacun avec SA bande son : H3 génère image et son
    ensemble, les lèvres suivent son audio, pas la tranche reçue (il peut sauter
    ~1 s en avance sur certaines chansons)."""
    filters = [f"[{i}:v]tpad=stop_mode=clone:stop_duration={plan_s:.3f},"
               f"trim=duration={plan_s:.3f},setpts=PTS-STARTPTS,{VERTICAL_30FPS}[v{i}]"
               for i in range(count)]
    filters += [f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo,apad,"
                f"atrim=duration={plan_s:.3f},asetpts=PTS-STARTPTS[a{i}]"
                for i in range(count)]
    filters.append("".join(f"[v{i}][a{i}]" for i in range(count))
                   + f"concat=n={count}:v=1:a=1[v][a]")
    return filters


def assemble_music_clip(video_paths: list[str], output_path: str, plan_s: float) -> str:
    """Monte les plans d'un clip musical en coupes franches, chacun avec la bande
    son que H3 a générée avec lui — seule garantie que voix et lèvres sont calées."""
    if not video_paths:
        raise ValueError("Aucun plan à monter")
    ffmpeg = ffmpeg_path()
    fd, tmp = tempfile.mkstemp(prefix="musicclip_", suffix=".mp4", dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        cmd = [ffmpeg, "-y"]
        for path in video_paths:
            cmd += ["-i", os.path.abspath(path)]
        cmd += ["-filter_complex", ";".join(music_clip_filters(len(video_paths), plan_s)),
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            _log("FAIL", result.stderr[-2000:])
            raise RuntimeError("FFmpeg montage du clip musical a échoué")
        replace_file_with_retry(tmp, output_path, label="montage clip musical")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _log("OK", f"Clip musical : {len(video_paths)} plan(s) de {plan_s:g} s → {output_path}")
    return output_path


SONG_CLIP_FPS = 24                  # cadence des plans H3 bruts (`clip.sync.FPS`)
SONG_CLIP_FADE_S = 0.6              # fondu de sortie de la chanson


def song_clip_filters(plans: list[dict], total_s: float, gain_db: float = 0.0) -> list[str]:
    """Graphe de filtres du clip musical chanté (plan CLIP_MUSICAL §5.9, §6.2).

    `plans` : un dict par plan, dans l'ordre — `trim_frames` (images coupées en tête du clip H3
    brut : le pré-roll ET le retard mesuré), `freeze_frames` (première image tenue, quand H3 est
    en avance sur le début du plan) et `duration_s` (durée EXACTE du plan, jamais corrigée : la fin
    ne bouge pas, l'enchaînement ne dérive pas). Entrées ffmpeg : les clips H3 dans l'ordre, puis la
    chanson. La vidéo est montée SANS le son de H3 ; le son est la chanson originale (début à 0),
    niveau `gain_db`, fondu en sortie.
    """
    count = len(plans)
    filters = []
    for i, plan in enumerate(plans):
        start = max(0, int(plan.get("trim_frames") or 0)) / SONG_CLIP_FPS
        freeze = max(0, int(plan.get("freeze_frames") or 0)) / SONG_CLIP_FPS
        chain = [f"trim=start={start:.5f}", "setpts=PTS-STARTPTS"]
        if freeze:
            chain.append(f"tpad=start_mode=clone:start_duration={freeze:.5f}")
        # Garde-fou : un clip un peu court est prolongé sur sa dernière image plutôt que de
        # raccourcir le plan (la chanson, elle, ne s'arrête pas).
        chain += ["tpad=stop_mode=clone:stop_duration=0.5",
                  f"trim=duration={float(plan['duration_s']):.5f}", "setpts=PTS-STARTPTS",
                  VERTICAL_30FPS]
        filters.append(f"[{i}:v]{','.join(chain)}[v{i}]")
    filters.append("".join(f"[v{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[v]")
    fade_start = max(0.0, total_s - SONG_CLIP_FADE_S)
    filters.append(
        f"[{count}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain_db:g}dB,"
        f"atrim=duration={total_s:.5f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={fade_start:.5f}:d={min(SONG_CLIP_FADE_S, total_s):.5f}[a]")
    return filters


def assemble_song_clip(plans: list[dict], song_path: str, output_path: str, total_s: float,
                       gain_db: float = 0.0) -> str:
    """Monte les plans d'un clip musical CHANTÉ (`plans` : voir `song_clip_filters`, avec `path`)
    sur la chanson originale. Contrairement au clip à extrait (`assemble_music_clip`, où la seule
    bande son calée sur les lèvres est celle de H3), le son de H3 n'est jamais gardé : c'est la
    chanson qui fait foi, les plans ont été recalés sur elle image par image."""
    if not plans:
        raise ValueError("Aucun plan à monter")
    ffmpeg = ffmpeg_path()
    fd, tmp = tempfile.mkstemp(prefix="songclip_", suffix=".mp4", dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        cmd = [ffmpeg, "-y"]
        for plan in plans:
            cmd += ["-i", os.path.abspath(plan["path"])]
        cmd += ["-i", os.path.abspath(song_path),
                "-filter_complex", ";".join(song_clip_filters(plans, total_s, gain_db)),
                "-map", "[v]", "-map", "[a]", "-t", f"{total_s:.5f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            _log("FAIL", result.stderr[-2000:])
            raise RuntimeError("FFmpeg montage du clip chanté a échoué")
        replace_file_with_retry(tmp, output_path, label="montage clip chanté")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _log("OK", f"Clip chanté : {len(plans)} plan(s), {total_s:.1f} s → {output_path}")
    return output_path


def append_closing(main_video: str, closing_video: str, output_path: str) -> str:
    """Ajoute une clôture à une vidéo, que celle-ci porte une piste audio ou non.

    Le filtre concat exige le MÊME nombre de flux dans les deux segments : mapper
    `[0:a:0]` en dur ne marchait que pour un reel (piste TTS garantie). Une vidéo
    de compte histoire sortie de wan2.2 n'a pas d'audio et la musique n'est muxée
    qu'ensuite — le concat échouait donc sur « stream not found ». Un silence
    borné à la durée du segment remplace la piste manquante ; infini, il
    empêcherait le segment de se terminer.
    """
    from content.paths import get_mp4_duration, video_has_audio_stream

    ffmpeg = ffmpeg_path()
    sources = [os.path.abspath(main_video), os.path.abspath(closing_video)]
    fd, tmp = tempfile.mkstemp(prefix="closing_", suffix=".mp4", dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        cmd = [ffmpeg, "-y"]
        for path in sources:
            cmd += ["-i", path]
        filters, labels, extra = [], [], len(sources)
        for i, path in enumerate(sources):
            if video_has_audio_stream(path):
                labels.append(f"[{i}:a:0]")
                continue
            duration = get_mp4_duration(path)
            if duration is None:
                raise RuntimeError(f"Durée illisible, silence impossible à caler : {path}")
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
            filters.append(f"[{extra}:a]atrim=duration={duration:.3f},asetpts=N/SR/TB[sil{i}]")
            labels.append(f"[sil{i}]")
            extra += 1
        filters.append(
            f"[0:v:0]{labels[0]}[1:v:0]{labels[1]}concat=n=2:v=1:a=1[v][a]"
        )
        cmd += [
            "-filter_complex", ";".join(filters),
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k", "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            _log("FAIL", result.stderr[-2000:])
            raise RuntimeError("FFmpeg concat clôture a échoué")
        replace_file_with_retry(tmp, output_path, label="ajout clôture")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _log("OK", f"Clôture concat → {output_path}")
    return output_path


def copy_video(source: str, output_path: str, label: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix="video_copy_", suffix=".mp4", dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        shutil.copy2(source, tmp)
        replace_file_with_retry(tmp, output_path, label=label)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def publish_video(source: str, output_path: str, label: str) -> None:
    """Publie un MP4 prêt à servir, atomiquement et optimisé pour le seek.

    ComfyUI peut placer l'index MP4 en fin de fichier. Le remux sans réencodage
    le déplace en tête (`faststart`) ; le navigateur peut alors ouvrir et seek
    sans d'abord lire la fin du média. Si FFmpeg refuse un flux atypique, la
    sortie reste tout de même publiée de façon atomique.
    """
    fd, tmp = tempfile.mkstemp(prefix="video_publish_", suffix=".mp4",
                               dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        cmd = [
            ffmpeg_path(), "-y", "-i", os.path.abspath(source),
            "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            "-movflags", "+faststart", tmp,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            replace_file_with_retry(tmp, output_path, label=label)
            return
        _log("WARN", f"{label}: faststart ignoré, copie atomique ({(result.stderr or '')[-300:]})")
        copy_video(source, output_path, label)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
