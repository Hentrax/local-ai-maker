import os
import re
import shutil
import subprocess

from config import PROG_PATH

STORY_PREFIX = "story_"
IMAGE_PREFIX = "image_"
VIDEO_PREFIX = "video_"
SLIDE_PREFIX = "slide_"
CAROUSEL_PREFIX = "carousel_"
MUSIC_PREFIX = "music_"
MUSIC_PROMPT_PREFIX = "music_prompt_"
# Source immuable d'une vidéo : le rendu AVANT tout effet (boucle, clôture,
# musique, karaoké). Le rebuild de post-production repart toujours de lui — c'est
# la seule copie intermédiaire d'une vidéo. Préfixe distinct de VIDEO_PREFIX pour
# ne pas être ramassé par les scans startswith("video_").
SOURCE_VIDEO_PREFIX = "sourcevideo_"
# Sortie transitoire d'un mux musique (remplacée sur video_XXX.mp4 aussitôt écrite).
# Même raison de préfixe distinct que ci-dessus : un mux interrompu ne doit
# pas laisser derrière lui un fichier que les scans prennent pour la vidéo du post.
MUXTMP_PREFIX = "muxtmp_"
# Sortie transitoire d'un rendu de boucle. Même règle que muxtmp_ : ne doit pas
# commencer par video_ afin de ne jamais être comptée comme un post.
LOOPTMP_PREFIX = "looptmp_"
# Plans d'un reel multi-segments (§5.7 R9). Préfixe volontairement distinct de
# IMAGE_/VIDEO_/SLIDE_ : les scans par préfixe (compteurs de posts,
# glob des vidéos) ne doivent PAS prendre un plan pour l'image ou la vidéo du post.
REEL_IMAGE_PREFIX = "reelimg_"
REEL_VIDEO_PREFIX = "reelvid_"
# Dossier de TRAVAIL du montage d'un reel (§5.7 R1) : plan résolu, voix, mots, rendu 3D, entre ses
# jobs (`reel → tts_speech → karaoke_align → reel_render → reel_finish`). Un sous-dossier de la
# publication : `aux_artifact_paths` le compte donc parmi les fichiers de travail, sans rien déclarer.
REEL_WORK_PREFIX = "reelwork_"
# Scènes du format Vidéo : distinctes des plans du montage Reel, car elles sont
# directement concaténées en `video_XXX.mp4` et conservent leur son natif.
VIDEO_SCENE_IMAGE_PREFIX = "sceneimg_"
VIDEO_SCENE_VIDEO_PREFIX = "scenevid_"
# Dernière image d'une scène (mode première + dernière image) : préfixe propre, pour
# qu'aucun lecteur de `sceneimg_` ne la prenne pour l'image de départ d'une scène.
VIDEO_SCENE_LAST_IMAGE_PREFIX = "scenelast_"
# Tranche de chanson d'un plan de clip musical (§5.2bis G13) — fichier de travail.
VIDEO_SCENE_AUDIO_PREFIX = "sceneaudio_"
# Images d'un test « série » des bancs image (🧠 Services : une image par prompt, UNE publication
# de test) : préfixe propre, hors IMAGE_PREFIX — la sortie `image_XXX.png` reste celle d'un test seul.
TEST_SERIES_IMAGE_PREFIX = "testimg_"
# Copie propre (pré-mux musique) de l'animation d'un slide carousel :
# `slide_XXX_00.mp4` est un slot PARTAGÉ entre l'animation et la vidéo-musique du
# child[0], donc muxer en place détruirait l'animation. Un slide garde ses copies
# par effet (la recette `postprocess` est par publication, pas par slide — §5.20
# VL8). Vit dans `generated/` (pas dans carousel_XXX/, qui part avec le post aux
# sorties terminales) avec un préfixe distinct de SLIDE_/VIDEO_.
SLIDE_VIDEO_RAW_PREFIX = "slidevid_"
# Animation BRUTE (pré-boucle) d'un slide carousel — existe ssi une boucle est
# appliquée au slide (§5.20 VL8) : la boucle repart toujours de là, jamais d'un clip
# déjà bouclé.
SLIDE_PRELOOP_PREFIX = "slidepre_"
# Animation d'un slide SANS le calque PIL ni boucle (`slidenude_`), et ce calque
# (`slideovl_`, PNG RGBA) : le modèle vidéo anime l'image seule, la boucle part de
# là, puis le calque est reposé (§5.10 C16bis). Absents pour un slide animé avant.
SLIDE_NUDE_PREFIX = "slidenude_"
SLIDE_OVERLAY_PREFIX = "slideovl_"
GENERATED_SUBDIR = "generated"
# Photos téléversées d'un compte en mode photo (§5.23) — sous-dossier du COMPTE,
# jamais de `generated/` : c'est l'entrée du pipeline, pas un artefact produit.
PHOTOS_SUBDIR = "photos"
# Images de reference figees du Studio Histoire — un decor ou un objet de la bible,
# genere UNE FOIS puis reutilise par toutes les scenes concernees.
# Sous `histoire/`, a cote de `world.json` qu'elles illustrent, et jamais dans
# `generated/` : cinq scans y iterent par prefixe et une reference n'est pas un
# artefact de publication, c'est de la matiere de monde. Meme raison que
# `photos/` (§5.23 Ph5) et `superseded/` (§5.21 T8).
HISTOIRE_SUBDIR = "histoire"
STUDIO_SUBDIR = "studio"
STUDIO_SUBJECTS_SUBDIR = "subjects"
STUDIO_CANDIDATES_SUBDIR = "candidates"
STUDIO_SCENES_SUBDIR = "scenes"
# Voix de reference du TTS clone (§5.7 R8) — dans le programme (PROG_PATH),
# partagees entre comptes (la cle globale REEL_VOICE designe LAQUELLE est
# utilisee). Un couple <nom>.wav + <nom>.txt par voix.
TTS_VOICES_SUBDIR = os.path.join("models", "tts", "voices")

# Sous-dossiers de WORK_DIR qui ne sont PAS des comptes : ressources partagees
# entre comptes (projets LoRA) ou scratch des bancs d'essai. Source
# unique — la liste etait recopiee dans les trois sites qui enumerent les
# comptes (ui/folders, ui/tabs/home, app_pages/8_Parametres) et `tts_voices`
# n'avait ete ajoute a aucun : il s'affichait comme un compte, et se serait
# retrouve dans le YAML deployé avec son TTS_VOICES_ACCESS_TOKEN. Les voix de
# reference ne vivent plus dans WORK_DIR (deplacees dans PROG_PATH/models/tts/
# voices), donc plus rien a exclure pour elles.
# `.git` : WORK_DIR est le depot git local des templates (CLAUDE.md §4) — sans cette
# entree il s'affichait comme un compte et partait dans le YAML deploye.
# Banc d'essai des Services (« 🚀 Tester ») : ses jobs portent un base_dir absolu.
WORKFLOW_TEST_DIR = "_workflow_test"
# Journaux hors compte du dépôt des templates : concepts, essais, mesure (skill `/template`).
JOURNAL_DIR = "_journal"
NON_ACCOUNT_DIRS = {"lora", WORKFLOW_TEST_DIR, ".git", JOURNAL_DIR}


def is_workflow_test_dir(base_dir: str) -> bool:
    """True si ce `base_dir` de job est le banc d'essai (comparé sur le basename :
    chemin absolu côté test, nom de dossier côté compte)."""
    return os.path.basename(os.path.normpath(base_dir or "")) == WORKFLOW_TEST_DIR


def story_filename(index: int) -> str:
    return f"{STORY_PREFIX}{index:03d}.json"


def image_filename(index: int) -> str:
    return f"{IMAGE_PREFIX}{index:03d}.png"


def series_image_filename(index: int, slot: int) -> str:
    """Image `slot` d'un test série du banc image : testimg_012_03.png."""
    return f"{TEST_SERIES_IMAGE_PREFIX}{index:03d}_{slot:02d}.png"


def video_filename(index: int) -> str:
    return f"{VIDEO_PREFIX}{index:03d}.mp4"


def source_video_filename(index: int) -> str:
    """Nom de la source immuable d'une vidéo classique."""
    return f"{SOURCE_VIDEO_PREFIX}{index:03d}.mp4"


def source_video_path(base_dir: str, index: int) -> str:
    """Vidéo classique avant tout effet post-production."""
    return os.path.join(publication_dir(base_dir, index), source_video_filename(index))


def mux_tmp_path(base_dir: str, index: int) -> str:
    """Sortie TRANSITOIRE d'un mux musique, avant remplacement de video_XXX.mp4.

    Même raison de préfixe distinct que `sourcevideo_` : le nom historique était
    `video_XXX.mp4.muxed.mp4`, qui commence par `video_` et finit par `.mp4` — un
    mux interrompu laissait donc un orphelin de ~20 Mo compté comme une vraie
    vidéo par les scans par préfixe (compteurs de posts, glob des vidéos).
    """
    return os.path.join(publication_dir(base_dir, index), f"{MUXTMP_PREFIX}{index:03d}.mp4")


def loop_tmp_path(base_dir: str, index: int) -> str:
    """Sortie transitoire d'un rendu de boucle avant remplacement de la vidéo."""
    return os.path.join(publication_dir(base_dir, index), f"{LOOPTMP_PREFIX}{index:03d}.mp4")


def _deliverable_names(index: int) -> set[str]:
    """Ce qu'une publication LIVRE, par opposition à ce qui sert à la fabriquer :
    story JSON, image, vidéo, musique (et son prompt), dossier des slides finaux."""
    return {story_filename(index), image_filename(index), video_filename(index),
            music_filename(index), music_prompt_filename(index), carousel_dirname(index)}


def aux_artifact_paths(base_dir: str, index: int) -> list[str]:
    """Fichiers de TRAVAIL d'un post : tout ce que son dossier contient en dehors de
    son livrable — raws ComfyUI des slides d'un carousel, plans d'un reel et leurs
    clips animés, images et clips des scènes d'une vidéo, source figée de sa
    post-production, sortie transitoire ou dossier de travail d'un job interrompu
    (`post_XXX_…/` d'un rebuild tué en route).

    SOURCE UNIQUE de « quoi supprimer quand le post quitte `generated/` » : les
    sorties terminales déplacent le livrable et appellent `remove_aux_artifacts`
    pour le reste. Rien à déclarer pour un nouveau type de fichier de travail : il
    suffit qu'il soit écrit dans le dossier de la publication.

    Découverts sur le DISQUE et non par lecture du story JSON : le nombre d'items
    du JSON peut avoir bougé (slide relancé, plan supprimé §5.7 R9), et à la sortie
    terminale le JSON est déjà parti.
    """
    folder = publication_dir(base_dir, index)
    try:
        entries = os.listdir(folder)
    except OSError:
        return []
    keep = _deliverable_names(index)
    return sorted(os.path.join(folder, name) for name in entries if name not in keep)


def publication_file_pairs(base_dir: str, src: int, dst: int) -> list[tuple[str, str]]:
    """Fichiers EXISTANTS de la publication `src`, chacun avec son chemin sous
    l'index `dst` (§17.64, brouillon du Studio).

    Source unique pour copier une publication sous un autre index, la renommer ou
    l'effacer (`dst == src`) : tous les fichiers de son dossier, livrable et travail.
    Le dossier `carousel_XXX/` n'en fait pas partie. L'appelant crée le dossier de
    destination (`ensure_publication_dir`).
    """
    folder, target = publication_dir(base_dir, src), publication_dir(base_dir, dst)
    try:
        names = sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
    except OSError:
        return []
    # Tout fichier d'une publication porte son index juste après son préfixe :
    # `video_005.mp4`, `scenevid_005_01.mp4`. Ancré par le caractère qui suit.
    mark = re.compile(rf"^([a-z_]+_){src:03d}(?=[._])")
    return [(os.path.join(folder, n), os.path.join(target, mark.sub(rf"\g<1>{dst:03d}", n)))
            for n in names]


def remove_aux_artifacts(base_dir: str, index: int) -> None:
    """Supprime les fichiers de travail d'un post (no-op si aucun).

    Appelée aux sorties terminales (publier / refuser / à déplacer) : le livrable
    est archivé ailleurs (`carousel_XXX/` déplacé, `video_XXX.mp4` publié), ces
    fichiers ne servent plus qu'à re-rendre un post qui n'existe plus.
    """
    for p in aux_artifact_paths(base_dir, index):
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        except OSError:
            pass
    remove_empty_publication_dir(base_dir, index)


def slide_image_filename(index: int, slide: int) -> str:
    """Nom du raw ComfyUI d'un slide carousel."""
    return f"{SLIDE_PREFIX}{index:03d}_{slide:02d}.png"


def reel_image_filename(index: int, segment: int) -> str:
    """Nom du plan d'un reel multi-segments : reelimg_003_02.png."""
    return f"{REEL_IMAGE_PREFIX}{index:03d}_{segment:02d}.png"


def reel_image_path(base_dir: str, index: int, segment: int) -> str:
    """generated/reelimg_003_02.png — image du segment `segment` du reel `index`."""
    return os.path.join(publication_dir(base_dir, index), reel_image_filename(index, segment))


def reel_segment_video_filename(index: int, segment: int) -> str:
    """Nom du plan ANIMÉ d'un reel : reelvid_003_02.mp4."""
    return f"{REEL_VIDEO_PREFIX}{index:03d}_{segment:02d}.mp4"


def reel_segment_video_path(base_dir: str, index: int, segment: int) -> str:
    """generated/reelvid_003_02.mp4 — clip i2v d'un plan (postprod, §5.7 R9).

    Remplace l'image fixe de ce plan au montage du reel. Préfixe distinct de
    `video_` : ce n'est PAS la vidéo du post, aucun scan ne doit la ramasser.
    """
    return os.path.join(publication_dir(base_dir, index), reel_segment_video_filename(index, segment))


def reel_work_dir(base_dir: str, index: int) -> str:
    """generated/XXX/reelwork_XXX/ — état intermédiaire du montage d'un reel (jamais un livrable)."""
    return os.path.join(publication_dir(base_dir, index), f"{REEL_WORK_PREFIX}{index:03d}")


def video_scene_image_filename(index: int, scene: int) -> str:
    return f"{VIDEO_SCENE_IMAGE_PREFIX}{index:03d}_{scene:02d}.png"


def video_scene_image_path(base_dir: str, index: int, scene: int) -> str:
    return os.path.join(publication_dir(base_dir, index), video_scene_image_filename(index, scene))


def video_scene_last_image_filename(index: int, scene: int) -> str:
    return f"{VIDEO_SCENE_LAST_IMAGE_PREFIX}{index:03d}_{scene:02d}.png"


def video_scene_last_image_path(base_dir: str, index: int, scene: int) -> str:
    """generated/scenelast_003_01.png — dernière image d'une scène, générée d'après
    son propre prompt ; MiniMax H3 la relie à la première (`video_scene_image_path`)."""
    return os.path.join(publication_dir(base_dir, index), video_scene_last_image_filename(index, scene))


def video_scene_start_image_path(base_dir: str, index: int, scene: int,
                                 chained: bool = False) -> str:
    """Image sur laquelle le clip d'une scène DÉMARRE. En mode chaîne (§5.2bis G11),
    une scène après la première démarre sur la dernière image de la précédente : le
    même fichier, pas une image régénérée d'après le même texte."""
    if chained and scene > 0:
        return video_scene_last_image_path(base_dir, index, scene - 1)
    return video_scene_image_path(base_dir, index, scene)


def video_scene_audio_path(base_dir: str, index: int, scene: int) -> str:
    """generated/sceneaudio_003_01.wav — tranche de chanson qu'un plan de clip musical
    reçoit en `<Audio 1>`, extraite par son job vidéo (§5.2bis G13)."""
    return os.path.join(publication_dir(base_dir, index),
                        f"{VIDEO_SCENE_AUDIO_PREFIX}{index:03d}_{scene:02d}.wav")


def video_scene_video_filename(index: int, scene: int) -> str:
    return f"{VIDEO_SCENE_VIDEO_PREFIX}{index:03d}_{scene:02d}.mp4"


def video_scene_video_path(base_dir: str, index: int, scene: int) -> str:
    return os.path.join(publication_dir(base_dir, index), video_scene_video_filename(index, scene))


def iter_segment_media(base_dir: str, index: int, n_segments: int):
    """Générateur `(kind, path)` — le média présent de chaque plan d'un reel, dans
    l'ordre des index d'ORIGINE (`kind` ∈ {"video", "image"}).

    Un plan peut MANQUER : job `reel_image` en échec (le partiel est toléré, §5.7
    R9) ou segment vidé par le nettoyage TTS. Les plans étant nommés par leur
    index d'origine dans `segments[]`, les absents sont simplement sautés — on ne
    peut donc pas supposer que le plan 0 existe.

    Le clip i2v prime sur l'image fixe : c'est lui qui sera monté (§5.7 R9), même
    règle que le slide animé d'un carousel.

    Source unique de cette échelle pour les trois vues qui l'appliquaient chacune
    de son côté : carte de la file (`ui.tools.publication_view`), aperçu de
    Valider (`content.posts.list_posts`, via `first_segment_image`) et galerie des
    plans (`ui.tabs.validate.reel.segment_media`).
    """
    for i in range(n_segments):
        clip = reel_segment_video_path(base_dir, index, i)
        if os.path.exists(clip):
            yield ("video", clip)
            continue
        img = reel_image_path(base_dir, index, i)
        if os.path.exists(img):
            yield ("image", img)


def first_segment_media(base_dir: str, index: int, n_segments: int) -> tuple[str, str] | None:
    """Média du premier plan présent, `None` si aucun. Pour un APERÇU (le kind dit
    comment l'afficher)."""
    return next(iter_segment_media(base_dir, index, n_segments), None)


def first_segment_image(base_dir: str, index: int, n_segments: int) -> str | None:
    """Image fixe du premier plan qui en a une, `None` si aucune.

    Pendant `first_segment_media` pour les consommateurs qui ont besoin d'un
    FICHIER IMAGE et pas du meilleur aperçu : `st.image` et le média de
    publication d'un post sans vidéo, où un `.mp4` casserait l'affichage et le
    payload. Le clip d'un plan n'est pas la vidéo du post (§5.7 R9).
    """
    for i in range(n_segments):
        p = reel_image_path(base_dir, index, i)
        if os.path.exists(p):
            return p
    return None


def carousel_dirname(index: int) -> str:
    return f"{CAROUSEL_PREFIX}{index:03d}"


def slide_final_filename(index: int, slide: int) -> str:
    """Nom du slide final (post-PIL) à l'intérieur d'un dossier carousel : slide_003_02.jpg.

    Le story_index dans le nom évite les collisions quand plusieurs carousels sont
    poussés dans le même dossier `to_publish/` du repo GitHub (cf. CLAUDE.md §5.10 C12).
    """
    return f"{SLIDE_PREFIX}{index:03d}_{slide:02d}.jpg"


def _slide_final_filename_legacy(slide: int) -> str:
    """Ancien format slide_NN.jpg — conservé pour rétro-compat (carousels générés
    avant la convention slide_XXX_NN). À supprimer une fois les anciens carousels
    publiés ou nettoyés."""
    return f"{SLIDE_PREFIX}{slide:02d}.jpg"


def generated_dir(base_dir: str) -> str:
    return os.path.join(base_dir, GENERATED_SUBDIR)


def publication_dir(base_dir: str, index: int) -> str:
    """Dossier d'UNE publication en cours de fabrication : `generated/019347/`.

    Tout ce qui la concerne y vit, livrable comme fichiers de travail, sous les
    mêmes noms qu'avant (`story_XXX.json`, `video_XXX.mp4`, `sceneimg_XXX_NN.png`…).
    Les archives (`published/`, `rejected/`, `to_move/`) restent à plat : une sortie
    terminale y déplace le livrable et supprime ce dossier.
    """
    return os.path.join(generated_dir(base_dir), f"{int(index):03d}")


def ensure_publication_dir(base_dir: str, index: int) -> str:
    """Crée le dossier de la publication (à l'écriture de son story JSON)."""
    folder = publication_dir(base_dir, index)
    os.makedirs(folder, exist_ok=True)
    return folder


def remove_empty_publication_dir(base_dir: str, index: int) -> None:
    """Retire le dossier d'une publication dont tout est parti. No-op s'il reste
    quelque chose : rien n'est jamais supprimé par ce biais."""
    try:
        os.rmdir(publication_dir(base_dir, index))
    except OSError:
        pass


def publication_indices(base_dir: str) -> list[int]:
    """Index des publications de `generated/`, triés — un dossier chacune, qui
    porte son story JSON (un dossier sans lui n'est pas une publication : image de
    scène copiée avant la rédaction, reste d'un job).

    Source unique du parcours de `generated/` : plus aucun scan par préfixe de
    fichier (§5.19)."""
    gen = generated_dir(base_dir)
    try:
        names = os.listdir(gen)
    except OSError:
        return []
    return sorted(int(n) for n in names
                  if n.isdigit() and os.path.exists(os.path.join(gen, n, story_filename(int(n)))))


def account_dir_of(story_json: str) -> str:
    """Dossier du compte d'un story JSON, où qu'il soit rangé : dans le dossier de
    sa publication (`generated/XXX/`) ou à plat dans une archive (`rejected/`…)."""
    folder = os.path.dirname(os.path.abspath(story_json))
    parent = os.path.dirname(folder)
    return os.path.dirname(parent) if os.path.basename(parent) == GENERATED_SUBDIR else parent


def iter_story_files(folder: str):
    """Chemins des story JSON d'un dossier de publications, quel que soit son rang :
    `generated/` (un sous-dossier par publication) ou une archive à plat.

    Les fichiers qui accompagnent un story JSON sont TOUJOURS à côté de lui : c'est
    ce qui permet aux listes de lire les deux sans branche par rangement."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if name.startswith(STORY_PREFIX) and name.endswith(".json"):
            yield path
        elif name.isdigit():
            nested = os.path.join(path, story_filename(int(name)))
            if os.path.exists(nested):
                yield nested


def photos_dir(base_dir: str) -> str:
    """Réserve des photos téléversées d'un compte en mode photo (§5.23).

    Hors de `generated/` : cinq scans y itèrent par préfixe, et une photo source
    n'est pas un artefact de publication — c'est son ENTRÉE. Même raison que
    `superseded/` (§5.21 T8)."""
    return os.path.join(base_dir, PHOTOS_SUBDIR)


def studio_subjects_dir(base_dir: str) -> str:
    """Racine lisible des sujets visuels fixes d'un compte Histoire."""
    return os.path.join(base_dir, HISTOIRE_SUBDIR, STUDIO_SUBDIR,
                        STUDIO_SUBJECTS_SUBDIR)


def studio_subject_dir(base_dir: str, inventory_id: str) -> str:
    """Dossier d'une identité visuelle, sans taxonomie imposée."""
    return os.path.join(studio_subjects_dir(base_dir), inventory_id)


def studio_subject_path(base_dir: str, inventory_id: str) -> str:
    """Image canonique d'une identité : toujours nommée `reference.png`."""
    return os.path.join(studio_subject_dir(base_dir, inventory_id), "reference.png")


def studio_candidate_path(base_dir: str, beat_id: str, subject_id: str) -> str:
    """Quarantaine d'une référence demandée par le casting, avant validation."""
    return os.path.join(base_dir, HISTOIRE_SUBDIR, STUDIO_SUBDIR,
                        STUDIO_CANDIDATES_SUBDIR, beat_id, subject_id,
                        "reference.png")


def studio_cast_candidate_path(base_dir: str, beat_id: str, cast_stamp: str,
                               subject_id: str) -> str:
    """Candidate d'une référence du casting de la scène (§17.34).

    Rangée sous l'horodatage du casting : un nouveau casting ne peut pas prendre
    l'image d'un sujet homonyme d'un casting précédent pour déjà générée."""
    return os.path.join(base_dir, HISTOIRE_SUBDIR, STUDIO_SUBDIR,
                        STUDIO_CANDIDATES_SUBDIR, beat_id, f"cast-{cast_stamp}",
                        subject_id, "reference.png")


def studio_take_dir(base_dir: str, beat_id: str) -> str:
    """Images TEMPORAIRES des prises d'une scène (entrées de personnage, §17.31).
    Supprimées quand la scène est validée, refusée ou redécoupée."""
    return os.path.join(base_dir, HISTOIRE_SUBDIR, STUDIO_SUBDIR,
                        STUDIO_CANDIDATES_SUBDIR, beat_id, "takes")


def studio_frame0_image_path(base_dir: str, beat_id: str, segment_index: int) -> str:
    """Frame 0 d'une prise, générée et VÉRIFIÉE dans le Studio avant la publication,
    qui la copie comme image de scène (§17.44). Temporaire comme les entrées."""
    return os.path.join(studio_take_dir(base_dir, beat_id), f"{int(segment_index):02d}",
                        "frame0.png")


def studio_world_candidate_dir(base_dir: str, inventory_id: str) -> str:
    """Dossier d'un asset du World : son manifeste de prompt (`asset.json`) et l'image en cours de création."""
    return os.path.join(base_dir, HISTOIRE_SUBDIR, STUDIO_SUBDIR,
                        STUDIO_CANDIDATES_SUBDIR, "world", inventory_id)


def studio_world_image_path(base_dir: str, inventory_id: str) -> str:
    """Image que le job crée pour une référence du World ; posée aussitôt comme
    référence (`world.install_world_reference`)."""
    return os.path.join(studio_world_candidate_dir(base_dir, inventory_id), "new.png")


def studio_world_candidate_manifest_path(base_dir: str, inventory_id: str) -> str:
    """Prompt et workflow de la candidate, avant promotion dans le World."""
    return os.path.join(
        studio_world_candidate_dir(base_dir, inventory_id), "asset.json")


# ── Production d'une scène Studio ────────────────────────────────────────────
# Les chemins `studio_scene_guide/prompt/segment/final` ont été RETIRÉS avec le
# pont vers la publication (plan §17.10) : un segment Studio est une entrée de
# `scenes[]` du story JSON, donc son guide, son clip et l'assemblage vivent dans
# `generated/` sous les noms du format Vidéo (`video_scene_image_path`,
# `video_scene_video_path`, `video_path`) — là où la validation et la
# publication savent déjà les trouver. Les garder aurait donné deux endroits où
# chercher la vidéo d'une scène.
#
# Ce que le Studio garde en propre : l'inventaire des sujets et la quarantaine
# des candidates, ci-dessus. Le dossier `histoire/studio/scenes/` d'un compte
# ayant servi aux essais manuels de §16.1 n'est plus lu par personne.

# ── Clip musical chanté (docs/plans/CLIP_MUSICAL.md §3.4) ────────────────────
# `{compte}/clip/`, comme `histoire/` : hors de `generated/` (cinq scans y itèrent
# par préfixe, et `aux_artifact_paths` ne connaît pas ces fichiers — aucune purge de
# publication ne peut emporter une chanson ou un plan de 15 s). Un clip = un dossier ;
# la bibliothèque de personnages est partagée par compte, à côté des clips.
CLIP_SUBDIR = "clip"
CLIP_CHARACTERS_SUBDIR = "characters"
CLIP_SCENES_SUBDIR = "scenes"


def clip_root(base_dir: str) -> str:
    return os.path.join(base_dir, CLIP_SUBDIR)


def clip_index_path(base_dir: str) -> str:
    return os.path.join(clip_root(base_dir), "clips.json")


def clip_dir(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_root(base_dir), clip_id)


def clip_project_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "project.json")


def clip_brief_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "brief.json")


def clip_lyrics_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "lyrics.txt")


def clip_song_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "song.wav")


def clip_song_source_path(base_dir: str, clip_id: str) -> str:
    """Chanson IMPORTÉE en entier (WAV 48 kHz) : `song.wav` n'en est que l'extrait retenu."""
    return os.path.join(clip_dir(base_dir, clip_id), "song_source.wav")


def clip_song_upload_path(base_dir: str, clip_id: str, ext: str = ".bin") -> str:
    """Fichier téléversé tel quel, avant conversion (supprimé une fois converti)."""
    return os.path.join(clip_dir(base_dir, clip_id), "song_upload" + ext)


def clip_transcript_path(base_dir: str, clip_id: str) -> str:
    """Sortie de la transcription d'une chanson importée (langue, lignes, mots horodatés)."""
    return os.path.join(clip_dir(base_dir, clip_id), "transcript.json")


def clip_song_meta_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "song.json")


def clip_score_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "score.abc")


def clip_words_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "words.json")


def clip_cut_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "cut.json")


def clip_final_path(base_dir: str, clip_id: str) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), "final.mp4")


def clip_scene_dir(base_dir: str, clip_id: str, index: int) -> str:
    return os.path.join(clip_dir(base_dir, clip_id), CLIP_SCENES_SUBDIR, f"{int(index):02d}")


def clip_scene_frame_path(base_dir: str, clip_id: str, index: int) -> str:
    return os.path.join(clip_scene_dir(base_dir, clip_id, index), "frame.png")


def clip_scene_window_path(base_dir: str, clip_id: str, index: int) -> str:
    return os.path.join(clip_scene_dir(base_dir, clip_id, index), "window.wav")


def clip_scene_video_path(base_dir: str, clip_id: str, index: int) -> str:
    return os.path.join(clip_scene_dir(base_dir, clip_id, index), "video.mp4")


def clip_scene_sync_path(base_dir: str, clip_id: str, index: int) -> str:
    return os.path.join(clip_scene_dir(base_dir, clip_id, index), "sync.json")


def clip_characters_dir(base_dir: str) -> str:
    return os.path.join(clip_root(base_dir), CLIP_CHARACTERS_SUBDIR)


def clip_characters_index_path(base_dir: str) -> str:
    return os.path.join(clip_root(base_dir), "characters.json")


def clip_character_dir(base_dir: str, character_id: str) -> str:
    return os.path.join(clip_characters_dir(base_dir), character_id)


def clip_character_path(base_dir: str, character_id: str) -> str:
    return os.path.join(clip_character_dir(base_dir, character_id), "character.json")


def clip_character_portrait_path(base_dir: str, character_id: str) -> str:
    return os.path.join(clip_character_dir(base_dir, character_id), "portrait.png")


def clip_character_candidate_path(base_dir: str, character_id: str, n: int) -> str:
    return os.path.join(clip_character_dir(base_dir, character_id), "candidates", f"{int(n)}.png")


def clip_character_edit_path(base_dir: str, character_id: str) -> str:
    return os.path.join(clip_character_dir(base_dir, character_id), "edit.json")


def clip_character_sheet_path(base_dir: str, character_id: str) -> str:
    """La planche collée (trois vues du visage) — à côté de `portrait.png`."""
    return os.path.join(clip_character_dir(base_dir, character_id), "sheet.png")


def clip_character_sheet_view_path(base_dir: str, character_id: str, view: str,
                                   candidate: bool = False) -> str:
    """Une vue de la planche : validée (`sheet/<vue>.png`) ou à valider (`sheet/candidate_<vue>.png`)."""
    name = f"candidate_{view}.png" if candidate else f"{view}.png"
    return os.path.join(clip_character_dir(base_dir, character_id), "sheet", name)


def story_path(base_dir: str, index: int) -> str:
    return os.path.join(publication_dir(base_dir, index), story_filename(index))


def image_path(base_dir: str, index: int) -> str:
    return os.path.join(publication_dir(base_dir, index), image_filename(index))


def video_path(base_dir: str, index: int) -> str:
    return os.path.join(publication_dir(base_dir, index), video_filename(index))


def slide_image_path(base_dir: str, index: int, slide: int) -> str:
    """Chemin du raw ComfyUI d'un slide carousel : generated/003/slide_003_02.png."""
    return os.path.join(publication_dir(base_dir, index), slide_image_filename(index, slide))


def carousel_dir(base_dir: str, index: int) -> str:
    """Dossier des slides finaux d'un carousel : generated/003/carousel_003/."""
    return os.path.join(publication_dir(base_dir, index), carousel_dirname(index))


def _slide_final_in_dir(c_dir: str, index: int, slide: int) -> str:
    """Slide final dans un dossier carousel donné, avec fallback legacy slide_NN.jpg."""
    new_path = os.path.join(c_dir, slide_final_filename(index, slide))
    if not os.path.exists(new_path):
        old_path = os.path.join(c_dir, _slide_final_filename_legacy(slide))
        if os.path.exists(old_path):
            return old_path
    return new_path


def slide_final_path(base_dir: str, index: int, slide: int) -> str:
    """Chemin du slide final (post-PIL) : generated/carousel_003/slide_003_02.jpg.

    Fallback rétro-compat : si le format canonique est absent et que l'ancien
    format (slide_NN.jpg sans story_index) existe, retourne l'ancien chemin.
    """
    return _slide_final_in_dir(carousel_dir(base_dir, index), index, slide)


def carousel_dir_in(folder: str, base_dir: str, index: int) -> str:
    """Dossier carousel résolu d'abord dans `folder` (post relocalisé en to_move/
    rejected/), sinon sous generated/ (emplacement canonique)."""
    local = os.path.join(folder, carousel_dirname(index))
    return local if os.path.isdir(local) else carousel_dir(base_dir, index)


def slide_final_path_in(folder: str, base_dir: str, index: int, slide: int) -> str:
    """Slide final résolu dans le dossier carousel courant (`folder`), sinon generated/."""
    return _slide_final_in_dir(carousel_dir_in(folder, base_dir, index), index, slide)


def story_image_filename(index: int) -> str:
    """Nom de la Story Instagram dérivée d'un carousel : story_003.jpg."""
    return f"{STORY_PREFIX}{index:03d}.jpg"


def story_slide_path(slide_path: str) -> str:
    """Story 9:16 d'un slide (mode « slides » d'un compte scraping, §5.10 C11) :
    à côté du slide, `slide_003_02.jpg` → `story_slide_003_02.jpg` (même extension)."""
    folder, name = os.path.split(slide_path)
    return os.path.join(folder, f"{STORY_PREFIX}{name}")


def carousel_story_path(base_dir: str, index: int) -> str:
    """Chemin de la Story Instagram dérivée d'un carousel.

    Ordre de résolution (priorité décroissante) :
      1. generated/carousel_003/story_003.mp4   (carousel + musique, format vidéo)
      2. generated/carousel_003/story_003.jpg   (canonique, image fixe)
      3. generated/carousel_003/story.jpg       (legacy, rétro-compat)

    Format 1080x1920 (9:16). Cf. CLAUDE.md §5.10 C11 + §5.12.
    """
    c_dir     = carousel_dir(base_dir, index)
    mp4_path  = os.path.join(c_dir, f"{STORY_PREFIX}{index:03d}.mp4")
    if os.path.exists(mp4_path):
        return mp4_path
    new_path = os.path.join(c_dir, story_image_filename(index))
    if not os.path.exists(new_path):
        old_path = os.path.join(c_dir, "story.jpg")
        if os.path.exists(old_path):
            return old_path
    return new_path


# ──────────────────────────────────────────────────────────────────────────────
# Music (CLAUDE.md §5.12 — Pipeline Music)
# ──────────────────────────────────────────────────────────────────────────────

def music_filename(index: int) -> str:
    return f"{MUSIC_PREFIX}{index:03d}.wav"


def music_path(base_dir: str, index: int) -> str:
    """generated/music_003.wav — WAV brut généré par le subprocess music."""
    return os.path.join(publication_dir(base_dir, index), music_filename(index))


def music_prompt_filename(index: int) -> str:
    return f"{MUSIC_PROMPT_PREFIX}{index:03d}.txt"


def carousel_story_video_path(base_dir: str, index: int) -> str:
    """Canonique pour la Story dérivée du carousel en format vidéo (Phase 5)."""
    return os.path.join(carousel_dir(base_dir, index), f"{STORY_PREFIX}{index:03d}.mp4")


def carousel_music_video_path(base_dir: str, index: int) -> str:
    """Canonique pour la vidéo musique du child[0] du carousel (Phase 5)."""
    return os.path.join(carousel_dir(base_dir, index), f"slide_{index:03d}_00.mp4")


def slide_video_filename(index: int, slide: int) -> str:
    """Nom du slide animé : slide_003_02.mp4."""
    return f"slide_{index:03d}_{slide:02d}.mp4"


def slide_video_path(base_dir: str, index: int, slide: int) -> str:
    """Chemin du slide carousel animé (Wan2.2) : generated/carousel_003/slide_003_02.mp4.

    Pour slide == 0, c'est le MÊME fichier que carousel_music_video_path
    (slide_XXX_00.mp4) : l'animation et la vidéo-musique du child[0] partagent
    le même slot. Délégation explicite pour garder une source unique.
    """
    if slide == 0:
        return carousel_music_video_path(base_dir, index)
    return os.path.join(carousel_dir(base_dir, index), slide_video_filename(index, slide))


def slide_video_raw_filename(index: int, slide: int) -> str:
    """Nom de la copie propre d'un slide animé : slidevid_003_00.mp4."""
    return f"{SLIDE_VIDEO_RAW_PREFIX}{index:03d}_{slide:02d}.mp4"


def slide_video_raw_path(base_dir: str, index: int, slide: int) -> str:
    """generated/slidevid_003_00.mp4 — animation NUE d'un slide, avant musique.

    Son existence est la source de vérité « ce slide est animé » pour le mux
    musique : `slide_XXX_00.mp4` ne le dit pas (c'est le slot partagé animation ⊕
    vidéo-musique). Sans cette copie, ajouter une musique APRÈS avoir animé le
    slide 0 écrasait l'animation par une boucle du JPEG (§5.10 C14).
    """
    return os.path.join(publication_dir(base_dir, index), slide_video_raw_filename(index, slide))


def carousel_videos_before_music(base_dir: str, index: int) -> list:
    """Vidéos dérivées à retirer quand une nouvelle musique est demandée pour un carrousel.

    Slide 0 ANIMÉ (copie propre présente) : aucune — le mux repart de `slidevid_XXX_00.mp4`
    et remplace le slot ; les retirer au clic laissait Valider sur les images fixes jusqu'au
    passage du job musique (09/11/2026). Slide 0 fixe : l'ancienne vidéo-musique et la Story
    vidéo, refaites par le mux."""
    if os.path.exists(slide_video_raw_path(base_dir, index, 0)):
        return []
    return [p for p in (carousel_music_video_path(base_dir, index),
                        carousel_story_video_path(base_dir, index)) if os.path.exists(p)]


def slide_animation_path(base_dir: str, index: int, slide: int) -> str:
    """Clip propre de l'animation d'un slide — son existence dit « slide animé ».

    Slide 0 : `slidevid_XXX_00.mp4`, car le slot partagé peut n'être que la
    vidéo-musique du JPEG (§5.10 C14). Slides 1..N : le slot lui-même (muet).
    """
    if slide == 0:
        return slide_video_raw_path(base_dir, index, 0)
    return slide_video_path(base_dir, index, slide)


def slide_preloop_path(base_dir: str, index: int, slide: int) -> str:
    """generated/slidepre_003_02.mp4 — animation d'un slide AVANT boucle (§5.20).

    Existe ssi une boucle est appliquée à ce slide : son existence fait foi, le
    type enregistré dans `slides[i]` n'est qu'une indication.
    """
    return os.path.join(publication_dir(base_dir, index),
                        f"{SLIDE_PRELOOP_PREFIX}{index:03d}_{slide:02d}.mp4")


def slide_nude_path(base_dir: str, index: int, slide: int) -> str:
    """generated/003/slidenude_003_02.mp4 — animation d'un slide sans calque ni boucle."""
    return os.path.join(publication_dir(base_dir, index),
                        f"{SLIDE_NUDE_PREFIX}{index:03d}_{slide:02d}.mp4")


def slide_overlay_path(base_dir: str, index: int, slide: int) -> str:
    """generated/003/slideovl_003_02.png — calque PIL (RGBA) reposé sur l'animation."""
    return os.path.join(publication_dir(base_dir, index),
                        f"{SLIDE_OVERLAY_PREFIX}{index:03d}_{slide:02d}.png")


def get_mp4_duration(path: str) -> float | None:
    """Durée en secondes d'un fichier vidéo via ffmpeg -i. Retourne None si erreur ou absent."""
    if not os.path.exists(path):
        return None
    try:
        from core.pipeline_settings import ffmpeg_path
        ffmpeg = ffmpeg_path()
        r = subprocess.run(
            [ffmpeg, "-i", path, "-hide_banner"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stdout)
        if m:
            h, mn, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
            return h * 3600 + mn * 60 + s
    except Exception:
        pass
    return None


def video_dimensions_fps(path: str) -> tuple[int, int, float] | None:
    """(largeur, hauteur, fps) d'une vidéo via ffmpeg -i. None si absente ou illisible.

    Même raison que get_mp4_duration de ne pas utiliser ffprobe : il est absent du
    PATH sous Windows même quand ffmpeg est installé. Sert à construire une clôture
    AUX dimensions de la vidéo qu'elle prolonge : le filtre concat exige une
    résolution et un SAR identiques, et `build_closing` est figé en 1080x1920/24
    par défaut — un post en 1080x1350 ou à 16 fps sortait faux.
    """
    if not os.path.exists(path):
        return None
    try:
        from core.pipeline_settings import ffmpeg_path
        r = subprocess.run(
            [ffmpeg_path(), "-i", path, "-hide_banner"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        m = re.search(r"Stream #\d+:\d+.*: Video:.*?, (\d+)x(\d+)[^,]*(?:,[^,]*?)*?, ([\d.]+) fps", r.stdout)
        if m:
            return int(m.group(1)), int(m.group(2)), float(m.group(3))
    except Exception:
        pass
    return None


def video_codecs(path: str) -> tuple[str | None, str | None]:
    """(codec vidéo, codec audio) d'un fichier, via ffmpeg -i. None si illisible.

    Même raison que get_mp4_duration de ne pas utiliser ffprobe. Sert aux
    contrôles de format des destinations Buffer (H.264 / AAC recommandés) :
    l'information est consultative, d'où un `None` plutôt qu'une exception
    quand ffmpeg n'est pas joignable.
    """
    if not os.path.exists(path):
        return None, None
    try:
        from core.pipeline_settings import ffmpeg_path
        r = subprocess.run(
            [ffmpeg_path(), "-i", path, "-hide_banner"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        v = re.search(r"Stream #\d+:\d+.*: Video: (\w+)", r.stdout)
        a = re.search(r"Stream #\d+:\d+.*: Audio: (\w+)", r.stdout)
        return (v.group(1) if v else None), (a.group(1) if a else None)
    except Exception:
        return None, None


def video_has_audio_stream(path: str) -> bool:
    """True si la vidéo contient au moins une piste audio (via ffmpeg -i).

    N'utilise pas ffprobe (absent du PATH sur Windows même quand ffmpeg est installé,
    cf. get_mp4_duration). LTX-2 produit de l'audio, wan2.2 non → détection au runtime
    pour choisir entre mix (ducking) et remplacement de piste."""
    if not os.path.exists(path):
        return False
    try:
        from core.pipeline_settings import ffmpeg_path
        ffmpeg = ffmpeg_path()
        r = subprocess.run(
            [ffmpeg, "-i", path, "-hide_banner"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        return re.search(r"Stream #\d+:\d+.*: Audio:", r.stdout) is not None
    except Exception:
        return False


def tts_voices_dir(_work_dir: str) -> str:
    """Dossier des voix de reference du TTS clone (§5.7 R8).

    Dans le programme (PROG_PATH/models/tts/voices), partage entre comptes : une
    voix clonee est un asset du programme, pas d'un compte (c'est la cle globale
    REEL_VOICE de la configuration utilisateur qui designe LAQUELLE est utilisee). Le
    parametre `work_dir` est conserve pour ne pas toucher aux appelants — il
    n'est plus utilise.
    """
    return os.path.join(PROG_PATH, TTS_VOICES_SUBDIR)


def voice_ref_paths(work_dir: str, name: str) -> tuple[str, str]:
    """Nom de voix -> (chemin du wav, chemin de la transcription).

    Le .txt porte le texte EXACT du .wav : le mode ICL en a besoin, et sans lui
    il ne resterait que le x-vector (timbre sans debit). Meme radical pour les
    deux, c'est ce que resout `models/tts/qwen3_clone.resolve_voice`.
    """
    d = tts_voices_dir(work_dir)
    return os.path.join(d, f"{name}.wav"), os.path.join(d, f"{name}.txt")


def list_voice_refs(work_dir: str) -> list[str]:
    """Voix de reference utilisables, triees. Une voix sans transcription est
    ignoree : elle ne permettrait pas le clonage ICL."""
    d = tts_voices_dir(work_dir)
    if not os.path.isdir(d):
        return []
    names = []
    for entry in os.listdir(d):
        if not entry.endswith(".wav"):
            continue
        name = entry[: -len(".wav")]
        if os.path.exists(os.path.join(d, f"{name}.txt")):
            names.append(name)
    return sorted(names)


def find_logo(base_dir: str, prog_path: str) -> str | None:
    """Recherche le logo du compte avec fallback vers le logo global.

    Ordre : base_dir/logo.png -> base_dir/logo.jpg -> prog_path/logo.png -> prog_path/logo.jpg
    Retourne le premier chemin existant, ou None si aucun trouve.
    """
    for p in (
        os.path.join(base_dir, "logo.png"),
        os.path.join(base_dir, "logo.jpg"),
        os.path.join(prog_path, "logo.png"),
        os.path.join(prog_path, "logo.jpg"),
    ):
        if os.path.exists(p):
            return p
    return None
