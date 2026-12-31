# Segmentation

[Project status](PROJECT_STATUS.md) · [Editor guide](../ui/README_SEGMENTATION.md) · [Segmentation code](../ui/segmentation.py)

## Review workflow

Select one processing stage and band. For HeLa 050 the local starting file is `output/segmentation/2026-12-18_050_Fresh_1555.zip`. Keep the automatic result as a comparison. Use **Check masks** on a saved segmentation or **Segment all** on a new stack.

Enhanced QCL adds static defect checks, comparisons and temporal review to primary segmentation. Inspect weak signals and apparent splits against adjacent frames. A visible gap can remain inside a single object's disconnected footprint. Record uncertain assignments.

## Propagating an edit

[Propagation code](../ui/propagation.py) supports SAM 3.1 previews up to five frames in each direction, with two by default. Inspect neighbors before accepting selected frames. Check locks and rerun QC after edits. Save a segmentation ZIP for history and review state. Integer TIFF labels are frame-local.

The local report `output/pdf/HeLa_050_Keyframe_Propagation.pdf` describes earlier **SAM 2.1** and optical-flow experiments. Its retrospective scores cannot validate the current SAM 3.1 workflow. See [decisions](DESIGN_DECISIONS.md) and [tracking](TRACKING.md).
