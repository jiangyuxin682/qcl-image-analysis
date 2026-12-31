# QCL Image Analysis | Project status

**Last reviewed on 2026-12-30 · Integrated segmentation and Ground Truth checkpoint.**

## Resume here

The processing workbench can feed a single-band sequence into the segmentation editor. The current research question is how reliably reviewed masks can support cell identities and lineages over time.

The local HeLa 050 starting archive, `output/segmentation/2026-12-18_050_GT_Start.zip`, contains 125 frames and 37 first-frame objects. Its annotation record has `built=false`, empty checks, log and divisions. Check for a newer annotation export before resuming. If this is still the latest, review F1 before building provisional tracks. Other reviewed segmentation files exist separately.

| Area | Current evidence | Open question |
| --- | --- | --- |
| [Processing](PROCESSING.md) | Gold normalization, drift correction, absorbance, baseline correction and ZIP reuse are implemented. | Can another installation reproduce the selected inputs? |
| [Segmentation](SEGMENTATION.md) | Integrated editor, temporal QC, mask edits and SAM 3.1 previews are present locally. | How often do proposals improve independent masks? |
| [Tracking](TRACKING.md) | Ground Truth supports provisional identities and manual lineage review. | How often do tracks switch identity or miss divisions? |

## Verification

The last local code check passed 542 Python tests in the Conda qcl environment with `PYTHONPATH=src python -m pytest -q` and 22 JavaScript test files with `node --test tests/*.cjs`. The default .venv interpreter link was broken. The tracking environment alone lacked pandas and matplotlib. These checks did not establish model accuracy, GUI completeness or Windows packaging success.

## Recent work

- **2026-12-30** — Established English project records and translated local research documentation. The code checkpoint includes the editor, review tools, tests and handoff documents. New reports, experiment archives and scratch files remain local.
- **2026-12-28** — Commit `6a48c3f` updated processing, Cellpose-SAM reference selection and workflow guides.

See [next steps](TODO.md), [decisions](DESIGN_DECISIONS.md) and [maintenance instructions](../AGENTS.md).

## Documentation checks on 2026-12-30

Verified the handoff links, scanned project text and extracted text from seven PDFs. The translated HeLa 050 audit retained 185 groups, 318 alerts and 192 embedded images. Category labels matched the filter options and the script passed Node syntax checks. The four updated ZIPs passed integrity checks. Only documentation, report generators and rendered illustrations changed inside them. The research files under `outputs/` are Git-ignored. Keep separate backups when moving workstations.

- **2026-12-30** — Keep Biresonant_filter_study.pdf and QCL_processing_review.pdf locally under `output/pdf/`. Both reports are excluded from the current Git tree. Earlier commits retain their copies.
