# Tracking and Ground Truth

[Project status](PROJECT_STATUS.md) · [Annotation guide](../ui/README_SEGMENTATION.md#ground-truth-annotation) · [Identity and lineage code](../ui/ground_truth.py)

## Three distinct records

- A mask label identifies one instance in one frame.
- A temporal review event groups findings for inspection. Nearby observations can belong to different cells.
- A Ground Truth ID links observations across frames. Generated links remain provisional until reviewed.

## Resume HeLa 050

Open a copy of the latest segmentation ZIP. Before trajectory construction, use playback to inspect the sequence and return to F1 to edit. Mark uncertain or unresolvable observations explicitly. Confirm F1 only after review.

Review each generated trajectory for gaps, neighbor swaps, boundary contact and parent–daughter assignments. Save a new ZIP and reopen it to check IDs, decisions and review flags. Record the filename, last reviewed cell and frame, and remaining uncertainties in [project status](PROJECT_STATUS.md).

For evaluation, separate visible footprint overlap from identity switches and lineage errors. Report the reviewed denominator, exclusions and uncertain cases with each metric. No independent full-sequence score has been established here.
