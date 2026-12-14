"""Étapes ORDONNÉES de fabrication d'une publication d'un template exporté (format v1).

Module du paquet commun (`core/shared_package`) : pur, sans disque. Le lecteur public (Local AI
Maker) exécute ces étapes l'une après l'autre ; chacune appelle le cœur partagé de `CORES`.

Ce n'est PAS un second décideur : la cascade reste décidée dans `jobs/cascade.plan_cascade`
(règle d'or 2). Ce module en est une LECTURE restreinte aux formats v1, sans file de jobs, et
`tests/test_publication_plan.py` garde l'égalité avec la projection de la cascade
(`jobs/projection.expand_cascade`) sur chaque combinaison format x musique x animation — une
évolution de la cascade qui change cette suite fait échouer le test, pas le lecteur en silence.

Les noms d'étape sont ceux des types de job du programme :

    story                  écriture du texte (`generation.publication_writer`)                 post
    image                  image de la publication (txt2img)                                   post
    image_slide            une image par slide d'un carrousel                                  slide
    carousel               rendu PIL des slides                                                post
    carousel_slide_video   animation de la première slide (option du template)                 post
    video_scene_image      image de départ de la scène                                         scene
    video_scene            clip de la scène (i2v)                                              scene
    video_assembly         publication vidéo (+ boucle sans couture si le template en a une)   post
    music                  musique (Stable Audio ComfyUI), WAV normalisé                       post
    postprocess_rebuild    mux de la musique dans l'image, la vidéo ou le carrousel            post

Le prompt de la musique est écrit dans la même passe que le texte (`prompt_fields["music"]`, toujours
quand `gen_music`) : aucune étape `music_prompt`. Une vidéo MiniMax H3 à musique propre
(`minimax_music`) n'a ni `music` ni `postprocess_rebuild` : la bande son sort du clip.
"""
from generation.music_clip_settings import settings_of as music_clip_of
from generation.prompt_fields import (carousel_anim_model, content_type_of, minimax_music,
                                      video_keyframes_of)

STORY, IMAGE, IMAGE_SLIDE, CAROUSEL, SLIDE_VIDEO = (
    "story", "image", "image_slide", "carousel", "carousel_slide_video")
SCENE_IMAGE, SCENE, ASSEMBLY, MUSIC, REBUILD = (
    "video_scene_image", "video_scene", "video_assembly", "music", "postprocess_rebuild")

# Ce que chaque étape appelle dans le paquet commun (module.fonction) : le lecteur y injecte son
# exécuteur ComfyUI (`execute(workflow, stem) -> chemins de sortie`) et ses chemins.
CORES = {
    STORY: "generation.publication_writer.PublicationWriter.write",
    IMAGE: "generation.image_core.txt2img",
    IMAGE_SLIDE: "generation.image_core.txt2img",
    CAROUSEL: "generation.slide_render.render_slide",
    SLIDE_VIDEO: "generation.video_core.prepare_video_workflow",
    SCENE_IMAGE: "generation.image_core.txt2img",
    SCENE: "generation.video_core.prepare_video_workflow",
    ASSEMBLY: "generation.video_assembly.concat_videos",
    MUSIC: "generation.music_core.render_comfy_music",
    REBUILD: "generation.audio_mux.mux_audio_into_video",
}


class UnsupportedFormat(ValueError):
    """Le template sort du format v1 : le lecteur ne sait pas le fabriquer."""


def _step(name: str, per: str = "post") -> dict:
    return {"step": name, "per": per}


def steps(tpl: dict) -> list[dict]:
    """Étapes ordonnées `{"step": nom, "per": "post" | "slide" | "scene"}` d'UNE publication du
    template `tpl`. `per` dit si l'étape se répète (une par slide du texte écrit, une par scène)."""
    content_type = content_type_of(tpl)
    if content_type not in ("story", "carousel", "video"):
        raise UnsupportedFormat(f"format « {content_type} » hors v1 (image, carrousel, vidéo à une scène).")
    if content_type == "video":
        if music_clip_of(tpl):
            raise UnsupportedFormat("clip musical hors v1.")
        if video_keyframes_of(tpl) != "first":
            raise UnsupportedFormat("images-clés (début + fin, chaîne, image d'arrivée) hors v1.")
        if int(tpl.get("video_scene_count", 1) or 1) > 1:
            raise UnsupportedFormat("vidéo à plusieurs scènes hors v1.")
        if tpl.get("gen_video_karaoke"):
            raise UnsupportedFormat("karaoké hors v1.")
    music = bool(tpl.get("gen_music", False)) and not minimax_music(tpl)

    plan = [_step(STORY)]
    if content_type == "story":
        plan.append(_step(IMAGE))
    elif content_type == "carousel":
        plan += [_step(IMAGE_SLIDE, "slide"), _step(CAROUSEL)]
        if carousel_anim_model(tpl):
            plan.append(_step(SLIDE_VIDEO))
    else:
        plan += [_step(SCENE_IMAGE, "scene"), _step(SCENE, "scene"), _step(ASSEMBLY)]
    if music:
        plan += [_step(MUSIC), _step(REBUILD)]
    return plan


def step_names(tpl: dict) -> list[str]:
    """Les noms des étapes de `steps(tpl)`, dans l'ordre."""
    return [s["step"] for s in steps(tpl)]
