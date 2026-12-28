# Biresonant filter comparison

This offline experiment uses the 2026-12-18_049 pattern0 field and its 12 original CSV files. All settings and region choices are specific to this field. The program reads the files without changing them. It does not start the microscope or the application.

## How to interpret the study

Read the [original filter comparison](../output/pdf/Biresonant_filter_study.pdf).
The main sweep uses a 0.25 cycles/pixel cutoff, order 2, 16 px padding, a
Huber plane and a fixed background rectangle. The current [Section 5](../ui/README_PROCESSING.md#automatic-fourier-filtering)
starts with corrections off. Enabling C starts at 0.35 cycles/pixel and
order 4. New projects can select their spatial reference with Cellpose-SAM.
Keep the study configuration when reproducing the reported numbers.

## Rebuild from this repository

Use the [Python 3.12 project environment](../ui/INSTALLATION.md) and run
`python -m pip install -e ".[dev,ui]" reportlab` with that interpreter.
Copy [the example configuration](../configs/biresonant.example.json) to
`data/biresonant.json` and set `path` to your local pattern0 folder. The
repository excludes raw input files and the machine-specific configuration.
Run these commands at the repository root using that same interpreter.

```sh
python -m pytest -q experiments/test_biresonant_filters.py
python experiments/biresonant_filters.py --config data/biresonant.json --out outputs/recomputed
python experiments/biresonant_report.py --data outputs/recomputed --output outputs/recomputed/report.pdf
```

If you have a separate study archive with the complete `results/` directory,
rebuild its report without loading the raw data using
`python experiments/biresonant_report.py --data results --output outputs/report.pdf`.
The report text interprets one dataset and parameter set. Review its conclusions
if you change them.

## Reading results

- The archive stores numerical results in `results/`. The analysis script defaults to `outputs/biresonant_filter_study/final/` in the repository.
- `settings.json` records half-open pixel coordinates, band mapping, gold medians and settings. The gold ROI and crop refer to the full frame. The target and background refer to the crop.
- `metrics.csv` holds 12 reflectance and 8 final absorbance measurements per method. Blank fields are inapplicable at that stage. Columns ending in grid_pct, vertical_pct, horizontal_pct, alternating_pct or cross_pct are RMS fractions in percent relative to Original in the same band and stage. Frequencies can overlap sample signal. Contrast is signed and CNR uses its absolute value.
- `parity.csv` describes E's alternating component before its other two filters. Frequencies are cycles per pixel. There is no row translation.
- `injections.csv` gives 3,360 method results at a 0.25 cutoff. `recovery.csv` aggregates these as medians. `detail_sweep.csv` adds 2,880 method results for three small widths at 0.30 and 0.35. These are matched perturbations of one field, not independent biological replicates.
- `cutoffs.csv` contains all five cutoff settings on real maps. `synthetic.csv` gives the separate synthetic controls. Original and D have no low-pass stage and repeat across cutoff settings.
- `images.npz` includes 292 float64 arrays. Keys use STAGE_METHOD_BAND. Stages are filter, flat, abs and baseline. Original skips Fourier filtering. A is Gaussian, B is Butterworth, C combines adaptive peak suppression with Butterworth, D is adaptive suppression alone and E removes an alternating component before C. C30 and C35 are additional baseline maps for C. Keys parity_BAND store the signed component from E. Index arrays as [y, x].

```python
import numpy as np
with np.load("outputs/recomputed/images.npz") as images:
    absorbance = images["baseline_C35_1658"]
    removed = images["filter_Original_1799"] - images["filter_C_1799"]
```
