# Processing

[Project status](PROJECT_STATUS.md) · [Workbench guide](../ui/README_PROCESSING.md) · [Application](../ui/app_processing.py)

## From acquisition to a numeric stack

1. Select complete patterns. The filenames encode the wavenumbers. Each baseline-enabled center needs distinct reference bands on both sides. Single-band processing can skip this correction.
2. Inspect gold tracking and the reference ROI before calculating reflectance. Without a gold patch the workflow can continue with raw intensity. Check the on-MS crop and shifts across patterns.
3. Record the reference method, filtering, selected stage, band and crop before comparing datasets. Section 6 uses cell exclusion to select a reference. Its mask carries no tracking IDs.
4. After cropping, use **Current processing** or export the desired numeric stage CSVs in Section 10 for **Processing ZIP**. A settings-only project requires matching source files.

## Reproducibility check

Compare pattern order, array shapes, orientation and numeric values after reopening. The segmentation snapshot uses finite float32 crops. Movie flips, contrast and colormaps affect display. Reloading starts a new snapshot, so save edits first. See [segmentation](SEGMENTATION.md).
