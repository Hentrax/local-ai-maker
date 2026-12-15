# The `.laim` format — full reference

A `.laim` file is one exported template: plain JSON (UTF-8), everything a publication needs, or named with its
source. This page describes every key, then how a reader turns the file into a prompt, a schema and the files of
a publication. The code that does it is in `shared/` (copied from the author's pipeline): when this page and that
code disagree, the code is right.

Format version **1.1**. A reader refuses a file whose **major** version is newer than its own; a newer minor
version only adds keys a reader may ignore (or raises `requires.reader_min` when a reader could not).

- **1.0** — the first version.
- **1.1** — `llm.gguf.parts`: a GGUF split in several files (see `llm`). Requires reader 0.2.0. A 1.0 file has
  no `parts` and is still read as before.

## Top level

| Key | Type | What it holds |
|---|---|---|
| `format_version` | string | `"1.0"` or `"1.1"` |
| `name` | string | the template's name |
| `description` | string | what it makes, for people (may be empty) |
| `content_type` | string | `story` (one image), `carousel` or `video` — `story` is the historical name of the image format, not an Instagram Story |
| `min_vram_gb` | number | VRAM the template was tested with |
| `template` | object | the template itself — next section |
| `levels` | object | the instructions written once per kind of post and per model, resolved for this template |
| `account_text` | string | what the account shows and its voice |
| `workflows` | object | `image`, `video` (video only), `music` (when the music runs in ComfyUI): ComfyUI graphs in API format |
| `models` | array | every weight file the workflows load |
| `llm` | object | the text model and how to serve it |
| `custom_nodes` | array | ComfyUI extensions the workflows need, each at a pinned commit |
| `requires` | object | reader version, tested stack, hardware |
| `exported_from` | object | `program_commit` (the pipeline's commit) and `meta_prompt_id` (the git blob id of the exact template version) |

Version 1 covers: one image, a carousel, a video of **one scene** started from its first frame, with optional
music and loop. Not in version 1: several scenes, first and last frame, chained clips, karaoke, a closing
animation, music clips, accounts that write from articles or that tell a story. The export refuses them.

## `template`

The keys a reader uses; others may be present and can be ignored.

| Key | What it says |
|---|---|
| `name`, `content_type` | as above |
| `llm` | the GGUF file name (the same as `llm.gguf.file`) |
| `no_think` | `true`: the model answers without reasoning |
| `image_model` | name of the image workflow (`workflows.image`) |
| `video_model` | name of the video workflow (`workflows.video`) |
| `video_scene_count` | always `1` in version 1 |
| `video_loop` | `""` (none), `"crossfade"` or `"pingpong"` |
| `video_loop_crossfade_s` | length of the cross-fade, in seconds |
| `gen_music` | `true`: a music track is generated and mixed in |
| `music_model` | the music model (`workflows.music` when it runs in ComfyUI) |
| `minimax_music` | `true`: the video model makes the music itself (MiniMax H3) — no separate music step |
| `carousel_text_overlay` | carousel: `true` (default) writes a text on each slide |
| `carousel_animate_first` | carousel: `true` animates the first slide with `video_model` |
| `field_instructions` | `{field: text}` — the notes of each field the model writes |
| `field_texts` | `{field: text with {{holes}}}` — optional, see Texts with holes |
| `holes` | the holes, in the order the model should decide them |
| `gen_recent_posts` | the pipeline shows the writer the subjects of the template's last posts; a reader without a history ignores it |

### Fields

The model writes these fields; a template enables a field by giving it notes or a text.

| Field | JSON key in the answer | Formats |
|---|---|---|
| `story` | `caption` | all — the caption, hashtags included |
| `image` | `image_prompt` (top level for an image; in each slide; in each scene) | all |
| `slide_text` | `slides[].text` | carousel |
| `video` | `scenes[].video_prompt` | video |
| `music` | `music_prompt` | when `gen_music` and the music model takes a prompt |
| `subject` | `subject` | all — one line naming what must vary, read back by the next posts |

### Texts with holes

When `field_texts` has an entry for a field, the model does not write that field: it writes only the **holes**,
and the program fills `{{name}}` in the text with each value and puts the result where the field always goes.
The field's `field_instructions` become its *notes*: read by the model, never copied into the output.

Each hole of `holes`:

| Key | Meaning |
|---|---|
| `name` | lowercase, `[a-z][a-z0-9_]*`, as cited by `{{name}}` |
| `hint` | a short indication shown to the model |
| `vary` / `subject` | one flag, always equal: the value must change from post to post, so it goes into the post's `subject` line |
| `per` | absent: one value for the whole post, copied identically into every slide or scene; `"item"`: one value per slide or per scene (never part of the subject) |

A hole may be cited by several texts (the image and the video): the same words end up in both. When at least one
hole is marked `vary` and the template has no `subject` text, the `subject` is composed by the program from those
values, joined by ` · `.

**Leak check.** After the answer, each value is checked: empty, containing `{{` or `}}`, a line break inside a
sentence of fixed text, a `<` (except the reference tags of a MiniMax H3 prompt such as `<Picture 1>`), a copy
of its own hint, or a copy of 40 characters or more of the fixed text. On a leak, the writing is run **once
more with the same prompt**; if it leaks again, the post is kept with a `hole_leaks` list for review.

## `levels`

Instructions written once, at the level where they are true, then placed in front of each field's notes:

```
{
  "texts":    { "formats": { "<type node>": "text" },
                "image":   { "<family>": "text" },
                "video":   { "<family>": "text" },
                "musique": { "<family>": "text" } },
  "titles":   { "<kind>": { "<family>": "title for display" } },
  "families": { "<kind>": { "<workflow name>": "<family>" } }
}
```

- **Type nodes** and the field they reach: `photo` (image), `opening_frame` (image of a video), `carousel` (image),
  `video` (video). Other nodes (`multi_scene`, `first_last`, `chain`, `last`, `closing_frame`) are outside version 1.
- **Model families**: a workflow belongs to a family (`families`); the family's text reaches the `image` field
  for an image workflow, `video` for a video workflow, `music` for a music model (kind `musique`).
- **Order in a field's notes**: type, then model, then the template's own notes, separated by a blank line. When
  a level brings its own text and the template kept the field's built-in default instruction, that default is dropped.
- **MiniMax H3**: when the video family is `minimax_h3`, `texts.musique.minimax_h3` is the instruction used for the
  `non_diegetic_music` line of the video prompt, followed by the template's music notes, if `minimax_music` is on;
  otherwise that line is `N/A`.
- `titles` are for display only; they never reach the prompt.

## The prompt the model receives

One call writes the whole post. The prompt is assembled in this order:

1. **Standard instructions** — fixed, in English.
2. **The format contract** — what an image, a carousel (2 to 10 slides) or a video of N scenes must contain.
3. **`=== ACCOUNT ===`** — `account_text`, then a rule on how to use it.
4. **`=== OUTPUT FIELDS ===`** — first the holes (`▸ "holes"` then `▸ "slides[].holes"` or `▸ "scenes[].holes"`,
   each hole with its hint, in order), then the texts the program will fill, each with its notes, then one block
   per field the model writes: `▸ "json key"` and its notes (levels first).
5. **`Shape:`** — the literal shape of the answer, rendered from the schema.
6. **`=== RECENT POSTS ON THIS ACCOUNT ===`** — optional: the subject lines of the template's last posts, and the
   instruction to choose another situation. Local AI Maker has no history and sends no such section.

The prompt never asks for JSON or lists the format rules of the answer: the **schema** does. It is a JSON schema
built from the format and the enabled fields — `holes` first, then the fields; `slides` (2 to 10) or `scenes`
(exactly N), each with its own `holes` and fields. llama-server compiles it into a grammar, so the answer
always parses. The exact functions are `generation.exported_template.prompt_and_schema(doc)` and
`writer_for(doc)` in `shared/`.

## `workflows` and their markers

Each graph is ComfyUI's API format. The reader replaces **marker strings** wherever they appear as a node input:

| Marker | Replaced by |
|---|---|
| `PROMPT_TO_MODIFY` | the prompt (image prompt, video prompt, music prompt) |
| `OUTPUT_FILENAME_PLACEHOLDER` | the file name prefix of the output |
| `INPUT_IMAGE_PLACEHOLDER` | the uploaded first frame (video), or input image |
| `LAST_IMAGE_PLACEHOLDER`, `INPUT_AUDIO_PLACEHOLDER`, `INPUT_VIDEO_PLACEHOLDER`, `REF_IMAGE_<k>_PLACEHOLDER` | other inputs; not used by version 1 templates |

Seeds: in an image or music graph, every `seed` / `noise_seed` input is drawn at random; in a video graph, the
`noise_seed` of `KSampler`, `KSamplerAdvanced` and `RandomNoise` nodes. Size: an image graph's latent nodes (those
with `width`, `height` and `batch_size`) receive the size of the format; a video graph keeps its own. Music:
the duration is set on the `seconds` input of `EmptyLatentAudio` — the clip's real duration after its loop; for a
still image or a carousel without animation, Local AI Maker uses 20 seconds.

## `models`

One entry per file:

| Key | Meaning |
|---|---|
| `role` | `image`, `video` or `music` |
| `file` | file name, as the workflow cites it |
| `comfy_folder` | ComfyUI's `models/` sub-folder (`diffusion_models`, `loras`, `vae`, `text_encoders`…) |
| `hf_repo`, `hf_path` | Hugging Face repository and path |
| `url` | direct download URL |
| `sha256`, `size` | checked after download |
| `license_url` | the licence to read |
| `gated` | `true`: accept the licence on Hugging Face first, then download with a token |

A model that is a whole repository (a music model run as a script) has `revision` and `files` (each with path,
size and sha256) instead of one file.

## `llm`

```
{ "gguf": { …same keys as a models entry, role "llm"… },
  "server_args": "llama-server arguments the template was tested with",
  "ctx": 102400 }
```

**Split GGUF (format 1.1).** A model published as `name-00001-of-00002.gguf`, `name-00002-of-00002.gguf`... is
described by `gguf` for its **first part** (the file llama-server loads, with the usual keys) plus `parts`: the
ordered list of **all** the parts, first included, each `{ "file", "hf_repo", "hf_path", "url", "sha256", "size" }`.
The reader downloads every part into the same folder (resumable, sha256 checked like any weight), counts all their
sizes in the disk needed and in the list of models, and gives llama-server the path of the first part, which finds
the others next to it. A 1.0 file has no `parts`.

## `custom_nodes`, `requires`

`custom_nodes`: `[{ "repo", "commit" }]` — install each repository at its commit into `ComfyUI/custom_nodes`.

```
"requires": {
  "format_version": "1.1",
  "reader_min": "0.2.0",
  "stack": { "comfyui": "<commit>", "llamacpp": "<build>",
             "comfyui_args": [ … ], "custom_nodes": [ … ] },
  "hardware": { "gpu": "nvidia", "vram_gb": 12, "ram_gb": 32, "disk_gb": 75.8 }
}
```

`comfyui_args` are the launch arguments the template was timed with: without them a MiniMax H3 video took twice as
long. `disk_gb` is the total download.

## From the answer to the files

The steps of one publication, in order (`generation.publication_plan.steps(template)`):

| Format | Steps |
|---|---|
| image | write → image |
| carousel | write → one image per slide → render (text on each slide) → animate the first slide (if `carousel_animate_first`) |
| video | write → first frame → video → assembly (loop) |
| any, with `gen_music` (and not `minimax_music`) | → music → rebuild (mix the music into the video, or loop the image with it) |

Every step works on files only: an interrupted step restarts whole.
