"""Montage audio d'une publication : musique sous une image fixe ou une vidéo, normalisation, WAV.

Module du paquet commun (`core/shared_package`) : ffmpeg seul (`core.pipeline_settings.ffmpeg_path`),
ni LocalCompute ni file de jobs. Extrait de `generation/reel/pipeline.py` (qui ré-exporte ces noms,
appelants et tests ne changent pas) ; le lecteur public (Local AI Maker) appelle les mêmes fonctions
que le programme :

- `validate_wav`, `flac_to_wav`, `normalize_wav_lufs` : de la sortie ComfyUI au WAV de la musique ;
- `loop_image_with_audio` : image fixe + musique -> vidéo (image de publication, slide 0, Story) ;
- `mux_audio_into_video` : vidéo + musique -> vidéo avec son (ducking sous une voix ou une ambiance) ;
- `slide_with_music`, `still_with_music` : les deux montages d'un carrousel à musique.
"""
import json
import os
import re
import subprocess
import wave
from typing import Optional

from core.file_lock import replace_file_with_retry
from core.log_utils import make_logger
from core.pipeline_settings import ffmpeg_path

_log = make_logger("GEN")

MIN_WAV_BYTES = 10 * 1024  # 10 KB — un WAV header fait ~44 bytes


def validate_wav(wav_path: str) -> Optional[float]:
    """Vérifie l'intégrité d'un WAV produit. Retourne sa durée en secondes ou None si invalide."""
    if not os.path.exists(wav_path):
        return None
    try:
        size = os.path.getsize(wav_path)
        if size < MIN_WAV_BYTES:
            _log("FAIL", f"WAV trop petit : {wav_path} ({size} bytes)")
            return None
        with wave.open(wav_path, "rb") as wf:
            nframes = wf.getnframes()
            sr = wf.getframerate()
            if nframes <= 0 or sr <= 0:
                _log("FAIL", f"WAV vide : {wav_path} (nframes={nframes}, sr={sr})")
                return None
            return nframes / float(sr)
    except Exception as e:
        _log("FAIL", f"WAV invalide : {wav_path} ({e})")
        return None


def flac_command(flac: str, wav: str, sample_rate: int = 44100, channels: int = 2) -> list:
    """Commande ffmpeg FLAC (sortie d'un workflow ComfyUI) -> WAV PCM 16 bits."""
    return [ffmpeg_path(), "-y", "-i", flac, "-vn",
            "-ar", str(int(sample_rate)), "-ac", str(int(channels)),
            "-c:a", "pcm_s16le", wav]


def flac_to_wav(flac: str, wav: str, sample_rate: int = 44100, channels: int = 2) -> None:
    """FLAC -> WAV. Lève `RuntimeError` si ffmpeg échoue."""
    cmd = flac_command(flac, wav, sample_rate, channels)
    _log("DBG", f"Music FLAC→WAV : {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg a échoué sur la sortie ComfyUI : {(result.stderr or '')[-300:]}")


def ffmpeg_run(cmd: list[str], cwd: str | None = None, error_msg: str = "FFmpeg a échoué") -> None:
    """Exécution centralisée avec capture stderr + log + raise. Pas de retour."""
    _log("DBG", f"FFmpeg CMD : {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if result.returncode != 0:
        err_lines = [
            l for l in result.stderr.splitlines()
            if l and not l.startswith("  ") and "enable-" not in l
        ]
        _log("FAIL", "\n".join(err_lines[-40:]))
        raise RuntimeError(error_msg)


def loop_image_with_audio(
    image_path: str,
    audio_path: str,
    output_path: str,
    duration: float,
    resolution: str = "1080x1920",
    fps: int = 30,
) -> str:
    """Image fixe + audio → vidéo (sans karaoke). Utilisé par image_music_video et carousel_music_video.

    L'audio est trimmé/loopé à `duration` secondes via -t et -shortest combinés.
    Le scale force la résolution cible et yuv420p garantit la compatibilité IG.
    """
    w, h = resolution.split("x")
    _log("INFO", f"FFmpeg loop image+audio ({resolution}, {fps}fps, {duration:.1f}s)...")
    cmd = [
        ffmpeg_path(), "-y",
        "-loop", "1", "-framerate", str(fps), "-i", os.path.abspath(image_path),
        "-stream_loop", "-1", "-i", os.path.abspath(audio_path),
        "-t", f"{duration:.3f}",
        "-vf", f"scale={w}:{h}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-shortest",
        os.path.abspath(output_path),
    ]
    ffmpeg_run(cmd, error_msg="FFmpeg loop image+audio a échoué")
    mb = os.path.getsize(output_path) / 1024 / 1024
    _log("OK", f"Image+musique → {output_path} ({mb:.1f} MB)")
    return output_path



# Profondeur du ducking de la musique sous le son déjà présent dans la vidéo.
# Une VOIX (TTS d'un reel, parole sous-titrée) doit rester parfaitement audible :
# la musique s'efface franchement. Une AMBIANCE (vent, moteurs, foule d'un clip
# MiniMax) est continue : le même réglage y tenait la musique écrasée du début à
# la fin — mesuré sur une vidéo en chaîne, −31,6 dB sous un vent à −16,5 dB. Au
# ratio doux elle sort à −26 dB : on l'entend, l'ambiance reste devant.
VOICE_DUCK_RATIO = 8.0
AMBIENCE_DUCK_RATIO = 1.5


def duck_ratio_for(voice: bool) -> float:
    return VOICE_DUCK_RATIO if voice else AMBIENCE_DUCK_RATIO


def mux_audio_into_video(
    video_path: str,
    audio_path: str,
    output_path: str,
    audio_volume: float = 1.0,
    video_has_audio: bool = False,
    duck_existing_db: float = -12.0,
    duck_release_ms: int = 1200,
    fade_in_s: float = 0.1,
    duck_until_s: float | None = None,
    duck_ratio: float = VOICE_DUCK_RATIO,
) -> str:
    """Vidéo + musique → vidéo avec son.

    - video_has_audio=False : remplace la piste audio par la musique.
      Resample 44.1 kHz stéréo forcé, quel que soit le format du modèle.
    - video_has_audio=True  : MIX musique sous la piste existante avec
      sidechain ducking FFmpeg. La voix TTS ([0:a]) pilote le compresseur,
      la musique ([1:a]) est compressée quand la voix parle.

      duck_existing_db (MUSIC_DUCK_DB, défaut -12 dB) : profondeur du ducking.
      Converti en level_sc (sensibilité sidechain) :
        level_sc = 10^(-duck_db/20) → -12 dB ≈ 4.0 · -24 dB ≈ 15.8 · 0 dB = 1.0
      Plus négatif = sidechain perçoit la voix plus fort = ducking plus profond.

      `duck_until_s` : instant après lequel la musique n'est PLUS duckée. Sert la
      clôture : la voix finit pile au bord du logo de fin, le compresseur y est en
      réduction maximale, et un `release` de 1200 ms ne remonte pas sur 2,5 s de
      clôture — mesuré à −79 dB (silence) sur un reel réel contre −27 dB juste
      avant. La musique est donc dupliquée : duckée sur [0, T], propre sur
      [T, fin]. Le saut de niveau tombe exactement sur le plan de coupe visuel,
      qui le masque. None = ducking sur toute la durée (comportement historique).

      `fade_in_s` : montée progressive de la musique. Le ducking ne peut rien
      atténuer tant que la voix n'a pas commencé — or le TTS démarre souvent après
      un silence de tête, d'où une musique plein pot pendant ~1 s puis une chute
      brutale. L'appelant cale donc ce fade sur le début RÉEL de la voix
      (`postprocess._rebuild_reel` lit `voice_start_s` du story JSON). Pas de fade-out
      symétrique : le `release` du sidechain fait déjà remonter la musique dès que
      la voix s'arrête (clôture / logo de fin).

    L'audio est loopé/trimé à la durée vidéo via -shortest.
    """
    _log("INFO", f"FFmpeg mux audio → video (volume={audio_volume:.2f}, video_has_audio={video_has_audio}, duck_db={duck_existing_db:.1f}, release={duck_release_ms}ms, fade_in={fade_in_s:.2f}s, duck_until={duck_until_s})")

    if not video_has_audio:
        cmd = [
            ffmpeg_path(), "-y",
            "-i", os.path.abspath(video_path),
            "-stream_loop", "-1", "-i", os.path.abspath(audio_path),
            "-filter_complex", f"[1:a]volume={audio_volume:.3f},aformat=channel_layouts=stereo,aresample=44100[m]",
            "-map", "0:v",
            "-map", "[m]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-shortest", "-movflags", "+faststart",
            os.path.abspath(output_path),
        ]
    else:
        # level_sc amplifie le signal de contrôle (voix) avant détection par le compresseur :
        # plus level_sc est élevé, plus la voix "semble forte" → ducking déclenché plus tôt
        # et plus profondément, sans changer le niveau de base de la musique en silence.
        level_sc = 10 ** (-duck_existing_db / 20.0)  # -12 dB → 3.98, -24 dB → 15.85
        sidechain = (f"sidechaincompress=threshold=0.05:ratio={duck_ratio:g}:attack=20:"
                     f"release={duck_release_ms}:level_sc={level_sc:.3f}")
        prepare = (f"[1:a]volume={audio_volume:.3f},aformat=channel_layouts=stereo,aresample=44100,"
                   f"afade=t=in:st=0:d={max(0.01, fade_in_s):.3f}[music_pre]")
        if duck_until_s and duck_until_s > 0:
            music = (
                f"{prepare};"
                f"[music_pre]asplit=2[mp_duck][mp_clean];"
                f"[mp_duck][0:a]{sidechain}[ducked];"
                f"[ducked]atrim=end={duck_until_s:.3f},asetpts=N/SR/TB[head];"
                f"[mp_clean]atrim=start={duck_until_s:.3f},asetpts=N/SR/TB[tail];"
                f"[head][tail]concat=n=2:v=0:a=1[music_ducked]"
            )
        else:
            music = f"{prepare};[music_pre][0:a]{sidechain}[music_ducked]"
        cmd = [
            ffmpeg_path(), "-y",
            "-i", os.path.abspath(video_path),
            "-stream_loop", "-1", "-i", os.path.abspath(audio_path),
            "-filter_complex",
            (
                f"{music};"
                f"[0:a][music_ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mixout]"
            ),
            "-map", "0:v",
            "-map", "[mixout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-shortest", "-movflags", "+faststart",
            os.path.abspath(output_path),
        ]

    ffmpeg_run(cmd, error_msg="FFmpeg mux audio a échoué")
    mb = os.path.getsize(output_path) / 1024 / 1024
    _log("OK", f"Vidéo+musique → {output_path} ({mb:.1f} MB)")
    return output_path


def normalize_wav_lufs(
    wav_path: str,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.0,
) -> None:
    """Normalise un WAV à target_lufs LUFS (EBU R128) en deux passes FFmpeg loudnorm.

    Modifie le fichier en place. En cas d'échec de la mesure, log WARN et retourne
    sans modifier le fichier (le mux peut continuer avec le WAV brut).
    """
    devnull = "NUL" if os.name == "nt" else "/dev/null"

    # Pass 1 — mesure du volume intégré
    cmd1 = [
        ffmpeg_path(), "-y",
        "-i", os.path.abspath(wav_path),
        "-af", f"loudnorm=I={target_lufs:.1f}:TP={true_peak_db:.1f}:LRA=11:print_format=json",
        "-f", "null", devnull,
    ]
    _log("DBG", f"loudnorm pass1: {' '.join(cmd1)}")
    r1 = subprocess.run(cmd1, capture_output=True, text=True)

    # loudnorm écrit ses stats sur stderr
    m = re.search(r'\{[^{}]+\}', r1.stderr, re.DOTALL)
    if not m:
        _log("WARN", "loudnorm pass1 : JSON introuvable dans stderr — normalisation LUFS ignorée")
        return
    try:
        s = json.loads(m.group())
    except Exception as e:
        _log("WARN", f"loudnorm pass1 : JSON invalide ({e}) — normalisation LUFS ignorée")
        return

    # Pass 2 — application linéaire avec les valeurs mesurées
    tmp = wav_path + ".loudnorm_tmp.wav"
    af = (
        f"loudnorm=I={target_lufs:.1f}:TP={true_peak_db:.1f}:LRA=11:linear=true"
        f":measured_I={s['input_i']}"
        f":measured_TP={s['input_tp']}"
        f":measured_LRA={s['input_lra']}"
        f":measured_thresh={s['input_thresh']}"
        f":offset={s['target_offset']}"
    )
    cmd2 = [
        ffmpeg_path(), "-y",
        "-i", os.path.abspath(wav_path),
        "-af", af,
        "-ar", "44100", "-ac", "2",
        tmp,
    ]
    try:
        ffmpeg_run(cmd2, error_msg="loudnorm pass2 a échoué")
        # `replace_file_with_retry` et non `os.replace` : le WAV est lu en clair
        # par l'UI (`st.audio` du panneau musique et de Valider), et un lecteur
        # ordinaire fait échouer un `os.replace` MÊME avec le partage DELETE
        # (mesuré, ANTIPATTERNS « Windows, fichiers et processus »). Le helper passe par `ReplaceFileW`.
        replace_file_with_retry(tmp, wav_path, label="loudnorm")
    finally:
        # `_ffmpeg_run` lève : sans ce nettoyage, un échec de la passe 2 laissait
        # un `.loudnorm_tmp.wav` dans `generated/` — que `aux_artifact_paths` ne
        # connaît pas, donc il survivait à toutes les purges du post.
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    _log("OK", f"LUFS normalisé → {target_lufs:.1f} dBLUFS : {os.path.basename(wav_path)}")


# ── Les deux montages d'un carrousel à musique ────────────────────────────────

def still_with_music(image_path: str, audio_path: str, output_path: str, *, resolution: str,
                     default_duration: float = 20.0) -> str:
    """Image fixe bouclée sur la musique, à la durée du WAV (`default_duration` si illisible), 30 fps :
    la slide 0 d'un carrousel (`resolution` = taille de la slide) ou sa Story (1080x1920)."""
    duration = validate_wav(audio_path) or float(default_duration)
    return loop_image_with_audio(image_path=image_path, audio_path=audio_path, output_path=output_path,
                                 duration=duration, resolution=resolution, fps=30)


def slide_with_music(audio_path: str, output_path: str, *, still: Optional[str] = None,
                     animation: Optional[str] = None, animation_has_audio: bool = False,
                     resolution: str = "1080x1350", default_duration: float = 20.0) -> str:
    """Slide 0 d'un carrousel + musique. Slide ANIMÉE (`animation`, la copie propre du clip) : la
    musique est muxée sur le clip, qui garde sa piste si `animation_has_audio` ; sinon boucle de
    l'image rendue (`still`)."""
    if animation:
        return mux_audio_into_video(animation, audio_path, output_path, video_has_audio=animation_has_audio)
    if not still:
        raise ValueError("slide_with_music : ni animation ni image fixe.")
    return still_with_music(still, audio_path, output_path, resolution=resolution,
                            default_duration=default_duration)
