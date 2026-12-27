# QCL Processing Workbench

For first-time users, follow the [macOS / Windows installation guide](INSTALLATION.md)
for Python 3.12, virtual environments, dependencies, launch commands and FFmpeg.
Then follow the [step-by-step user guide](QUICKSTART.md) for the current ten-section
interface. Both guides use English explanations and the exact UI labels.
This page is the detailed technical reference.

Use the single Fork/Clone installation workflow linked above. After setup,
launch from the project root with `.venv/bin/python ui/app_processing.py` on
macOS or `.\.venv\Scripts\python.exe ui\app_processing.py` on Windows.
The app opens at http://127.0.0.1:8766; append `--port 8776` if needed.
Keep the server running and export before exit. The separate `ui/app.py`
is the legacy interface.

## Standalone viewers in Section 1

**FTIR spectra** and **Incubator operating data** run locally in the browser,
independently of image discovery and processing. Use **Clear plots** on either
panel to unload its files and plots, including any reference spectrum, without
changing the other panel or deleting files on disk. You can select the same file
again. Download results before clearing or refreshing. Section 10 project ZIPs
exclude these files, plots and viewer settings. The **Section 1 · Full spectrum**
export option covers the image ROI spectrum only.

## FTIR spectra

Select **Sample R · TXT** to plot reflectance. The viewer accepts headerless TXT
or CSV files with at least two rows. Each row contains a positive wavenumber in
cm⁻¹ and a finite reflectance, separated by a comma or whitespace. Wavenumbers
must increase or decrease strictly. For example, a sample file could contain

```text
2000,0.10
1800,0.20
1600,0.15
```

Add **Reference R₀ · TXT (optional)** using the same reflectance scale as R.
The upper plot shows both curves and the lower plot shows
`A = −log₁₀(R/R₀)`. For example, R = 0.10 and R₀ = 0.50 give A ≈ 0.699.
Use **Remove reference** to keep only the sample.

- Both plots use sample wavenumbers within the reference domain. The viewer linearly interpolates R₀ in wavenumber where necessary and never extrapolates. The status line reports the point counts. If fewer than two sample points overlap, only R appears.
- A zero or negative R or R₀ leaves a gap in A. If no valid absorbance remains, the viewer shows reflectance only and disables CSV download.
- **Wavenumber (cm⁻¹)** decreases from left to right. **Wavelength (µm)** increases from left to right using `λ = 10000 / wavenumber`. Switching units preserves the spectral interval. The linked cursors snap to the closest plotted X sample.
- Enter the smaller value in **Min** even on a descending axis. Click **Apply ranges** or press Enter. Horizontal dragging adjusts X on both plots. Vertical dragging adjusts Y on the selected plot. A rectangle adjusts both. **Reset X and Y ranges** restores the full plotted domain and automatic Y limits.
- **Download PNG** saves the current axes, curves and legends together at 1920 pixels wide as `<sample>-ftir.png`.
- **Download absorbance CSV** saves `<sample>-absorbance.csv` with columns `wavenumber_cm-1`, `wavelength_um` and `absorbance` in descending wavenumber order. The file includes the full overlapping grid regardless of zoom. Undefined absorbance cells are empty.

## Incubator operating data

Select **Incubator log · TXT** for a single recording. The first CSV column
must be `time_s`, followed by at least one recognized channel. A bracketed
timestamp such as `[2026-01-01 12:00:00]` may precede each line. For example

```text
time_s,temperature_C,temperatureMedium_C,humidity_pct,heater
0,40.12,36.72,39.51,1
1,40.13,36.74,39.50,0
```

All available channels start visible. The viewer also recognizes `humidifier`,
`fan`, `servo`, `heaterStandby`, `humidifierStandby`, `fanStandby`,
`servoStandby` and `waterLevel`. Binary states use 0 or 1, including standby
flags. Water level uses raw sensor units. The viewer counts and skips invalid
rows. Repeated or decreasing elapsed times and conflicting headers stop import.
Split recordings at device restarts.

### Medium temperature smoothing

**Smooth medium temperature** is enabled by default for `temperatureMedium_C`.
Both settings accept positive values in seconds and update the plot automatically.

| Control | Default | Calculation at each timestamp |
| --- | --- | --- |
| Median window · s | 5 | Median of raw readings within half the window on either side (±2.5 s) |
| Gaussian σ · s | 120 | Weighted mean of those medians within ±3σ (±360 s), with weights proportional to `exp(−0.5 × (Δt/σ)²)` |

The filters use elapsed seconds across the full recording. At the edges they use
available samples and normalize the Gaussian weights. Zooming leaves the filtered
values unchanged. **Show raw overlay** draws the original trace faintly behind
the curve. **Reset smoothing defaults** restores both parameter values.
Smoothing can hide short excursions. Check raw data when investigating spikes.

### Display, statistics and downloads

All plots share elapsed time in hours. Use the channel checkboxes to choose plots.
Statistics use raw samples by default. Select **Use smoothed medium temperature
for statistics** to summarize the filtered trace while smoothing is enabled.
The filter can use readings outside the statistics interval. Only timestamps
inside the inclusive interval count toward the summary. Other channels are unchanged.
Statistics start/end controls select an inclusive interval for the
continuous measurements' mean, population standard deviation, minimum and maximum;
the green band highlights this interval. Set **Display start/end** and click
**Apply display range** (or press Enter), or drag horizontally within any plot to
zoom all plots to the same time interval. Y axes adapt to visible data; statistics
keep their independent interval. **Reset to full recording** restores the full view.
**Download PNG** saves the currently visible time range, plots and statistics as one white-background
image at 1960 pixels wide, named after the imported log.
The PNG includes the active smoothing parameters and identifies raw or smoothed
medium temperature statistics when smoothing is enabled.

## How the workflow works

1. Use the file chooser to select a stacks directory, a pattern directory, an
   acquisition directory with a stacks child, or spectral CSV files from one pattern. Wavenumbers come only from filenames
   `lineScan_<integer>_0invcm.csv`; there is no manual wavenumber entry field.
2. Select center bands. Each center has an **Apply baseline correction** switch.
   Turn it off to process without reference bands (the default for a single-band
   acquisition). Enabled centers require at least two distinct references that
   bracket the center and exclude the center itself. The union of all center
   and reference bands is the processing set. Select one or more complete
   patterns; missing-band patterns are shown and cannot be selected.
3. **Calculate reflectance** with a manual gold rectangle (default), editable
   automatic detection or the legacy global brightest-N method. The default
   ROI reference is the median. Inspect raw pixels and statistics before
   committing. With no gold, continue directly with raw intensity.
4. Draw the base on-MS rectangle. Preview the fixed crop, use Section 3 shifts
   as suggestions, or track gold independently. Review each pattern and adjust
   its X/Y offsets if needed. The crop size stays fixed across all images.
5. Optionally apply paired Gaussian notches or an elliptical Gaussian low-pass,
   then rolling-ball multiplicative flat-field correction to every selected image.
   Both enable switches default off; commit **Process all involved bands** even
   when both are disabled. Parameter meanings appear next to the
   controls. Inspection-window settings affect only the spectrum preview.
6. Choose a shared rectangular analyte-free ROI, or select a fixed number of the
   brightest or darkest valid pixels in a chosen reference band for each pattern.
   All bands within that pattern share those coordinates and calculate their
   own reference mean from their own corrected signal values. With gold,
   A = −log10(R_corrected / R0); without gold,
   A = −log10(I_corrected / I_bg). No reflectance array is created without gold.
   Thin cyan crosses identify the selected positions in the current preview. Each
   image gets its own R0 and absorbance. Baseline correction is calculated
   separately in Section 7. Two references interpolate; more fit least squares.
7. Calculate baseline correction separately, compare absorbance before and after
   correction, and inspect individual pixel fits. Only enabled centers are fitted;
   skipped centers have no corrected-baseline array. If all centers skip baseline,
   Section 6 unlocks **Continue to CNR** and Section 7 is marked **Skipped**.
8. Inspect the available stages using inferno. Reflectance is omitted without gold,
   and after-baseline images are omitted for skipped centers. Every image has an independent colorbar calculated from its own values. Draw CNR background and target ROIs shared across stages within the
   dataset, or reuse the exact Section 6 analyte-free selection as background.
   Horizontal/vertical line profiles sample the same positions across stages.
9. Optionally build a timelapse of the selected patterns, or click **Skip Timelapse**.
10. **Export results:** choose a filename and export a lightweight project by
   default. Required settings and selections remain included; full raw inputs,
   stage CSVs, auxiliary arrays and summary tables are selectable. Lightweight
   projects need matching external raw data to reproduce. Include raw inputs for
   a self-contained numerical project. Gold-normalized exports preserve reference
   pixel selections; raw-only exports omit reflectance arrays. PNGs and videos
   are downloaded separately.

The new processing path follows notebook 06's on-MS workflow. The original app
still provides its independent on-MS/out-MS workflow. This interface also
supports a common-scale timelapse across already processed selected patterns,
with an inclusive pattern range and optional QC-frame exclusion. Browser CSV
imports use file modification timestamps (`browser_last_modified`); original
creation times are unavailable. Local folder imports use creation times
when available, with modification-time fallback recorded.

## Scientific parameters and boundaries

### Gold normalization and horizontal tracking

Choose **Left**, **Right** (default) or **Both**. Drag on the raw image or
enter half-open full-image bounds. For two patches, switch **Draw / edit**
between left and right. The rectangles must be separate and ordered.
**Detect gold** proposes rectangles on the displayed raw image. It uses
a lightly smoothed copy, several brightness thresholds and connected components.
It looks for a bright strip in the requested half of the image, favors a width
near 15 px, and applies an adjustable inset (default 3 px on each edge). There is no fixed
MS gap or full-height requirement. Review overlays for other bright features,
tilt or weak edges. You can replace any suggestion by drawing a rectangle.

All reference values use unsmoothed raw data. Each full image is divided by
its own positive, finite reference. Display limits have no effect.

| Statistic | Pixels and estimator |
| --- | --- |
| Median (default) | Median of all ROI pixels |
| Mean | Arithmetic mean of all ROI pixels |
| Trimmed mean | Remove floor(N × trim / 100) samples at each end, then average. Default 10% per tail. |
| Brightest N | Average the top N pixels (default 100). Ties use row-major order within each side. |
| Percentile range mean | Average values within inclusive percentile limits (default 10 to 90). |
| MAD rejection | Average pixels with 0.67448975 × absolute deviation from median ≤ threshold × MAD. Default threshold 3.5. Zero MAD retains only ties at the median. |

**Pooled pixels** filters both rectangles as one sample. Its side summaries
describe the retained pixels from each side, so a side can be empty.
**Equal ROI weights** filters each side separately, then averages the two
reference estimates. Brightest N then requires N pixels per side. Combined
descriptive statistics always describe the selected pixels together.
The final Reference signal row is the denominator. Sample SD and CV are
undefined for a single pixel. CV is 100 × SD / absolute mean.

**Independent** reselects on each image. **Shared across bands** selects
on the reference band of each pattern and reuses those coordinates for
every band in that pattern. Mean and median use all pixels in either mode.
**Global brightest N** retains the original per-image full-frame method.

**Fixed ROI** uses one set of rectangles for the dataset. For **Automatic X**
or **Manual per pattern**, define the base on the reference pattern first.
Other patterns inherit the base or its tracked position until edited.
Automatic tracking matches median column profiles including the flanks
by normalized correlation at the reference band. It rejects weak or ambiguous
matches, excessive shifts (default limit 20 px) and side disagreement above
3 px. **Check all positions** lists failures. Select the pattern, edit the ROI
and check again. **Reset ROI** on a non-reference pattern removes its override.
With manual edits, the suggested shift is the rounded mean of the changes
in horizontal ROI centers. No automatic Y shift is applied.

Section 4 rebases the suggestion to the pattern on which the MS rectangle
was drawn. Enter X and Y offsets from that base for individual patterns.
**Reset to suggested position** removes a local edit. Redrawing the base
clears all MS overrides. All bands within a pattern use the same final crop.

The ZIP retains gold settings, per-pattern positions, full-image pixel lists,
reference statistics, MS suggestions and final offsets. Summary table exports
include `gold_statistics.csv`. Apply saved settings requires fresh spatial
selections on new data. Reproduce reuses committed positions and pixels.

### Optional stages and live preview

The Fourier and rolling-ball checkboxes start unchecked in a new UI session
and independently enable each stage. Imported projects and shared dataset
settings retain their saved enabled flags.
A disabled stage passes its input values through unchanged. Its diagnostic
mask/gain is one; a bypassed rolling-ball background is an identity field,
not an estimated physical background. Both enabled flags are exported.

The inspection spectrum shows up to ten candidate conjugate pairs, following
notebook 06: 5-by-5 local maxima, one half-plane, and a central exclusion radius
(default 0.025 cycles/pixel). Rankings use FFT amplitude before display scaling.
The table shows both coordinates, period, amplitude, and Added/Not added status.
Add pair and Remove pair update both conjugate coordinates together. Clicking Add pair or
a spectrum point puts both signs into the notch list without duplicates.
The underlying mask combines rejection by maximum, so explicitly listing both
partners does not double the suppression. Candidates are not confirmed noise.

Parameter edits automatically preview the current pattern and band after a
450 ms pause. Preview runs at full crop resolution using the exact same
processing function as batch processing, without changing committed arrays.
Only one preview runs at a time; newer edits replace pending work and stale
responses are discarded. Larger rolling-ball radii may take longer to update.
The before/Fourier/rolling images each use their own colorbar limits. Use Process all
involved bands to commit the settings before calculating absorbance and CNR.

- Notch coordinates are `(fy, fx)` in cycles/pixel, unrelated to cm^-1. Their
  symmetric partners are added automatically. Sigma X and Sigma Y independently control the Gaussian
  widths, strength controls rejection depth, and protect radius passes low
  frequencies unchanged.
- Low-pass x/y cutoffs are half-amplitude frequency semi-axes. Equal widths
  give a circular mask. Lower widths smooth more strongly along that axis.
- Rolling-ball radius is spatial pixels; cap height is in input-signal units.
  Dark-feature mode estimates an upper background; bright-feature mode a lower
  background. Correction multiplies by median(background)/background.
- A rectangular analyte-free ROI must contain only finite positive values in every
  selected image. Extreme-pixel modes rank only finite positive signal,
  break ties in row-major order, and reject counts larger than the available
  pixels. Selection coordinates and a mask are exported for every image.
- CNR is abs(target mean - background mean) / background sample standard
  deviation (ddof=1), using the common finite-pixel intersection per image
  across available stages. Undefined and unavailable values are null in JSON.
- Shared coordinates assume registered images; no automatic registration is
  performed. CNR changes alone do not validate image resolution or calibration.

## Code structure

`ui/app_processing.py` owns a local session, input discovery, workflow state,
API endpoints and ZIP export. Numerical work calls `src/qcl_analysis` functions
used by notebooks 04-06. `ui/static_processing/app.js` coordinates selections,
state-dependent navigation, previews and canvas ROIs. CSS and HTML provide a
separate local interface. `ui/uploads.py` handles file-chooser imports and ZIP
filenames; `ui/reproduction.py` handles project recipes and verification.
`uploads.js` and `line_profile.js` provide shared browser helpers.
No frontend package installation or remote hosting is
needed. The server serves only named frontend assets and binds to localhost.

Mutation requests run serially under a session lock and commit complete stage
results. Reconfiguring bands, crops, processing or R0 clears dependent numerical
results; the browser also locks downstream pages when inputs are edited.
This is a single-user in-memory session, not a persistent multi-user service.

## CNR and display contrast

Section 8 CNR uses numerical values clipped to the current display percentile
limits, before color mapping. The default 0–100 leaves finite values unchanged.
The percentile setting applies to every selected pattern/band; the actual bounds
follow each image’s independent display scale. No image-processing arrays are changed.
Changing percentiles requires recalculating CNR before exporting. In multi-folder
comparison, changing a folder's percentile automatically recalculates its CNR.

Clipping can suppress background variation and inflate CNR, so this is a measure
of the adjusted display, not an independent measure of acquisition quality.
Unadjusted CNR remains available alongside the adjusted value. `cnr_summary.csv`
and `metadata.json` record each pattern, band and stage, both CNR values,
percentiles, actual clipping bounds, adjustment method and validity status.

Each image has its own optional **Set lower limit to 0** switch, including raw
inspection, individual processing diagnostics, baseline inspection and timelapse.
Multi-folder comparison has an independent switch on each dataset image.
Selections are retained per plot within the current page session; changing one
plot does not change any other plot's scale.
It changes only color mapping: negative values saturate at the lowest color,
while numerical arrays, spectra, percentile-based CNR and unadjusted CNR remain
unchanged. If the display upper bound is nonpositive, a small positive bound is
used to keep the color scale valid. Turn the switch off to restore the normal
display range. Exported videos use the selected display scale.

## Pixel baseline inspection

Step 6 calculates absorbance and shows it alongside the corrected signal previews.
Continue to step 7 and click Calculate baseline correction to commit the
pixelwise fit. Step 7 shows before/after absorbance and the pixel inspector.
Reference-only bands have no corrected center image. Step 8 (Calculate CNR) provides stage comparison and CNR. After calculating
CNR, step 9 provides optional timelapse creation; Skip Timelapse goes directly
to step 10 (Export results). No video needs to be built to export results.

The pixel inspector has independent pattern and center-band selectors. Click
its absorbance image or enter zero-based crop-local x/y coordinates to inspect
the committed fit. The chart shows reference absorbances, the fitted line,
the baseline at the center, and the center absorbance before and after
subtraction. A table lists each reference's fitted value and residual. Two
references interpolate; additional references use unweighted linear least
squares. Invalid pixels are reported without substituting zero. Editing the
analyte-free selection hides these results until absorbance is recalculated.

Video stages follow processing order: raw, reflectance, Fourier, rolling ball,
absorbance before baseline, and absorbance after baseline.

## CNR display and pattern ranges

Section 8 calculates only CNR = abs(signal-background)/noise. Signal is the
target mean, background is the background mean, and noise is the background
sample standard deviation (ddof=1). The same finite-pixel intersection is used
across stages. Each image has a title followed by a separate parameter line.
CNR is displayed as an integer; signal, background, noise and absolute contrast
use scientific notation with two decimal places. These are display formatting rules only: calculations
and CSV exports retain full precision. Undefined values display as a dash.

In section 2, enter start and end pattern indices and click Select range to
replace the current selection with complete patterns in that inclusive range.
Incomplete and missing patterns are skipped. Empty or invalid ranges leave
the current selection unchanged; individual checkboxes remain editable.

Notch sigma X/Y are standard deviations in cycles/pixel along the frequency
axes. Equal values reproduce the circular notch; legacy `sigma` remains a
fallback for callers that omit an axis. Live previews include the signed
spatial signal removed by Fourier filtering (input minus filtered), with a
symmetric color range. Adding/removing notches and editing either width trigger
the same debounced preview as other filter parameters. Combined mode's removed
image includes low-pass filtering. This preview does not commit batch results.

Section 2 also provides Unselect all, which clears pattern checkboxes and
invalidates downstream steps until a new selection is confirmed.

## Optional multi-folder comparison

In section 1, check Compare multiple folders in dataset tabs, then open the
multi-folder workspace. Choose a folder or spectral CSV files (and optionally a dataset name) to
create a tab. Processing ZIPs can also be imported and reproduced into tabs. Tabs retain their own processing state and can be switched at
any section; a folder that has not reached that section opens its latest
available step. The original single-folder interface remains available.

Sections 2, 3, 5 and 6 each have a workspace-wide sharing switch, visible when
multiple folder tabs exist. Sections 2 and 5 default off; Sections 3 and 6 default on:

- Section 2: center/reference wavenumber mappings.
- Section 3: gold selection, side, estimator, screening, tracking mode and QC settings. Reference patterns, bands and spatial selections stay local.
- Section 5: Fourier and rolling-ball settings, including enabled flags.
- Section 6: analyte-free selection method and extreme-pixel count.

New folders inherit the current shared settings. Turning a switch off retains
current values and allows each folder to edit that group independently. Turning
it back on restores the settings last committed by the first folder to complete
that section (or the first available folder settings if none has completed it).
The switch state is reflected in every tab. Changes invalidate affected results
only when parameter values change; each folder must be recomputed separately.

Pattern selections, spatial ROIs, drift references, per-pattern analyte-free
reference bands, search bounds, CNR background source/ROIs and display limits
remain independent. No spatial selection is copied between folders.

After calculating CNR in every folder, open Final comparison. Select a common
stage, use a common wavenumber or select a different band per folder, and choose each folder's pattern and display
percentiles. Each image has its own colorbar, CNR parameters and ROI outlines.
The page checks that committed settings agree only for groups whose sharing
switch is on. Different settings are allowed for groups switched off; comparison
still uses a common stage. Wavenumbers may differ when per-folder selection is enabled.
Export all datasets downloads one ZIP with a result archive per folder and a
JSON dataset/CNR summary. All datasets remain in local server memory; restarting
the server clears them, and reloading the workspace resets the browser tabs.

## Full-raw ROI absorbance spectrum

Section 1 includes an independent **ROI absorbance spectrum** panel after file
discovery. Assign center/reference bands first to enable a center-band preview.
Select a pattern and preview wavenumber, then drag the cyan analyte
rectangle and green analyte-free rectangle on the full raw MCT image. The
preview band only assists selection; calculation reads every measured band
available in that pattern. Both rectangles use full-image coordinates with
exclusive upper bounds, and do not change the processing or analyte-free ROIs.
Changing the pattern clears both rectangles; changing a rectangle clears the
previous spectrum and disables export until recalculation.

For each band, `I` and `I_bg` are the respective ROI means, and
`A = -log10(I / I_bg)` (the ratio of means, not the mean of pixel absorbances).
The two plots show the raw mean signals and absorbance. No normalization,
baseline correction, registration or interpolation is performed. Non-finite
ROI pixels or non-positive means invalidate the corresponding absorbance;
invalid values appear as gaps, with a status in the table. Mismatched image
shapes and out-of-bounds ROIs are rejected. Missing bands are reported.

**Export CSV** includes measured wavenumber, `I`, `I_bg`, ratio, absorbance,
status, pattern, preview band, ROI pixel counts and both rectangles' coordinates.
Numeric exports preserve calculation precision. Color bar ticks use three
fixed decimal places.

ROI selection rectangles use opaque, unfilled 1 px dashed vector outlines,
including the final folder comparison. Import data shows ROI spectra as lines
without point markers; the separate full-raw single-pixel inspector is removed.

The Section 1 **Assign centers and baseline bands** button opens the existing
band editor inline. **Done · keep viewing spectrum** closes it without changing
sections. Section 2 remains available through the sidebar. The same mapping is
used for processing and spectrum annotations. Vertical dashed lines mark centers and their baseline references in the same
color per group, with colored wavenumber labels on the horizontal axis. Use the
center selector to inspect one center/reference group or all groups. Selected bands within the plotted wavenumber range are marked.

Optional Savitzky–Golay (SG) smoothing applies only to the ROI absorbance curve.
It defaults off, with an 11-band window and polynomial order 2. The window must
be odd, at least 3, and no larger than the number of measured bands; the order
must be non-negative and smaller than the window. SG requires finite absorbance
and evenly spaced, increasing wavenumbers. No missing bands are interpolated.
When enabled, the raw curve remains gray and the SG curve is black. Without SG, raw absorbance is black. CSV export retains raw absorbance and adds `absorbance_sg`,
SG settings, and the center/reference mapping. This smoothing does not alter
subsequent image processing or baseline correction.


Section 1 preview wavenumbers are restricted to selected centers available in
that pattern. The current selection is preserved when possible. With no
available selected center, the preview is disabled and prompts for a center;
the calculated spectrum still includes all measured bands, including references.

The ROI spectrum supports independent Fourier and SG switches, both off by
default. Fourier is a one-dimensional hard low-pass with a configurable cutoff
in cycles per sampled band (default 0.1, range >0 to 0.5). It reflects N−1 samples
on each side before the FFT, preserves frequencies at or below the cutoff, and
crops the inverse FFT back to the original samples. At 0.5 all frequencies pass.
When both switches are enabled, Fourier runs before SG. All enabled filters
require finite values and uniformly spaced spectral samples.

The main plot compares raw absorbance (gray) with the final output (black).
Fourier diagnostics separately show raw versus Fourier output before SG,
Fourier amplitudes before/after/removal, the cutoff and rejected frequency
region, and the removed component (raw minus Fourier output). FFT amplitudes
are |FFT| divided by the reflected sample count. CSV export includes raw,
Fourier, SG and final absorbance columns, along with the enabled filters and
settings. These filters do not alter later image processing stages.

ROI Fourier filtering also offers **Notch** and **Low-pass + notch** modes.
Enter one or more comma-separated notch centers in cycles/band (0 < f ≤ 0.5)
and a full width. Each notch rejects frequencies within center ± width/2;
zero frequency (DC) is preserved. Combined mode rejects the union of the
notches and frequencies above the low-pass cutoff. The frequency plot labels
each notch center and shades rejected ranges. The status reports how many FFT
bins were removed; very narrow notches may contain no sampled frequency bins.
CSV metadata includes the mode, notch centers and width. SG, if enabled, still
runs after the chosen Fourier filter.


## Reuse the absorbance reference for CNR

Section 6 commits the exact analyte-free coordinates when Calculate absorbance
succeeds. In Section 8, **Use Section 6 analyte-free selection as background**
(default off) reuses those saved coordinates for each pattern and band across
all stages. Rectangular selections appear as cyan dashed outlines; brightest/
darkest selections appear as the same thin cyan crosses used in Section 6.
Pixels are not re-ranked at different stages. A search rectangle for extreme
pixel selection is not itself used as the CNR background.

Select a target ROI that does not overlap the background pixels. Turning reuse
off clears the selection and requires a new manually drawn background rectangle.
Switching modes clears CNR and the target ROI. Upstream edits continue to require
recalculation. CNR exports record `background_source` (`manual` or `analyte_free`);
the existing per-image cell-free coordinate and mask exports identify the saved
background when reused. Multi-folder comparison preserves the source and markers.


## Section 8 line profiles

Choose **Horizontal** (default) or **Vertical**, click **Select line start / end**,
then click a start and end position on any stage images. The end snaps to the
selected axis; diagonal lines cannot be drawn. Changing direction clears the
existing line. A cyan dashed line with S/E labels appears at the same
crop-local coordinates on every stage. Each available image gets its own
profile underneath: horizontal position is distance from the start in pixels;
vertical values are the actual intensity, reflectance or absorbance for that
stage. Samples include both endpoints, are at most one pixel apart, and use
bilinear interpolation. Invalid contributing pixels create gaps. Display
percentiles and colorbar zero anchoring do not change profile values.

Changing the preview pattern or wavenumber retains the line and refreshes all
profiles. **Clear line** removes it. Upstream configuration changes clear it.
Line selection does not modify CNR regions, calculated CNR or processing arrays,
and remains independent between folder tabs.


Final comparison also provides a Horizontal/Vertical selector, line-selection
button and Clear line button beneath each dataset image. Each folder retains
its own line in crop-local coordinates, allowing for different image shapes and
feature positions. Changing stage, wavenumber or pattern refreshes its profile
with the selected dataset's values. Out-of-bounds saved lines are cleared.
The chart uses the same actual-value sampling and distance axis as Section 8.
Neither selecting nor clearing a line changes CNR or its ROI overlays.


## Reproducible project ZIP (format version 2; version 1 import supported)

Section 10 defaults to a lightweight settings project with summary CSV tables.
Select **Complete reproducible project** to include raw inputs and every stage,
or use **Custom export** to choose raw inputs, individual stage CSVs, auxiliary
arrays and summary tables. Required parameters, saved coordinates, input identities,
checksums and environment information cannot be deselected. Enter a **ZIP file name** before
downloading (default `qcl-processing.zip`). Final comparison has its own filename
field (default `qcl-folder-comparison.zip`). Chinese names are supported; an
omitted `.zip` is added, invalid filename characters are replaced, and a blank
name uses the default. The browser determines the download location.

Result CSVs use the descriptive filenames listed below. Metadata remains
compatible, and older project filenames are accepted on import. The ZIP also includes:

- `inputs/*.npy` (optional): full, uncropped raw images as lossless float64 arrays. They
  cover selected processing patterns/bands, plus every measured band of the saved
  Section 1 spectrum when **Include all measured raw bands** is selected. These are the actual loaded
  numerical inputs, not a later reread of original files or their CSV formatting.
- `recipe.json`: complete effective parameters, spectral configuration, committed
  crop positions and reference selections, QC and CNR configuration.
- `environment.json`: Python/package versions, Git commit/dirty status when
  available, and SHA-256 fingerprints of numerical processing source files.
- `verification.json`: per-array fingerprints for all results, plus QC records,
  even when the corresponding CSVs are omitted.
- `manifest.json`: format version and size/SHA-256 inventory for every other file.
- `reproduction_report.json`: verification report when exporting a reproduced
  session whose numerical results have not subsequently been recalculated.

In the standalone Section 1 interface, choose **Import processing ZIP**, select
a previously exported project, and click **Reproduce processing**. The original
source directory is not needed when raw inputs are embedded. For lightweight
projects, choose a local raw folder or spectral CSV files. External inputs must
match the recorded pattern/band, shape and numerical fingerprint; they replace
the ZIP inputs only, not its parameters or saved selections. The importer validates the package, builds an
isolated session, reruns Sections 2–8 using the currently installed code, then
replaces the active session only after successful processing and verification.
Checksum/schema/processing failures leave the prior session intact. Numerical
mismatches are reported and the recomputed results remain inspectable.

Saved full-image gold pixels, crop positions and crop-local analyte-free pixels
are reused without rerunning automatic selection or drift tracking. The signal
values, reference estimates, Fourier/rolling-ball stages, absorbance, baseline and
CNR are recalculated. Saved result arrays are used only as verification targets.
The report checks shapes, invalid-value positions, arrays/masks, reference
levels, R0, QC and CNR. It distinguishes exact agreement, agreement within
`rtol=1e-10, atol=1e-12`, and mismatches, with numerical error statistics.
Omitted arrays are verified by exact numerical fingerprint. A changed fingerprint
without the original result array is marked **unverified**, not within tolerance
and not a proven numerical mismatch. Version 1 projects retain CSV-based checking.
Environment differences are reported separately; no code from the archive is executed
and no dependencies are installed automatically.

The UI restores numerical controls and opens Section 10's verification report
(or Section 8 if the package did not contain CNR). A JSON report can be
downloaded. Before exporting, recompute any edited processing/CNR settings.

The standalone importer accepts one project ZIP. The multi-folder workspace
accepts one or more project ZIPs and the complete multi-dataset export ZIP;
its contained projects are reproduced into separate tabs. Dataset names are
retained from multi-dataset bundles. Sharing switches, line
plots, video settings and per-image display preferences are not restored. Previously
exported result-only ZIPs without a manifest cannot be replayed; re-export from
a processed session using this version. Uploads are limited to 1 GiB compressed
and 4 GiB expanded. Archive members are never extracted to arbitrary paths.


## File chooser imports

Section 1 and the multi-folder workspace offer **Choose folder…**, which opens
an operating-system directory chooser on the computer running the server.
A pattern, stacks or acquisition folder is read directly from its original
location, with no upload or 1 GiB folder limit. Keep the source available for
the duration of the session. Local folder imports preserve the existing
creation-time/modification-time fallback behavior. Cancelling the chooser leaves
the previous selection unchanged; failed discovery leaves the current session intact.

Alternatively, **Spectral CSV files** selects all required bands from one pattern.
The browser streams a metadata header and file bytes; the server writes them to
a session-owned temporary directory in chunks of at most 1 MiB. No aggregate
1 GiB CSV limit applies. Relative names and declared sizes are validated, and
incomplete uploads are rejected. CSV selection cannot access unselected siblings.
Timestamps use each file's `lastModified`, recorded as `browser_last_modified`.
Original files are untouched. Large datasets still require disk space and memory
for numerical processing; direct folder access avoids an extra input copy.

ZIP requests are also streamed to temporary disk, with incremental checksums
and disk-backed nested project archives. The existing 1 GiB compressed / 4 GiB
expanded ZIP validation limits remain in force. Numerical reproduction still
loads the selected image arrays for processing.

In multi-folder mode, select **Processing project ZIP** to reproduce a project
or an entire multi-dataset ZIP into tabs. Each bundle is fully reproduced
before any of its tabs are registered. Multiple selected ZIP files are imported
sequentially; earlier successful ZIPs remain if a later ZIP fails. Imported
recipes are preserved rather than silently overwritten by workspace settings.
If enabled sharing groups differ, turn off those groups' switches or explicitly
reconfigure and recalculate before Final comparison.

## CNR and timelapse color maps

Sections 8 and 9 have independent **Color map** selectors: Inferno (default),
White → black (RI), Black → white, Black → magenta, Black → yellow, and
Black → blue. The monochrome maps are linear ramps; white-to-black matches the
inverted RI scale. Section 8 applies its selection to all stage images and
refreshes immediately without invalidating CNR or changing ROIs and profiles.
Changing the timelapse map rebuilds an existing video preview. Preview color bars
and exported MP4 color bars use the selected map. Color mapping does not change
arrays, percentile limits, or CNR. These display preferences are local to each
dataset tab and are not restored from project ZIPs.

Timelapse timestamps use the earliest available file timestamp across all
 discovered bands of each pattern, independent of the displayed wavenumber.
**Pattern stride** selects every Nth pattern starting at the start index, before QC
exclusion. Each frame's **dt** is the difference between its acquisition start
and the previous displayed frame's start. The first frame and pairs missing
timestamps show a dash. **elapsed** is relative to the first displayed frame.
Both values are displayed to the nearest second. Automatic playback uses 4/N FPS.
Enter a playback FPS to override it, or clear the field to return to automatic.
In preview and MP4, a skipped sampling position extends the preceding frame's
hold proportionally. The last frame holds for one playback interval.
File timestamp sources retain the
creation-time / modification-time fallback rules described above. Only metadata
available in the current dataset can be used (reproduced ZIPs may contain a
subset of the original bands and patterns).

## Temporal signal diagnostics

Section 3 plots the committed gold signal against pattern at the selected
band and against wavenumber for the selected pattern. Both plots include
QC-flagged results. For two ROIs they also show side estimates. Editing
normalization settings hides both graphs until normalization is recalculated.

Section 6 shows **R₀ vs. pattern** and **Median R vs. pattern**, also following
Preview wavenumber. R₀ is the committed corrected-signal mean over the exact
cell-free selection. It appears after Calculate absorbance and is cleared when
that selection or upstream processing changes. Median R defaults to the on-MS
crop before Fourier/rolling-ball correction; a selector switches to the full
reflectance image or the corrected on-MS image. The median includes all finite
pixels in the selected image region, including negative values, without display
clipping or color-map transformations. Without gold, the corresponding graphs
are labeled I_bg and Median I and use raw-intensity signal units.

Each curve includes all selected patterns, including QC-flagged ones, in numeric
pattern order. The horizontal axis uses actual pattern indices, preserving gaps
in selection. Expand the values table below each panel to inspect the numbers.
Changing the preview pattern does not change these across-pattern curves.

## Image orientation, PNG downloads and background preview

The Horizontal flip and Vertical flip controls are in Section 8 directly below
Calculate CNR for all images. They apply only to that section's heatmaps and
ROI/point/line overlays. Final comparison has its own independent controls.
Other processing sections and timelapse/video exports retain normal orientation. Pointer selection is mapped
back to original coordinates. Plots and colorbar text keep their normal
orientation. Numerical arrays, CSV exports and saved ROI coordinates retain
acquisition orientation. Each dataset tab keeps its own Section 8 flip settings;
project ZIPs do not restore them.

Each available Section 8 stage image has a Download current image · PNG button.
The PNG includes the pattern/band/stage title, displayed CNR and background
parameters, display limits, current orientation, color scale and ROI/line
overlays. When a line profile is present, its plot and sampling-position details
are included below the image in the same PNG. Text wraps and the export grows
vertically to fit all information. The profile keeps normal axes and S-to-E
ordering even when the heatmap is flipped. Selecting a background ROI immediately shows
A_bg and sigma_bg (sample standard deviation, ddof=1), before selecting a target
or calculating CNR. Reusing the Section 6 reference also previews these values.
Background preview uses the same common finite pixels and percentile clipping
as final CNR. It does not commit a CNR result or unlock result export.

Stage CSV filenames now describe their contents:

| Previous name | Exported name |
| --- | --- |
| raw.csv | [1]_Intensity_raw.csv |
| reflectance.csv | [2]_Reflectance_gold_normalized.csv |
| fourier.csv | [3]_Signal_Fourier_filtered.csv |
| rolling.csv | [4]_Signal_flat_field_corrected.csv |
| absorbance.csv | [5]_Abs_uncorrected.csv |
| baseline.csv | [6]_Abs_baseline_corrected.csv |
| linear_baseline.csv | [6]_Abs_fitted_linear_baseline.csv |
| background.csv | [4]_Rolling_ball_background.csv |
| gain.csv | [4]_Flat_field_gain.csv |

Masks and reference coordinate files also receive their associated stage prefix.
The importer accepts numbered names and both previous unnumbered conventions.


## Image pixel axes

All processing heatmaps show X (pixel) and Y (pixel) axes, including raw ROI
inspection, normalization, cropping, live processing diagnostics, baseline
inspection, Section 8, timelapse and final folder comparison. Pixel centers are
zero-based (0 through width−1 / height−1); cropped images use crop-local
coordinates. FFT images show their array pixel indices alongside the existing
frequency annotations. Spectral and line-profile plots retain their physical
axes. Image axes use the numerical array dimensions, not the enlarged preview
PNG resolution, and adapt to the display size. Section 8 flips reverse tick
positions while keeping text readable and original pixel coordinates intact.
Section 8 PNG downloads and MP4 exports include the same pixel axes.


## Independent image colorbars

Every processing image uses only its own finite pixel values to calculate the
selected percentile limits. This applies to previews, baseline before/after,
Section 8 and Final comparison (by default). Timelapse/MP4 uses a single
range across included patterns at the selected wavenumber and stage.
Final comparison alone can optionally share limits across folders for the same
selected stage; before/after stages are never pooled together. At 0–100 the limits are that image's
minimum and maximum, apart from the explicit per-image zero-limit switch.
Signed-difference diagnostics retain a symmetric range based on their own data;
transmission masks retain their dimensionless 0–1 scale.

CNR clipping and background previews use each individual stage's range. New
projects record `cnr_contrast.scale_policy = per_image`. When an old ZIP is
imported, historical CNR is first verified under its saved grouped-scale rule;
current CNR is then recalculated with independent image scales. The verification
report states this migration. Processing arrays and unadjusted CNR are unchanged.

## Final comparison image tools

Final comparison includes Horizontal flip and Vertical flip controls for all
currently compared images, independent of the individual dataset tabs. Image,
ROI and line overlays flip together; pixel tick positions follow the original
coordinates and line selection maps clicks back to those coordinates.

The Color map selector offers the same six maps as Section 8 and works with
independent image colorbar limits. Color maps and flips do not alter
CNR or the numerical arrays.

Each available dataset image has Download current image · PNG. It exports the
dataset name, pattern, wavenumber, processing stage/basis, CNR parameters and
pixel counts, active color limits/map, pixel axes and ROI/line overlays. The
dataset's current line profile and sampling information appear beneath the
image in the same PNG. Pending profiles are calculated before export, and the
plot keeps normal axes when the image is flipped.


Line-profile S/E labels keep their normal text orientation when either or both
flip controls are enabled. Their positions follow the selected image pixels.
This applies to Section 8, Final comparison, newly drawn lines, existing lines
and downloaded PNGs.


Final comparison's **Use the same colorbar limits across folders · current stage
only** defaults off. Automatic limits use the selected stage and wavenumber
at each folder's selected pattern. Manual min/max values override these limits;
**Use selected images’ min / max** restores automatic selection. Stage or
wavenumber changes reset to automatic limits. Automatic limits follow pattern
changes, while manual limits stay fixed. Per-folder percentiles and zero-limit
controls are disabled while sharing is on and restored when it is off. Shared
limits affect only the comparison display and downloaded PNGs, not processing
arrays, CNR or the independent stage scales in Section 8.


Section 9 uses one colorbar range for the entire video. At the default 0–100
percentiles, its bounds are the finite minimum and maximum across the included
patterns for the selected wavenumber and processing stage. Patterns outside the
video range, unselected patterns, QC-excluded frames, other bands and other
stages do not contribute. Custom percentiles apply to the combined frame values;
the explicit zero-limit switch can still set the lower display bound to zero.
The preview and exported MP4 retain the same limits on every frame.

### Independent wavenumbers in Final comparison

Disable spectral sharing in Section 2 when folders need different centers or
references. In Final comparison, use **Wavenumber selection → Choose wavenumber
per folder** (the default) to add a band selector alongside each folder’s Pattern selector.
The image stage remains shared. Each card’s metrics, profile and PNG use its
selected band, and the card lists that band and its baseline references or skipped
status. Optional shared color limits use the extrema of these selected images;
manual limits remain available. Switching stages retains valid selections and
requires explicit reselection if a selected band has no result at the new stage.

Processing ZIPs save `baseline_enabled` per center and omit corrected-baseline CSVs
for skipped centers. Replay honors the saved choices; older ZIPs without this field
retain the historical baseline-enabled behavior. Timelapse baseline selection
includes only enabled centers; when none exist, the default becomes absorbance.

Double-click a dataset tab name to rename it; click the adjacent **×** to remove it. Renaming updates comparison cards, PNG titles and the dataset names saved in comparison ZIPs. Removing a tab discards its in-session processing and temporary imported copies, never the original input folder or saved ZIP. Tab management is disabled during processing or import.

### Apply saved settings to new raw data

Both project import interfaces offer **Apply saved settings to new raw data**.
Choose a local folder or CSV files. This loads the spectral mapping, baseline
choices, normalization, Fourier/rolling settings and analyte-free method/count
into an isolated configured dataset, then opens Section 3. All new patterns must
have the required bands. Old gold/analyte-free pixel positions, crop/drift ROIs,
CNR ROIs and old results are not reused. Confirm normalization and select new
spatial regions before processing. This mode produces no reproduction claim.

Both standalone and comparison exports expose the same content choices.
Comparison choices apply to every included dataset. For external-input imports
of bundles whose datasets need different raw folders, import each inner
`results.zip` separately with its own raw source. Existing 1 GiB compressed /
4 GiB expanded import limits still apply; use lightweight export for large runs.

When shared settings block Final comparison, **Why comparison is blocked** lists
conflicting enabled sections (2, 3, 5 or 6), each dataset's differing saved values,
and **Open Section** buttons. Sharing is workspace-wide, so the table marks it ON
for all folders rather than implying independent per-tab switches. Incomplete
processing/CNR is reported alongside parameter conflicts. Disabled sharing groups
are excluded from the comparison gate and its diagnostics.


## Include the Section 1 full spectrum in Section 10

This option applies only to spectra calculated from QCL images. Use the separate downloads in [FTIR spectra](#ftir-spectra) and [Incubator operating data](#incubator-operating-data) for standalone files.

The **Section 1 · Full spectrum** selector is independent of stage-image CSVs:

- **Parameters and verification results** (lightweight preset): saves the last
  successfully calculated spectrum's pattern, all measured wavenumbers, full-image
  analyte/background rectangles, Fourier/SG settings, display/marker settings,
  input fingerprints and original numerical results. Reproduction requires the
  original full set of spectral CSVs unless those inputs are already in the ZIP.
- **Include all measured raw bands** (complete preset): additionally includes the
  full raw images needed for that spectrum, including bands and patterns not used
  by Sections 2–8. Shared input arrays are stored only once.
- **Do not include full spectrum**: exports processing without the spectrum.

Calculate the Section 1 spectrum first. Valid filter changes are saved automatically;
ROI edits require **Calculate spectra** again. The ZIP contains the last successful
spectrum, not uncalculated edits. If no spectrum has been calculated, none is added.
Only one spectrum snapshot per dataset is saved. Its numerical table is also
available as `spectrum/[1]_full_spectrum.csv` inside the ZIP. A failed filter calculation keeps
the previous valid snapshot; recalculate valid settings before exporting.

Import with the existing Section 1 project importer. For a parameters-only project,
choose **Choose local raw data folder** or **Choose raw CSV files** as its source;
provide every measured band, not only processing centers/references. Missing or
changed spectrum inputs fail import without replacing the current session.
Reproduction recomputes ROI means, absorbance and enabled spectral filters, adds
these checks to the verification report, and restores Section 1's ROI plots and
controls. Applying processing settings to new data does not reuse the saved spectrum.

## Export order and browser lifecycle

Per-pattern/wavenumber result CSVs use fixed processing-stage prefixes:
`[1]_` raw, `[2]_` reflectance, `[3]_` Fourier, `[4]_` flat-field,
`[5]_` absorbance, `[6]_` baseline. Auxiliary arrays and saved pixel coordinates
use the number of their associated stage. Skipped stages leave numbering gaps.
The combined spectrum table is `spectrum/[1]_full_spectrum.csv`; its columns
retain the raw/Fourier/SG processing order. Older unnumbered project ZIPs
remain importable, including lightweight fingerprint-only projects.

The CLI server tracks top-level UI pages, not comparison iframes. Closing the
last page normally stops the server after 10 seconds; reloads/navigation within
that grace period keep the session. Background tabs are not timed out. Browser
crashes or dropped close notifications require manual Ctrl+C. Export first.
When Ctrl+C stops the server, open UI pages attempt `window.close()`. Browsers
can block closing tabs that were not opened by script; those pages instead show
a stopped-server message. This does not send keystrokes to VS Code or close
its terminal. Internal desktop launchers retain their controller lifecycle.
