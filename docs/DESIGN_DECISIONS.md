# Design decisions

Dates below indicate when each entry was recorded. The initial technical entries describe existing behavior and experimental evidence.

## 2026-12-30 · Maintain English project records

The user requested English documentation and automatic handoffs across sessions. Keep the current state short, retain reasoning here and link to detailed workflows. A chat transcript alone is difficult to recover from a fresh checkout.

## 2026-12-30 · Separate reference selection, masks and identity

**Implemented.** Background exclusion, per-frame contours and cross-frame lineage answer different questions. Reusing exclusion masks or equal label numbers as persistent identities would introduce unsupported links. See the [editor guide](../ui/README_SEGMENTATION.md).

## 2026-12-30 · Preview changes before applying them

**Implemented in the editor.** Whole-sequence replacement can disturb existing contours. In the local HeLa 050 SAM 2.1 study, 28 of 32 historically edited observations improved by at least 0.05 IoU against saved masks. Of 167 unchanged observations, 139 deviated by at least 0.05. The saved masks are a biased reference and 24 edited observations came from two seed frames. Retain manual selection and independent validation. See `outputs/propagation_050/README.md`.

## 2026-12-30 · Boundary exclusion remains open

**Research recommendation.** Preserve frame-level QC and flag boundary history for review. In the local pilot, excluding entire segments removed 818 of 2,507 previously selected observations. The false exclusion rate remains unknown. See `outputs/boundary_pilot_050/README.md`.
