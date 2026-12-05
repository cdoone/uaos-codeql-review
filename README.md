# UAOS CodeQL source-only review draft

This public repository contains a source-only copy of Python files from the R5-ENV1 candidate archive, prepared for GitHub CodeQL static analysis.

## Scope and limits

- Original candidate archive SHA-256: `9cfd628bf67f6366c0229fd084e9664e9d9efb5d814b62ac81aee3de3388a301`.
- Eight files stored as `active/*.py.txt` in the archive are copied here with the `.txt` suffix removed so CodeQL recognizes them as Python. Their contents are unchanged.
- `custody.py`, `session.py`, and `worker_fixture.py` are copied with their original names and contents.
- The operator controller, runbooks, host-specific settings, QA/CEO receipts, historical evidence, and release archives are excluded.
- This repository is a scan-only copy. It is not the approved operating package and does not establish provenance, formal QA, staging approval, or launch approval. Do not use it to stage or run UAOS.

The source files have not been executed. A CodeQL workflow is configured; its scan result will appear in the Actions tab. A successful static scan is not independent QA.
