# shared/

Generated, do not edit.

This folder is filled by an export script of the author's production pipeline. It holds the code
that actually runs a template (prompt writing, workflow filling, montage). Modules keep their own
names (`generation.exported_template`, `generation.publication_writer`, `generation.comfy_client`,
`core.pipeline_settings`, ...) and `local_ai_maker.shared_loader` puts this folder on `sys.path`.

Never modify anything here by hand: changes are overwritten by the next export.
