"""Layer 2: the pipeline.

The steps of a run (check, mesh, translate, run, collect, diagnostics, verify)
and the interfaces that backends, meshers and result writers implement
(ADR 0016, ADR 0039). May import only ``omsys.model``.
"""
