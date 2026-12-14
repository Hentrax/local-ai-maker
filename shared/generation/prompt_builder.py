"""
generation/prompt_builder.py — Schéma structured output + prompt agrégé (GEN v2).

Source unique de vérité pour :
  - `build_story_schema(prompt_fields, content_type)` : le JSON Schema envoyé au backend
    LLM (story classique, carousel ou reel, + video_prompt/music_prompt selon les
    champs actifs).
  - `build_prompt(main_prompt, prompt_fields, content_type, is_scraping, news_context)` :
    le prompt final = instructions standards (par mode, anglais) + `=== CONTENT ===`
    (prompt principal) + `=== OUTPUT FIELDS ===` (un bloc `▸ "nom"` + instruction en
    dessous par champ actif, séparés par une ligne vide) + `=== SOURCE ARTICLES ===`
    (scraping : l'article, injecté auto).

DEUX formats d'instructions standards (décision 12/07/2026) : génération vs scraping
(le scraping porte le filtre « useless » + la consigne de source). Éditables dans
⚙️ Paramètres → 🎛️ Génération → 📤 Publications (clés GEN_STANDARD_INSTRUCTIONS_GENERATION / _SCRAPING).

**news_context (scraping)** : l'article source est injecté automatiquement — dans une
section `=== SOURCE ARTICLES ===` en fin de prompt. L'utilisateur n'a PLUS besoin de
mettre `{{news_context}}` dans son prompt principal. Rétro-compat : si `{{news_context}}`
est présent, il est substitué en place (à l'endroit choisi) et la section est omise.

Module LÉGER : aucun import streamlit — importable par le worker.
"""
import json

from core.untrusted import fence
from generation import holes
from generation.prompt_levels import merge_notes
from generation.prompt_fields import (FIELD_SPECS, MIN_ITEMS, PUBLISH_TIME_PATTERN,
                                      max_items_for)


# Les blocs standards sont ÉDITABLES (⚙️ Paramètres → 🎛️ Génération → 📤 Publications) et PARTAGÉS par
# les trois formats : ils ne nomment donc aucun champ. Tout ce qui dépend du format
# (où vont les hashtags, quel champ porte "useless") vit dans `_format_contract`,
# structurel et non éditable — sinon un texte personnalisé devient faux dès qu'un
# format est ajouté.
# NE PAS y remettre « no text outside the JSON », « no markdown », « no field other
# than those listed » : le structured output est appliqué comme grammaire GBNF, donc
# ces trois contraintes sont PHYSIQUEMENT garanties. Un modèle « thinking » les
# re-vérifie alors en boucle sans jamais pouvoir conclure — observé le 27/07/2026 :
# ~60 % du budget de raisonnement brûlé à se demander si « no markdown » visait le
# bloc de code ou le contenu des chaînes. N'écrire ici que ce qui porte sur le FOND.
# Le plafond de 10 hashtags a été RETIRÉ d'ici : `generate_posts` tronque déjà au-delà
# de 10 sur le champ porteur (story.py, `_truncate_hashtags` + log INFO). Une consigne
# qui double une garantie appliquée en aval ne coûte que du budget de raisonnement —
# même famille que « no markdown » ci-dessus. Elle avait un second effet, moins visible :
# annoncer un plafond PRÉSUPPOSE qu'il y a des hashtags, alors que c'est au template de
# le décider.
DEFAULT_STANDARD_INSTRUCTIONS_GENERATION = """\
Write the post described below. Follow the instruction given under each output field."""


DEFAULT_STANDARD_INSTRUCTIONS_SCRAPING = """\
Write the post described below, based on the source material in the "SOURCE ARTICLES"
section. It may contain several sources covering the same event. Follow the instruction given under each output field.

- Credit every source you used, not only the first one.
- Build the post around ONE thread: the main fact and what makes it matter. A fact from any source enters only if it serves that thread; a neighbouring announcement (a second product, a demo) gets one slide or segment at most."""


# Contrat de sortie propre au format — dérivé, jamais éditable (cf. commentaire
# ci-dessus). Une entrée par content_type : (règle de rédaction, cible du "useless").
_FORMAT_CONTRACT: dict[str, tuple[str, str]] = {
    # Le contrat n'exige QUE ce que le code valide en aval. Pour `story`, plus rien sur
    # la fin de la légende : l'ancienne garde « ponctuation finale ou # » datait d'avant
    # la grammaire GBNF (une sortie coupée est désormais un JSON incomplet, déjà relancé),
    # et sa règle faisait buter le modèle sur une légende finissant par un emoji —
    # même raison que le retrait côté carousel. Plus rien non plus sur les hashtags :
    # leur présence ET leur place sont un choix de template. « any hashtags come after
    # the text » au-dessus d'un template qui dit « No hashtags. » faisait buter le
    # modèle (raisonnement relevé le 04/10/2026 : « This is confusing »).
    # Même chose pour le carousel et le reel (07/10/2026 : un compte en génération sans
    # hashtag bouclait 20 fois) : aucun format n'exige plus de « # ».
    "story": (
        "",
        'return exactly "useless" as the "story" and leave every other field empty',
    ),
    "carousel": (
        # PAS de règle de ponctuation finale ici, contrairement au format story :
        # elle n'est pas validée en aval (seul « caption non vide » l'est) et elle contredit les templates qui terminent par un appel à
        # commenter, emoji compris. Observé dans le raisonnement streamé : le modèle
        # butait en boucle sur « ends with an emoji, not a punctuation mark ». Une
        # consigne que rien n'applique ne coûte que du budget de réflexion (§5.2bis G3bis).
        "",
        'return exactly "useless" as the "caption" and leave every other field empty',
    ),
    "reel": (
        # Le reel dit seulement ce qui ne va PAS dans les segments (lus à voix haute) :
        # « No hashtags. » dans le template reste compatible.
        '"outro" carries the source credits; the segment texts carry no credits and '
        'no hashtags — they are read aloud.',
        # « leave "segments" empty » était impossible (minItems) ; « leave the segment fields
        # empty » laissait la musique en suspens (audits du 24 et du 28/11/2026).
        'return exactly "useless" as the "outro" and leave every other field empty',
    ),
}


# Ligne ajoutée au contrat en mode photo. Le modèle REÇOIT l'image ; sans cette
# ligne il peut la traiter comme une simple illustration et écrire à côté, à partir
# du seul thème du template.
_PHOTO_CONTRACT_RULE = (
    "- An image is attached to this message. Write the post about what is actually "
    "in it — subject, setting, details you can see. Never describe an image you "
    "would have imagined."
)


# Ligne ajoutée au contrat en mode première + dernière image (§5.2bis G10). Le
# guide H3 (FL2VA, §3.2) veut un CHEMIN entre deux images, pas une scène qui se
# développe depuis la première : sans elle, l'instruction vidéo d'un template écrit
# pour l'image → vidéo fait décrire au modèle une action qui ne finit pas sur la
# dernière image.
_LAST_FRAME_CONTRACT_RULE = (
    '- "scenes[].video_prompt" describes the continuous path from the scene\'s first '
    'image to its last image: the starting state, the observable changes in between, '
    'and the final pose, placement and framing of the last image, reached at the very '
    'end. Never describe the two images as two separate still scenes.'
)


# Ligne ajoutée au contrat en mode chaîne (§5.2bis G11). La grammaire retire déjà
# `image_prompt` des scènes suivantes ; cette ligne dit POURQUOI au rédacteur, sinon
# il écrit pour chaque scène un départ sans rapport avec l'arrêt précédent.
_CHAIN_CONTRACT_RULE = (
    '- Only "scenes[0]" has an "image_prompt". Every scene after it starts on the last '
    'image of the scene before it: its "video_prompt" opens on that image and leaves it.'
)


# Ligne ajoutée au contrat d'un clip musical (§5.2bis G13). La chanson est fournie
# au modèle vidéo à part et le code écrit les balises ref2v autour de la performance
# (`music_clip.plan_prompt`) : le rédacteur ne doit écrire ni l'une ni les autres.
_MUSIC_CLIP_CONTRACT_RULE = (
    '- This is a music video: its scenes play in order, each cut sharp against the next, '
    'and in every scene the same singer sings along to the song and dances to its beat. '
    'The video has {count} scenes. Each scene continues the video where the one before '
    'stopped: it never reuses an outfit, a move or a sentence of another scene. '
    '"scenes[].image_prompt" is the opening frame of its scene. "scenes[].video_prompt" '
    'describes what is seen (moves, expression, camera, outfits, places), in English, '
    'without lyrics, dialogue, sound description or reference tags: the song is supplied '
    'separately.'
)


# Ligne ajoutée au contrat d'un carrousel à UNE slide (« 🖼️ Photo seule » du mode Histoire,
# §5.22 H5octies) : le schéma impose déjà la cardinalité, cette ligne dit POURQUOI au rédacteur.
_SINGLE_SLIDE_CONTRACT_RULE = (
    '- This post is a single picture: "slides" holds exactly one slide, the one picture that '
    'says it all. Never write several views of the moment.'
)


# Carrousel d'une scène du Studio Histoire (§5.28 SH18) : le rédacteur ne fait que la légende et la LISTE
# des photos. Il n'écrit aucun prompt d'image : une étape suivante, qui connaît les références
# (lieux, objets, personnes) et la tenue décidée pour la scène, écrit le prompt de chaque photo.
# Règle GÉNÉRALE, valable pour tout compte et tout carrousel : aucune consigne taillée pour un cas.
_PHOTOS_CONTRACT_RULE = (
    '- "slides[].photo" says what the photograph of its slide shows, and nothing else: who is in it, '
    'what they are doing, where, how far they are from the camera (the framing) and what they hold. '
    'Name every person, place and object by its name, as the scene calls it. Never describe the look '
    'of anything that has a name (a person, a place, an object) and never what anyone wears: the '
    'pictures and the outfit are supplied later by another step. '
    'The main character of the scene is in every photo, in frame with their face or their whole figure, '
    'or by the part of them that wears or holds what the photo is about; the first photo, the cover, '
    'shows their face. Vary the framings: wide shots, medium shots, close-ups on a detail. Each photo '
    'shows something the others do not (another part of the place, another action, a detail, the '
    'view) — never the same picture again with another pose.'
)


def _format_contract(content_type: str, is_scraping: bool, allow_useless: bool = True,
                     is_photo: bool = False, last_frame: bool = False,
                     chain: bool = False, music_clip: bool = False,
                     scene_count: int = 1, slide_count: int | None = None,
                     photos: bool = False) -> str:
    """Lignes de contrat dépendant du format, ajoutées sous les instructions standards.

    `allow_useless=False` : l'article a été choisi À LA MAIN (rescan), le filtre n'a
    donc pas lieu d'être — on l'INVERSE explicitement au lieu de le taire. Laisser la
    consigne « écarte si… » alors qu'aucun critère n'accompagne la demande donne au
    modèle une décision sans référence : il peut écarter en silence un article qu'on
    lui a justement demandé de rattraper.
    """
    rule, useless = _FORMAT_CONTRACT.get(content_type, _FORMAT_CONTRACT["story"])
    lines = [f"- {rule}"] if rule else []
    if is_photo:
        lines.append(_PHOTO_CONTRACT_RULE)
    if last_frame:
        lines.append(_LAST_FRAME_CONTRACT_RULE)
    if chain:
        lines.append(_CHAIN_CONTRACT_RULE)
    if music_clip:
        lines.append(_MUSIC_CLIP_CONTRACT_RULE.format(count=scene_count))
    if content_type == "carousel" and slide_count == 1:
        lines.append(_SINGLE_SLIDE_CONTRACT_RULE)
    if content_type == "carousel" and photos:
        lines.append(_PHOTOS_CONTRACT_RULE)
    if is_scraping and allow_useless:
        lines.append(
            f"- If the article is not worth publishing according to the criteria given "
            f"below, {useless}."
        )
    elif is_scraping:
        lines.append(
            "- This article was picked manually for reprocessing: always publish it. "
            "Never return \"useless\"."
        )
    return "\n".join(lines)


# Contrat d'une publication de SUIVI (une source arrive sur un sujet déjà publié).
#
# Le critère porte sur l'IMPACT, pas sur le diff avec ce qui est sorti. Mesuré le
# 06/08/2026 sur un cas réel, gemma-4-12b, 3 tirages par variante : « ce fait est-il
# déjà couvert ? » fait refuser 0/3, « est-ce que ça compte ? » 4/6 — parce que le
# diff est une comparaison dont la réponse est toujours « pas tout à fait », donc le
# modèle trouve toujours une nuance et n'inscrit jamais le refus, là où le jugement
# éditorial est le registre dans lequel il refuse volontiers (le filtre `useless`
# écarte déjà ~58 % des sujets). Sur le cas inverse — il y a une vraie nouveauté — il
# écrit 3/3 : le critère plus exigeant ne coupe pas ce qu'il faut garder.
#
# NE PAS y ajouter un champ liste (« énumère d'abord les faits neufs ») : mesuré, ça
# fait TOMBER le refus de 4/6 à 1/3. Un tableau vide se lit comme ne pas répondre à
# la consigne, donc le modèle trouve de quoi le remplir. Utile pour énumérer, nuisible
# pour juger.
#
# Les sous-consignes du dernier point (05/11/2026) portent sur le CONTENU d'un
# suivi qui passe, jamais sur la décision : sans elles, le modèle remplissait les
# « 7 slides » du template avec le post déjà publié (§5.21 T13). Elles viennent après
# les lignes de décision, qu'elles ne doivent pas déplacer.
FOLLOW_UP_CONTRACT = """
- This is a FOLLOW-UP post. The "ALREADY PUBLISHED" section is what the reader has already
  been told about this event. Never restate it and never credit it as a source.
- A follow-up is worth publishing only if the new sources bring something that MATTERS on
  its own in the AI field: a new capability, a new incident, a new risk, a decision, or a
  result that changes how this event should be understood. Judge it as an editor would —
  would this be news to someone who follows AI?
- Extra detail on the same announcement does NOT qualify, however accurate: rewording,
  more figures on a claim already made, naming, pricing, availability, or one more
  benchmark on the same capability.
- If nothing in "NEW SOURCES" clears that bar, return exactly "published" as the "caption"
  and leave "slides" empty. Most follow-ups do not clear it, and that is the expected
  outcome — do not manufacture a post out of leftovers.
- Otherwise write the post about what clears the bar, and nothing else:
  - These rules override the slide count given above.
  - Every slide carries a fact absent from "ALREADY PUBLISHED". Before keeping a slide,
    look for its fact in "ALREADY PUBLISHED": if it is there, even with other words or as
    a more precise figure, drop the slide. Never repeat a fact from one slide to another.
  - The post must still make sense to someone who never saw the first one: the first slide
    and the caption name the subject in a few words (who, what) as the frame of the new
    fact. That frame is one clause — never a slide of its own, never the earlier figures.
  - One slide per new fact. Stop when the new facts run out: a short follow-up is the
    expected outcome, a padded one is a failure.
  - Never reuse the last slide of "ALREADY PUBLISHED"."""

# Le contrat ci-dessus est écrit pour le carousel (texte mesuré, inchangé). Un autre
# format le reçoit dans SES mots : champ qui porte le verdict (celui que lit
# `story._verdict`), nom de ses éléments, ce qui pose le sujet. ia_actus #7165
# (23/11/2026) : un reel lisait « the first slide and the caption », relu 113 fois
# faute de slide et de légende, budget de raisonnement épuisé, réponse bâclée.
_FOLLOW_UP_WORDS = {
    # format : (champ du verdict, élément, phrase qui pose le sujet)
    "reel":  ('"outro"', "segment", "the first segment names"),
    "video": ('"story"', "scene", 'the "story" names'),
}


def follow_up_contract(content_type: str) -> str:
    """`FOLLOW_UP_CONTRACT` dans les mots du format (le carousel l'a tel quel)."""
    words = _FOLLOW_UP_WORDS.get(content_type)
    if not words:
        return FOLLOW_UP_CONTRACT
    verdict, item, frame = words
    return (FOLLOW_UP_CONTRACT
            .replace('as the "caption"\n  and leave "slides" empty.',
                     f'as the {verdict};\n  the {item}s are then thrown away.')
            .replace("the first slide\n    and the caption name", frame)
            .replace("slide", item))

# Publications récentes du compte (option `gen_recent_posts`). Sans la consigne, une
# liste de ce qui précède se lit comme une suite à prolonger ; avec, comme ce qu'il
# ne faut pas refaire (mesuré en Histoire, `histoire/beat._PROPOSED`).
RECENT_POSTS_CONTRACT = (
    "These are already out on this account: write about another situation, "
    "another place and another object."
)

# Verdict « tout est déjà sorti ». DISTINCT de "useless", qui ferme le sujet
# DÉFINITIVEMENT (`mark_useless` → STATE_USELESS, §5.21 T9) : un suivi sans matière
# ne dit pas que l'événement n'avait pas d'intérêt, il dit que le lecteur le connaît
# déjà. Les confondre condamnerait le sujet sur la foi d'une source redondante.
ALREADY_PUBLISHED = "published"


def source_check_args(source_check) -> dict:
    """Arguments de `build_prompt` tirés du `source_check` d'un job story — partagé
    par `generate_posts` et le rejeu du prompt (/template), qui doit composer à
    l'identique."""
    sc = source_check or {}
    return {"source_theme": sc.get("theme") or "",
            "source_count": len(sc.get("sources") or []),
            "source_followup": bool(sc.get("followup"))}


def _resolve_standard_instructions(is_scraping: bool) -> str:
    """Lit le bloc standard du mode dans la config, fallback sur le défaut du module."""
    from core.pipeline_settings import load_config
    uc = load_config()
    if is_scraping:
        return uc.get("GEN_STANDARD_INSTRUCTIONS_SCRAPING") or DEFAULT_STANDARD_INSTRUCTIONS_SCRAPING
    return uc.get("GEN_STANDARD_INSTRUCTIONS_GENERATION") or DEFAULT_STANDARD_INSTRUCTIONS_GENERATION


def _items_array(content_type: str, exact_count: int | None = None,
                 include_video: bool = False, include_last: bool = False,
                 include_text: bool = True, photos: bool = False) -> dict:
    """Tableau de plans (slides de carousel / segments de reel) : texte + image.
    `include_text=False` : carousel dont les slides n'affichent aucun texte — chaque
    slide n'est que son `image_prompt`, le modèle ne PEUT pas en écrire un.
    `photos` : carrousel d'une scène du Studio Histoire — le champ de la slide est `photo` (ce que la
    photo montre), jamais `image_prompt` : le prompt de l'image est écrit plus loin (§5.28 SH18).

    BORNÉ (`minItems`/`maxItems`) : llama.cpp convertit ce schéma en grammaire GBNF,
    donc la cardinalité est imposée au décodage — le modèle ne peut pas partir en
    génération infinie. Un tableau non borné l'y autorise, et la seule consigne en
    prose ne l'en empêche pas.

    Le plafond dépend du format : celui du carousel vient de l'API Instagram,
    celui du reel de sa durée (cf. `max_items_for`).
    """
    properties = {"photo" if photos else "image_prompt": {"type": "string"}}
    if include_text:
        properties = {"text": {"type": "string"}, **properties}
    required = list(properties)
    if include_video:
        # `last_image_prompt` (mode première + dernière image) ENTRE les deux : la
        # grammaire impose l'ordre, l'arrivée est donc décidée avant le chemin.
        properties = {"image_prompt": {"type": "string"}}
        if include_last:
            properties["last_image_prompt"] = {"type": "string"}
        properties["video_prompt"] = {"type": "string"}
        required = list(properties)
    schema = {
        "type": "array",
        "minItems": exact_count if exact_count is not None else MIN_ITEMS,
        "maxItems": exact_count if exact_count is not None else max_items_for(content_type),
        "items": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }
    return schema


def _chain_scenes(count: int) -> dict:
    """Scènes du mode chaîne : un tuple (`prefixItems`), où seule la première scène
    porte l'image d'ouverture. Les suivantes n'ont QUE leur image d'arrêt et leur
    trajet — la grammaire interdit physiquement d'écrire un départ qui ne servirait
    pas (le clip démarre sur le fichier de l'arrêt précédent)."""
    def scene(first: bool) -> dict:
        props = {"image_prompt": {"type": "string"}} if first else {}
        props["last_image_prompt"] = {"type": "string"}
        props["video_prompt"] = {"type": "string"}
        return {"type": "object", "properties": props, "required": list(props)}
    return {
        "type": "array",
        "prefixItems": [scene(i == 0) for i in range(count)],
        "minItems": count,
        "maxItems": count,
    }


def _add_publish_time(props: dict, required: list, prompt_fields: dict) -> None:
    """Heure de publication (option Histoire), commune aux quatre formats. Le
    `pattern` passe dans la grammaire GBNF : le format « HH:MM » est garanti au
    décodage, pas seulement demandé."""
    if "publish_time" in prompt_fields:
        props["publish_time"] = {"type": "string", "pattern": PUBLISH_TIME_PATTERN}
        required.append("publish_time")



def _add_subject(props: dict, required: list, prompt_fields: dict) -> None:
    """Sujet de la publication (option `gen_recent_posts`), commun aux quatre formats,
    au premier niveau : il résume la publication entière, pas un plan."""
    if "subject" in prompt_fields:
        props["subject"] = {"type": "string"}
        required.append("subject")


# Contrôle des sources d'un sujet (§5.21 T14). Le titre du sujet est écrit d'après
# son PREMIER article : il en nomme l'angle, pas l'événement. Mesuré le 02/10/2026
# (gemma-4-12b) : présenté comme « l'événement », il faisait exclure 5 sources sur 7
# d'un sujet Witcher 3 parfaitement homogène (« dévoile l'horaire » → la sortie, le
# patch et les chiffres Steam devenaient « d'autres annonces »). Avec la consigne
# ci-dessous : 0 exclusion sur 4 témoins homogènes (DevDay 14 sources, Starship 12,
# Witcher 7, frontière 3), et l'intrus de la story 5428 exclu.
# Un jugement PAR SOURCE (tuple `prefixItems`), jamais une liste ouverte « énumère
# les sources hors sujet » : une liste vide se lit comme une consigne non remplie
# (cf. FOLLOW_UP_CONTRACT), le modèle trouverait de quoi la remplir.
def _source_check_contract(theme: str, count: int) -> str:
    return (
        f"- The {count} sources were grouped under the topic « {theme} ». SOURCE 1 is "
        "the article that defined it. The title only names the angle of that first "
        "article: the topic is the underlying event it reports (a release, a study, "
        "an incident, a decision), taken broadly.\n"
        '- In "source_check", judge every SOURCE: "same_event" is true when it belongs '
        "to that event — its launch, new details, figures, fixes, reactions, "
        "consequences — and false only when it reports another subject that exists on "
        "its own (a different study, product or decision), even if its theme is close.\n"
        "- Write the post only from the sources judged true, and credit only those."
    )


def _followup_source_check_contract(theme: str, count: int) -> str:
    """Suivi : aucune source n'a défini le sujet, toutes sont jugées contre la
    publication déjà parue (ia_actus #7088 : Spaces, appels et enquête Reuters
    rattachés au lancement du chat vidéo de Muse)."""
    return (
        f"- The {count} NEW SOURCES were attached to the event of « {theme} », the one "
        'told in "ALREADY PUBLISHED".\n'
        '- In "source_check", judge every SOURCE: "same_event" is true when it reports '
        "that same event — new details, figures, fixes, reactions, consequences — and "
        "false when it reports another subject that exists on its own (another feature, "
        "product, study, incident or decision), even from the same company or about the "
        "same product.\n"
        "- Write the post only from the sources judged true, and credit only those. If "
        'none is true, the follow-up has nothing new: return "published".'
    )


def _source_check_schema(count: int) -> dict:
    """Un verdict par source, dans l'ordre, numéro imposé par la grammaire."""
    return {
        "type": "array",
        "prefixItems": [{
            "type": "object",
            "properties": {"source": {"const": k}, "same_event": {"type": "boolean"}},
            "required": ["source", "same_event"],
            "additionalProperties": False,
        } for k in range(1, count + 1)],
        "minItems": count,
        "maxItems": count,
    }


PRIORITY_LEVELS = (1, 2, 3, 4, 5)


def priority_grid_of(grid, is_scraping: bool = True) -> str:
    """Grille de priorités à appliquer : celle du compte en scraping, `""` sinon (vide,
    ou pas un compte en scraping = ni note au schéma ni section au prompt)."""
    return (grid or "").strip() if is_scraping and isinstance(grid, str) else ""


def _priority_contract(grid: str, allow_useless: bool = True) -> str:
    """Section du prompt qui porte la grille du compte (§5.5 S8). Texte de l'utilisateur,
    non d'inconnus : pas de balisage `fence`.

    La grille porte AUSSI le filtre du compte (« Écarte si… / Publie seulement… »,
    migration du 23/11/2026). L'ancienne phrase « the grid only ranks… follows the
    criteria below alone » renvoyait le modèle à ces mêmes critères en lui disant qu'ils
    ne décidaient pas : relue jusqu'à 54 fois, budget épuisé (audit du 24/11/2026). Reste
    la leçon de la régression 6610 : un niveau ne rend jamais l'article publiable."""
    useless = (
        " A level never makes the article worth publishing: when the grid discards "
        "it, return \"useless\" with priority 1, whatever level it would get."
        if allow_useless else ""
    )
    return (
        "- Rate the priority of the article from 1 to 5 with the PRIORITY GRID below. "
        "Classify the main fact of the article: ask the questions of the grid in order, "
        "from level 5 down to level 1; the first level that applies gives the rating. "
        "Return it as \"priority\", and in \"priority_reason\" one short sentence, in "
        "French, naming the fact that settled the level." + useless + "\n\n"
        "=== PRIORITY GRID ===\n" + grid
    )


def normalize_priority(parsed: dict) -> None:
    """Note lue dans la sortie du LLM : entier 1-5 et raison, ou les deux retirés."""
    reason = str(parsed.pop("priority_reason", "") or "").strip()
    raw = parsed.pop("priority", None)
    try:
        level = int(raw)
    except (TypeError, ValueError):
        return
    if level in PRIORITY_LEVELS:
        parsed["priority"] = level
        parsed["priority_reason"] = reason


def _with_priority(schema: dict) -> dict:
    """Ajoute la note (raison d'abord : la grammaire l'écrit avant le chiffre)."""
    props = {**schema["properties"],
             "priority_reason": {"type": "string"},
             "priority": {"type": "integer", "enum": list(PRIORITY_LEVELS)}}
    return {**schema, "properties": props,
            "required": [*schema["required"], "priority_reason", "priority"]}


def build_story_schema(prompt_fields: dict, content_type: str,
                       scene_count: int = 1, source_count: int = 0,
                       chain: bool = False, priority_grid: str = "",
                       slide_count: int | None = None,
                       source_followup: bool = False,
                       photos: bool = False, hole_spec: dict | None = None,
                       studio_post: bool = False) -> dict:
    """JSON Schema du structured output, précédé du contrôle des sources d'un sujet
    quand il en a au moins deux, ou au moins une dans un suivi (`source_followup`,
    §5.21 T14) — EN TÊTE : la grammaire fait écrire les
    propriétés dans l'ordre, le modèle juge donc ses sources avant de rédiger.
    `priority_grid` non vide : note 1-5 en fin de schéma (§5.5 S8).
    `slide_count` : nombre EXACT de slides d'un carrousel (1 = « 🖼️ Photo seule »), None = libre.
    `photos` : carrousel d'une scène du Studio Histoire, dont chaque slide porte `photo`, pas `image_prompt`.
    `hole_spec` (`generation/holes.spec`) : textes à trous — `holes` en tête, sans les champs que le code assemble.
    `studio_post` : vidéo du Studio dont seul le TEXTE de la publication est demandé — pas de `scenes` (vidéo du
    Studio Histoire, `generate_posts`, et banc des fusions, variante P)."""
    schema = _format_schema(prompt_fields, content_type, scene_count, chain, slide_count, photos, studio_post)
    schema = holes.shape_schema(schema, hole_spec, content_type)
    if (priority_grid or "").strip():
        schema = _with_priority(schema)
    if source_count < (1 if source_followup else 2):
        return schema
    return {
        "type": "object",
        "properties": {"source_check": _source_check_schema(source_count),
                       **schema["properties"]},
        "required": ["source_check", *schema["required"]],
    }


def _format_schema(prompt_fields: dict, content_type: str, scene_count: int = 1,
                   chain: bool = False, slide_count: int | None = None,
                   photos: bool = False, studio_post: bool = False) -> dict:
    """JSON Schema du structured output.

    - image    : {story, image_prompt} (+ music_prompt si actif)
    - vidéo    : {story, scenes:[{image_prompt, [last_image_prompt,] video_prompt}]}
    - carousel : {caption, slides:[{[text,] image_prompt|photo}]} (+ music_prompt si actif) —
                 `text` seulement avec le champ `slide_text`
    - reel     : {segments:[{text, image_prompt}], outro} (+ music_prompt si actif)

    Tous les champs du schéma sont `required` : la grammaire garantit leur présence.
    Une valeur vide reste possible (ex : "useless") et est gérée en aval (moissonnage).
    """
    if content_type == "video":
        count = max(1, min(int(scene_count), 10))
        props = {"story": {"type": "string"}}
        if not studio_post:
            props["scenes"] = (_chain_scenes(count) if chain else
                               _items_array(content_type, exact_count=count, include_video=True,
                                            include_last="last_frame" in prompt_fields))
        required = list(props)
        if "music" in prompt_fields:
            props["music_prompt"] = {"type": "string"}
            required.append("music_prompt")
        _add_publish_time(props, required, prompt_fields)
        _add_subject(props, required, prompt_fields)
        return {"type": "object", "properties": props, "required": required}

    if content_type == "carousel":
        props = {
            "caption": {"type": "string"},
            # Le texte d'une slide n'est demandé que si le template le fait superposer
            # (champ `slide_text`, actif avec `carousel_text_overlay`).
            "slides":  _items_array(content_type, exact_count=slide_count,
                                    include_text="slide_text" in prompt_fields,
                                    photos=photos),
        }
        required = ["caption", "slides"]
        if "music" in prompt_fields:
            props["music_prompt"] = {"type": "string"}
            required.append("music_prompt")
        _add_publish_time(props, required, prompt_fields)
        _add_subject(props, required, prompt_fields)
        return {"type": "object", "properties": props, "required": required}

    if content_type == "reel":
        props = {
            "segments": _items_array(content_type),
            "outro":    {"type": "string"},
        }
        required = ["segments", "outro"]
        if "music" in prompt_fields:
            props["music_prompt"] = {"type": "string"}
            required.append("music_prompt")
        _add_publish_time(props, required, prompt_fields)
        _add_subject(props, required, prompt_fields)
        return {"type": "object", "properties": props, "required": required}

    props    = {"story": {"type": "string"}}
    required = ["story"]
    # Mode photo : pas de champ image dans les champs actifs → pas d'image_prompt au
    # schéma. La grammaire GBNF interdit alors PHYSIQUEMENT au modèle d'en inventer un
    # (§5.23) — c'est ce qui rend inutile toute consigne « ne décris pas d'image ».
    if "image" in prompt_fields:
        props["image_prompt"] = {"type": "string"}
        required.append("image_prompt")
    if "music" in prompt_fields:
        props["music_prompt"] = {"type": "string"}
        required.append("music_prompt")
    _add_publish_time(props, required, prompt_fields)
    _add_subject(props, required, prompt_fields)
    return {"type": "object", "properties": props, "required": required}


# Nom affiché d'un champ dans « OUTPUT FIELDS », par (content_type, clé de champ).
# Absent → le json_key du spec.
_FIELD_NAMES: dict[tuple, str] = {
    ("carousel", "story"): '"caption"',
    ("carousel", "image"): '"slides[].image_prompt"',
    ("reel",     "story"): '"segments[].text"',
    ("reel",     "image"): '"segments[].image_prompt"',
    ("video",    "story"): '"story"',
    ("video",    "image"): '"scenes[].image_prompt"',
    ("video",    "last_frame"): '"scenes[].last_image_prompt"',
    ("video",    "video"): '"scenes[].video_prompt"',
}


def _shape_hint(schema: dict) -> str:
    """Squelette du JSON attendu, rendu DEPUIS le schéma.

    Les noms de champs seuls (`segments[].text`) laissent la structure ambiguë : le
    modèle re-dérive « tableau d'objets ? deux tableaux ? » à chaque vérification.
    Montrer la forme tranche la question une fois. Dérivé du schéma et non écrit à
    la main : il ne peut pas diverger de ce que la grammaire accepte réellement.
    """
    def render(node: dict) -> str:
        if "const" in node:
            return json.dumps(node["const"], ensure_ascii=False)
        t = node.get("type")
        if t == "object":
            inner = ", ".join(f'"{k}": {render(v)}'
                              for k, v in node.get("properties", {}).items())
            return "{" + inner + "}"
        if t == "array":
            # Tuple (`prefixItems`) : chaque position est rendue — c'est justement
            # l'ordre des éléments que la grammaire impose.
            if node.get("prefixItems"):
                return "[" + ", ".join(render(i) for i in node["prefixItems"]) + "]"
            return "[" + render(node.get("items", {})) + ", ...]"
        return "..."
    return render(schema)


def _field_block(spec, instruction: str, content_type: str, chain: bool = False,
                 photos: bool = False) -> str:
    """Un bloc de « OUTPUT FIELDS » : le nom du champ (JSON) sur sa PROPRE ligne (marqueur
    ▸ pour le faire ressortir), l'instruction optionnelle en dessous. La séparation par
    ligne évite que le nom se noie dans une instruction qui contient elle-même des « - »."""
    name  = _FIELD_NAMES.get((content_type, spec.key), f'"{spec.json_key}"')
    if chain and (content_type, spec.key) == ("video", "image"):
        name = '"scenes[0].image_prompt"'      # seule la scène d'ouverture en a une
    if photos and (content_type, spec.key) == ("carousel", "image"):
        # La consigne image d'un template écrivait un prompt : ici la slide ne porte que `photo`, dont la
        # règle est celle du contrat — l'instruction du template ne s'applique plus.
        name, instruction = '"slides[].photo"', ""
    block = f"▸ {name}"
    if instruction:
        block += f"\n{instruction}"
    return block


# Champs d'une vidéo qui vivent dans `scenes[]` : absents d'une publication `studio_post`.
_SCENE_FIELD_KEYS = ("image", "last_frame", "video")

ACCOUNT_RULE = ("Every post of this account follows what is written above; where the template "
                "below says otherwise, the template wins.")


def build_prompt(main_prompt: str, prompt_fields: dict, content_type: str,
                 is_scraping: bool, standard_instructions: str | None = None,
                 news_context: str = "", allow_useless: bool = True,
                 published_context: str = "", scene_context: str = "",
                 is_photo: bool = False, scene_count: int = 1,
                 recent_context: str = "", source_theme: str = "",
                 source_count: int = 0, chain: bool = False,
                 music_clip: bool = False, priority_grid: str = "",
                 slide_count: int | None = None,
                 source_followup: bool = False, photos: bool = False,
                 account_text: str = "", hole_spec: dict | None = None,
                 level_notes: dict | None = None, studio_post: bool = False) -> str:
    """Prompt agrégé final envoyé au LLM.

    Structure : {standard_instructions} + === CONTENT === {main_prompt} + === OUTPUT
    FIELDS === (une ligne par champ actif) [+ === SOURCE ARTICLES === {news_context}].
    Le prompt principal (thème) vient AVANT la liste des champs ; l'article source
    (scraping) vient en toute fin.

    `news_context` (scraping) : injecté automatiquement en section dédiée. Rétro-compat :
    si `{{news_context}}` est présent dans `main_prompt`, il est substitué en place et la
    section est omise. `standard_instructions=None` → résolu selon `is_scraping` (§3.3).

    `source_theme` + `source_count` ≥ 2 : publication d'un sujet multi-sources, dont
    le rédacteur juge chaque source avant d'écrire (§5.21 T14, `source_check_args`).

    `level_notes` : {clé de champ : texte} des niveaux TYPE puis MODÈLE (`generation/prompt_levels.joined`,
    §5.2bis G17) — placés AVANT les notes du template dans les notes de chaque champ actif, avec ou
    sans textes à trous (source unique de cette injection).

    `studio_post` (vidéo seulement) : seul le texte de la publication est demandé, sans `scenes` — ni leurs
    champs (`image`, `last_frame`, `video`) dans OUTPUT FIELDS, ni dans `Shape:` (vidéo du Studio, et banc des fusions, variante P).
    """
    if level_notes:
        # La consigne par défaut d'un champ (celle d'une note vide) s'efface quand le type ou le modèle
        # apporte la sienne : elle la doublonnerait (musique : Stable Audio, 23/11/2026).
        def _own(k, v):
            spec = next((s for s in FIELD_SPECS if s.key == k), None)
            default = (spec.default_instruction or "").strip() if spec else ""
            return "" if level_notes.get(k) and default and (v or "").strip() == default else v
        prompt_fields = {k: merge_notes(level_notes.get(k, ""), _own(k, v)) for k, v in prompt_fields.items()}
    if standard_instructions is None:
        standard_instructions = _resolve_standard_instructions(is_scraping)

    body = main_prompt or ""
    article_section = ""
    if news_context:
        # Articles scrapés = texte d'inconnus : balisés pour ne pas se lire comme
        # des consignes, quel que soit l'endroit où ils atterrissent (F22).
        news_context = fence(news_context, "SOURCES")
        if "{{news_context}}" in body:
            body = body.replace("{{news_context}}", news_context)   # legacy : en place
        else:
            article_section = news_context                          # nouveau : section dédiée

    priority_grid = priority_grid_of(priority_grid, is_scraping)
    source_followup = bool(source_followup and published_context)
    check = bool(is_scraping and source_theme
                 and source_count >= (1 if source_followup else 2))
    hidden = holes.hidden_keys(hole_spec)
    field_blocks = [
        _field_block(spec, prompt_fields[spec.key], content_type, chain, photos)
        for spec in FIELD_SPECS if spec.key in prompt_fields and spec.key not in hidden
        and not (studio_post and content_type == "video" and spec.key in _SCENE_FIELD_KEYS)
    ]
    if hole_spec:
        names = {spec.key: _FIELD_NAMES.get((content_type, spec.key), f'"{spec.json_key}"')
                 for spec in FIELD_SPECS}
        if chain and content_type == "video":
            names["image"] = '"scenes[0].image_prompt"'      # seule la scène d'ouverture en a une
        field_blocks.insert(0, holes.prompt_section(hole_spec, prompt_fields, names))
    parts = [standard_instructions.strip()]
    contract = _format_contract(content_type, is_scraping, allow_useless, is_photo,
                                last_frame="last_frame" in prompt_fields and not studio_post, chain=chain,
                                music_clip=music_clip, scene_count=scene_count,
                                slide_count=slide_count, photos=photos)
    if contract:
        parts.append(contract)
    if check:
        parts.append((_followup_source_check_contract if source_followup
                      else _source_check_contract)(source_theme, source_count))
    if priority_grid:
        parts.append(_priority_contract(priority_grid, allow_useless))
    if (account_text or "").strip():
        # Texte du compte, écrit par son propriétaire (`content/voice`) : pas d'inconnus.
        parts += ["", "=== ACCOUNT ===", account_text.strip(), "", ACCOUNT_RULE]
    if body.strip():
        # Contexte du template ; vide (textes à trous nettoyés) : ni titre ni lignes vides.
        parts += ["", "=== CONTENT ===", body.strip()]
    parts += [
        "",
        "=== OUTPUT FIELDS ===",
        "",
        "\n\n".join(field_blocks),   # ligne vide entre chaque champ → lisibilité
        "",
        "Shape: " + _shape_hint(build_story_schema(prompt_fields, content_type, scene_count,
                                                   source_count if check else 0, chain,
                                                   priority_grid, slide_count,
                                                   source_followup, photos, hole_spec, studio_post)),
    ]
    if published_context:
        # Mode SUIVI. La composition reproduit à l'octet près celle qui a été
        # mesurée (cf. FOLLOW_UP_CONTRACT) — d'où la concaténation explicite plutôt
        # qu'un `parts +=` : le contrat s'enchaîne à `Shape:` sans ligne vide.
        # La section des sources est intitulée « NEW SOURCES » et non « SOURCE
        # ARTICLES », parce que c'est le nom auquel le contrat renvoie.
        return (
            "\n".join(parts) + follow_up_contract(content_type)
            + "\n\n=== ALREADY PUBLISHED ===\n" + published_context
            + "\n\n=== NEW SOURCES ===\n" + article_section
        )
    if scene_context:
        # Mode Histoire : la scène décidée par le showrunner et le personnage qui
        # la joue. En toute fin, à la place qu'occupe l'article en scraping — le
        # rédacteur n'a aucune mémoire des posts précédents, donc TOUT ce qu'il
        # doit savoir est ici, et rien d'autre ne le lui dira.
        parts += ["", "=== SCENE ===", scene_context.strip()]
    if article_section:
        parts += ["", "=== SOURCE ARTICLES ===", article_section.strip()]
    if recent_context:
        # Option `gen_recent_posts` : ce que le compte a déjà sorti, en toute fin
        # (comme les couches du mode Histoire). Absente du mode suivi, qui porte
        # déjà sa section « ALREADY PUBLISHED » et dont la composition est mesurée.
        parts += ["", "=== RECENT POSTS ON THIS ACCOUNT ===", RECENT_POSTS_CONTRACT,
                  "", recent_context.strip()]
    return "\n".join(parts)
