"""Cœur d'écriture d'UNE publication : prompt -> LLM injecté -> validation -> trous.

Partie « écrire une publication » de `generation.story.generate_posts`, sans rien
de ce qui dépend du programme (file de jobs, signaux, LocalCompute, news, voix du
compte, modèles) : tout ce qu'elle lit lui est PASSÉ (entrées déjà résolues, fonction
LLM injectée, `should_continue`). Module du paquet commun (`core/shared_package`) :
il n'importe ni `core.llm`, ni `jobs`, ni `appconfig`.
"""
import json

import requests

from core.log_utils import make_logger
from generation import holes as _holes
from generation.prompt_builder import ALREADY_PUBLISHED, build_prompt, build_story_schema
from generation.prompt_fields import MIN_ITEMS, max_items_for

_log = make_logger("GEN")


def _leak_label(leak: dict) -> str:
    """« trou : raison » d'une fuite de texte à trous (« trou #2 : … » pour la slide / scène 2)."""
    where = f" #{leak['item']}" if leak.get("item") else ""
    return f"{leak['hole']}{where} : {leak['reason']}"


def _verdict(text: str):
    """Verdict terminal du LLM, ou None si le champ porte un vrai texte.

    Deux décisions possibles, à ne surtout pas confondre : `"useless"` écarte le
    SUJET définitivement (§5.21 T9), `"published"` dit seulement que le lecteur
    connaît déjà tout ce qu'apporte la nouvelle source (publication de suivi).
    Même mécanique de détection que le filtre historique — égalité stricte sur le
    champ qui porte les hashtags selon le format.
    """
    v = (text or "").strip().lower()
    return v if v in ("useless", ALREADY_PUBLISHED) else None


MAX_RETRIES = 20
# Réponses VIDES consécutives tolérées avant d'abandonner la story. Une réponse vide
# n'est pas un aléa d'échantillonnage : c'est un modèle « thinking » qui a épuisé son
# budget de tokens dans le canal de raisonnement sans jamais émettre le JSON (le
# backend ne lit que `content`). Réessayer 20 fois coûterait des HEURES de GPU pour
# le même résultat.
MAX_EMPTY_RESPONSES = 2

def _validate_items(parsed: dict, key: str, label: str, attempt: int,
                    content_type: str, exact_count: int | None = None,
                    chain: bool = False, require_text: bool = True,
                    photos: bool = False) -> bool:
    """Valide la liste de plans d'un format multi-items (slides / segments).

    Tronque au plafond DU FORMAT en place (`max_items_for`) : 10 pour le carousel
    est une limite dure de l'API Instagram, le reel n'est borné que par sa durée.
    Retourne False → nouvelle tentative LLM. Partagé carousel/reel : même contrat
    {text, image_prompt}, même borne basse. `require_text=False` : carousel sans
    incrustation, dont le texte de slide n'est jamais affiché. `photos` : carrousel d'une scène du
    Studio Histoire, dont chaque slide doit décrire sa photo (`photo`, §5.28 SH18).
    """
    max_items = exact_count if exact_count is not None else max_items_for(content_type)
    min_items = exact_count if exact_count is not None else MIN_ITEMS
    items = parsed.get(key)
    if not isinstance(items, list) or len(items) < min_items:
        n = len(items) if isinstance(items, list) else "non-liste"
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — {key} invalides ({n})")
        return False
    if exact_count is not None and len(items) != exact_count:
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — {len(items)} scène(s), attendu {exact_count}")
        return False
    if len(items) > max_items:
        _log("INFO", f"{label} tronqué à {max_items} {key} (LLM en a renvoyé {len(items)})")
        parsed[key] = items = items[:max_items]
    if require_text and content_type != "video" and not all((it.get("text") or "").strip() for it in items):
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — un {key[:-1]} a un texte vide")
        return False
    if photos and not all((it.get("photo") or "").strip() for it in items):
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — une photo n'est pas décrite")
        return False
    # Mode chaîne : seule la scène 0 a une première image, les suivantes démarrent
    # sur l'arrêt précédent.
    if content_type == "video" and not all(
        (it.get("video_prompt") or "").strip()
        and ((it.get("image_prompt") or "").strip() or (chain and n > 0))
        for n, it in enumerate(items)
    ):
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — prompt image ou vidéo vide")
        return False
    # La clé n'existe qu'en mode première + dernière image (schéma) : vide, la
    # scène partirait sans dernière image vers un workflow qui en exige une.
    if content_type == "video" and any(
        ("last_image_prompt" in it or chain) and not (it.get("last_image_prompt") or "").strip()
        for it in items
    ):
        _log("WARN", f"{label} tentative {attempt + 1}/{MAX_RETRIES} — consigne de dernière image vide")
        return False
    return True


class PublicationWriter:
    """Entrées déjà résolues d'une publication : schéma structuré + prompt agrégé."""

    def __init__(self, *, prompt_fields, content_type, check, grid="", hole_spec=None,
                 level_notes=None, account_text="", is_scraping=False, news_context="",
                 allow_useless=True, published_context="", scene_context="",
                 is_photo=False, video_scene_count=1, slide_count=None, chain=False,
                 photos=False, music_clip=False, carousel_text_overlay=True,
                 text_optional=False, text_only=False, studio_post=False):
        self.prompt_fields = prompt_fields
        self.content_type = content_type
        self.gen_carousel = content_type == "carousel"
        self.gen_reel_multi = content_type == "reel"
        self.gen_video_scenes = content_type == "video"
        self.check = check
        self.hole_spec = hole_spec
        self.video_scene_count = video_scene_count
        self.slide_count = slide_count
        self.chain = chain
        self.photos = photos
        self.carousel_text_overlay = carousel_text_overlay
        self.text_optional = text_optional
        self.text_only = text_only
        self.studio_post = studio_post
        self._prompt_args = dict(
            is_scraping=is_scraping, news_context=news_context,
            allow_useless=allow_useless, published_context=published_context,
            scene_context=scene_context, is_photo=is_photo,
            scene_count=video_scene_count, chain=chain, slide_count=slide_count,
            photos=photos, music_clip=music_clip, account_text=account_text,
            hole_spec=hole_spec, level_notes=level_notes, studio_post=studio_post)
        self.schema = build_story_schema(
            prompt_fields, content_type, video_scene_count,
            check["source_count"] if check["source_theme"] else 0,
            chain=chain, priority_grid=grid, slide_count=slide_count,
            source_followup=check["source_followup"], photos=photos,
            hole_spec=hole_spec, studio_post=studio_post)

    def prompt(self, recent_context=""):
        # `base_prompt` (ancien « contexte » du template, supprimé le 23/11/2026) n'est plus envoyé.
        return build_prompt("", self.prompt_fields, self.content_type,
                            recent_context=recent_context, **self._prompt_args,
                            **self.check)

    def write(self, *, llm_generate, should_continue, index, position=1, total=1,
              images=None, recent_context="", on_timeout=None, on_request_error=None):
        """Écrit UNE publication : `(parsed, stopped)`.

        `llm_generate(prompt, schema, images) -> str` est la fonction LLM injectée ;
        `should_continue()` dit si le travail peut continuer. `parsed` vaut None
        après échec (tentatives épuisées, réponses vides) ; il garde un verdict
        terminal (`useless` / `published`) tel quel. `stopped` : arrêt demandé.
        `on_timeout(attempt)` / `on_request_error(exc, attempt)` : hooks de
        l'hôte (rechargement du modèle, journal) ; sans eux, seul un WARN.
        """
        i = index
        _stopped = False
        prompt = self.prompt(recent_context)
        parsed = None
        empty_responses = 0
        _hole_retried = False
        for attempt in range(MAX_RETRIES):

            if not should_continue():
                _stopped = True
                break

            _log("DBG", f"LLM tentative {attempt + 1}/{MAX_RETRIES} — story {position}/{total}")
            try:
                raw_output = llm_generate(prompt, self.schema, images)

                _log("DBG", f"LLM raw len={len(raw_output)} | {repr(raw_output[:200])}")

                # Réponse vide = budget de tokens brûlé dans le canal de raisonnement
                # sans JSON produit. Systématique, pas aléatoire → on abandonne vite
                # au lieu d'enchaîner 20 tentatives de plusieurs minutes chacune.
                if not (raw_output or "").strip():
                    empty_responses += 1
                    _log("WARN",
                         f"Réponse LLM VIDE ({empty_responses}/{MAX_EMPTY_RESPONSES}) — "
                         f"le modèle a consommé son budget de tokens sans émettre de JSON. "
                         f"Cause typique : modèle « thinking » et raisonnement non borné → "
                         f"active « Réponse directe (no_think) » sur le template, "
                         f"ou monte « Tokens max en sortie » (⚙️ Paramètres → 🔧 Moteurs) "
                         f"au-dessus du --reasoning-budget du serveur.")
                    if empty_responses >= MAX_EMPTY_RESPONSES:
                        _log("FAIL", f"Story {i} abandonnée : {empty_responses} réponses vides consécutives.")
                        break
                    continue

                parsed = json.loads(raw_output.strip())

                if self.hole_spec:
                    # Assemblage des textes à trous, à la place habituelle de chaque champ.
                    # Une fuite relance la rédaction UNE fois (même appel) ; si elle reste,
                    # la publication est écrite avec `hole_leaks`.
                    _leaks = _holes.apply(parsed, self.hole_spec, self.content_type)
                    if _leaks and not _hole_retried:
                        _hole_retried = True
                        _log("WARN", f"Story {i} : trou(s) mal rempli(s) "
                                     f"({', '.join(_leak_label(l) for l in _leaks)}) "
                                     "— rédaction relancée une fois.")
                        parsed = None
                        continue
                    if _leaks:
                        parsed["hole_leaks"] = _leaks
                        _log("WARN", f"Story {i} : trou(s) mal rempli(s) après relance — "
                                     "publication écrite avec `hole_leaks`.")

                if self.gen_carousel:
                    # Validation carousel : caption + slides[2..10]
                    caption = parsed.get("caption", "")
                    # Verdict terminal (useless / published) — same pattern as story branch
                    if _verdict(caption):
                        _log("INFO", f"Carousel {i} : caption='{_verdict(caption)}' — pas de post.")
                        break  # parsed garde le verdict, traité après la boucle
                    if not _validate_items(parsed, "slides", "Carousel", attempt, "carousel",
                                           exact_count=self.slide_count,
                                           require_text=self.carousel_text_overlay and not self.text_optional,
                                           photos=self.photos):
                        parsed = None
                        continue
                    if not caption.strip():
                        _log("WARN", f"Carousel tentative {attempt + 1}/{MAX_RETRIES} — caption vide")
                        parsed = None
                        continue
                    _log("OK", f"Carousel {position}/{total} — {len(parsed['slides'])} slides, caption {len(caption)} car.")
                    break
                elif self.gen_reel_multi:
                    # Validation reel multi-segments : segments[2..10] + outro.
                    # L'outro porte la source et les éventuels hashtags (les textes de
                    # segments sont lus à voix haute, ils n'en contiennent pas) — c'est
                    # donc lui qui porte aussi le signal "useless".
                    outro = parsed.get("outro", "")
                    if _verdict(outro):
                        _log("INFO", f"Reel {i} : outro='{_verdict(outro)}' — pas de post.")
                        break
                    if not _validate_items(parsed, "segments", "Reel", attempt, "reel"):
                        parsed = None
                        continue
                    if not outro.strip():
                        _log("WARN", f"Reel tentative {attempt + 1}/{MAX_RETRIES} — outro vide")
                        parsed = None
                        continue
                    _log("OK", f"Reel {position}/{total} — {len(parsed['segments'])} segments, outro {len(outro)} car.")
                    break
                elif self.gen_video_scenes:
                    story_val = parsed.get("story", "")
                    if _verdict(story_val):
                        _log("INFO", f"Vidéo {i} : story='{_verdict(story_val)}' — pas de post.")
                        break
                    # Vidéo du Studio : ses plans sont déjà décidés, le LLM n'en écrit aucun.
                    if not self.studio_post and not _validate_items(
                            parsed, "scenes", "Vidéo", attempt, "video",
                            exact_count=self.video_scene_count, chain=self.chain):
                        parsed = None
                        continue
                    # Une sortie coupée est un JSON incomplet, déjà relancé par
                    # `JSONDecodeError` : seule une légende vide reste à refuser.
                    if not story_val.strip():
                        _log("WARN", f"Vidéo tentative {attempt + 1}/{MAX_RETRIES} — légende vide")
                        parsed = None
                        continue
                    _log("OK", f"Vidéo {position}/{total} — "
                               + ("texte seul" if self.studio_post else f"{len(parsed['scenes'])} scène(s)"))
                    break
                else:
                    story_val = parsed.get("story", "")
                    if self.text_only and _verdict(story_val):
                        _log("WARN", f"Texte story {i} : verdict terminal refusé pour une régénération post-hoc")
                        parsed = None
                        continue
                    if not _verdict(story_val):
                        if not story_val.strip():
                            _log("WARN", f"Story vide tentative {attempt + 1}/{MAX_RETRIES}")
                            parsed = None
                            continue
                        _log("OK", f"Story {position}/{total} — {len(story_val)} caractères")
                    break

            except requests.exceptions.Timeout:
                if on_timeout:
                    on_timeout(attempt)
                else:
                    _log("WARN", f"Timeout tentative {attempt + 1}/{MAX_RETRIES}.")

            except requests.exceptions.RequestException as e:
                if on_request_error:
                    on_request_error(e, attempt)
                else:
                    _log("WARN", f"Erreur réseau/HTTP tentative {attempt + 1}/{MAX_RETRIES} : {e}")

            except json.JSONDecodeError as e:
                _log("WARN", f"JSON mal formé tentative {attempt + 1}/{MAX_RETRIES} (story {i}) : {e}")

        return parsed, _stopped
