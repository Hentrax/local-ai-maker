# shared/

Generated, do not edit.

This folder is written by an export script of the author's production pipeline and is committed here
on purpose, so that a plain clone works. It holds the code that actually runs a template (prompt
writing, workflow filling, montage). Modules keep their own names (`generation.exported_template`,
`generation.publication_writer`, `generation.comfy_client`, `core.pipeline_settings`, ...) and
`local_ai_maker.shared_loader` puts this folder on `sys.path`.

`MANIFEST.json` lists every file with its sha256 and the commit of the program it came from;
`tests/test_shared_manifest.py` fails when a file no longer matches.

Never modify anything here by hand: changes are overwritten by the next export.
