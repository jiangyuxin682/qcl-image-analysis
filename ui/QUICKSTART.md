# QCL Processing Workbench: from first import to export and reproduction

Start with the [macOS / Windows installation guide](INSTALLATION.md). This guide follows the current ten-section interface. For algorithms, detailed parameters, and archive structure, see the [Processing reference](README_PROCESSING.md). Bold control names correspond to the interface.

**Before starting a new batch**, install the [Section 6 model environment](INSTALLATION.md#cellpose-setup) if you want the default Cellpose-SAM preview. Choose **Robust automatic** for threshold-based selection using just the core installation.

## Before you start: terminology

| Term | Meaning |
| --- | --- |
| Dataset / folder / data tab | One dataset; each occupies a tab in the multi-folder workspace |
| Pattern | A group of images from one scan/time point, not a wavenumber |
| Wavenumber (cm⁻¹) | Spectral coordinate identified from the CSV filename |
| Center wavenumber | A target band to analyze; you can select multiple centers |
| Reference wavenumber | A spectral band used for baseline correction |
| ROI | A region of interest in image pixels. Crops are rectangular. Automatic gold outlines can follow a tilted strip. |
| On-MS ROI | The sample region cropped for subsequent processing |
| Analyte-free region | A spatial reference without the target analyte, used for absorbance |
| CNR background / target | Regions used to measure background variation and target signal |
| Image stage | Raw, after Fourier, after flat-field, absorbance, after baseline, etc. |

Spectral reference wavenumbers, the gold reference, and spatial background ROIs serve different purposes. Choose them according to your experiment. Check that any proposed gold ROI covers gold and that your analyte-free selection is suitable.

## 1. Prepare and import data (Section 1)

### Standalone viewers

Open **Import data & inspect full spectrum**. You can use either panel before
choosing an image folder. If you only need plots, you can stop after downloading
them. Each **Clear plots** button clears that panel's files and plots so you can
select the same files again. It leaves the original files and the other panel intact.

**FTIR spectra**

1. Choose **Sample R · TXT**. Each row should contain wavenumber in cm⁻¹ and reflectance, with no header. Add **Reference R₀ · TXT (optional)** in the same units for a combined reflectance plot and a separate absorbance plot. **Remove reference** returns to R alone.
2. Click **Wavenumber (cm⁻¹)** or **Wavelength (µm)**. Move over either plot to read both plots at the same spectral point.
3. Enter **Min** and **Max** and click **Apply ranges**, or drag a rectangle inside a plot. X is shared and each Y range is independent. **Reset X and Y ranges** restores the full view.
4. Use **Download PNG** for the current view or **Download absorbance CSV** for the full overlapping spectrum. See [FTIR file formats and calculations](README_PROCESSING.md#ftir-spectra).

**Incubator operating data**

1. Select **Incubator log · TXT** with a CSV header beginning with `time_s`. Uncheck any channels you want to hide.
2. **Smooth medium temperature** starts enabled. Adjust **Median window · s** and **Gaussian σ · s** to redraw the curve. **Show raw overlay** adds the original readings. **Reset smoothing defaults** restores 5 s and 120 s.
3. Drag horizontally to zoom all channels or set **Display start** and **Display end** in hours and click **Apply display range**. **Reset to full recording** restores the time range.
4. Set **Statistics start** and **Statistics end** separately. The green band marks the interval. Leave **Use smoothed medium temperature for statistics** unchecked for raw statistics. Choose **Download PNG** to save the visible channels and statistics together. See [log format and smoothing](README_PROCESSING.md#incubator-operating-data).

Both viewers keep data in the current tab. Section 10 project ZIPs exclude these
plots and settings, even when you include the image ROI spectrum.

### Import QCL images

Prepare raw CSVs in a structure like this. These numbers illustrate naming; they are not required bands:

```text
my_acquisition/
  stacks/
    pattern0/
      lineScan_1700_0invcm.csv
      lineScan_1725_0invcm.csv
      lineScan_1750_0invcm.csv
    pattern1/
      lineScan_1700_0invcm.csv
      lineScan_1725_0invcm.csv
      lineScan_1750_0invcm.csv
```

Each CSV must be a non-empty, comma-separated 2D numeric matrix without column headers, row labels, NaN, or infinity. Wavenumbers come from `lineScan_<integer wavenumber>_0invcm.csv` filenames. Selected images must satisfy the processing pipeline's matching-dimension requirements; do not mix scans of different dimensions in one dataset.

1. Start the app and open **Import data & inspect full spectrum**.
2. Set **Input type** to **Data folder**. Use the folder chooser to select an acquisition, stacks, or single-pattern folder.
3. Click **Import files and detect wavenumbers**. Check the detected patterns and bands.
4. Alternatively, choose CSV input and select **all required bands from one pattern** together. The browser cannot read unselected neighboring files. Do not combine multiple patterns through this input method.

Folders are read from local disk; selected CSVs are copied to local temporary storage. Processing does not overwrite the originals, but source files must remain available while you work. No external website upload is needed.

Optionally, draw analyte and analyte-free ROIs to inspect the full spectrum, and use **Assign centers and baseline bands** to select bands. The spectrum preview's 1D Fourier / Savitzky–Golay controls affect only the spectrum preview, not the 2D image filtering in Section 5. First-time users can proceed with the main workflow below.

## 2. Select centers and baseline references (Section 2)

1. Select the center wavenumbers you want to analyze.
2. For each center, decide whether to enable **Apply baseline correction**.
3. If enabled, select at least two distinct reference bands bracketing the center, excluding the center itself. Two references interpolate; additional references use pixelwise linear fitting.
4. If suitable reference bands are unavailable, disable baseline correction for that center. No reference bands are then required, and you can still calculate absorbance and CNR.
5. Select the patterns/range to process and submit the configuration. Patterns missing required bands cannot be used with that configuration.

The processing set includes all centers and their references. Include 1555 and 1658 cm⁻¹ as centers or required references if you plan to use both for cell exclusion in Section 6. Preview pattern/wavenumber controls change the preview only; they do not replace the batch-range configuration.

## 3. Decide whether to normalize to gold (Section 3)

With **Gold patch reference** set to **Yes** (default), the workbench detects
the right-hand patch, tracks X across all selected patterns and previews the
median reference. The first selected pattern and the lowest included wavenumber
(including baseline bands) are fixed for detection and tracking. Changing the
preview leaves this reference unchanged.
Choose **Left** or **Both** if needed. Inspect the overlay
and live statistics. The automatic outline follows a tilted strip. X bounds
describe its midpoint. Editing coordinates or drawing replaces that outline
with a rectangle. A passed tracking check measures alignment only.

1. If **Needs review** appears, click a flagged pattern and draw or adjust
   its rectangle. Tracking refreshes automatically. **Restore automatic ROI**
   removes the current adjustment. **View tracking details** shows the shifts.
2. Click **Calculate reflectance** when ready. The position controls stay locked during calculation. Check the images and reference
   plots. The same button now reads **Continue to on-MS region**. Changes to
   the settings or ROI require recalculation.
3. For images without a gold patch, choose **No** and continue with raw intensity.

Absorbance can still be calculated without gold. Section 6 uses each corrected image's own analyte-free intensity as the denominator.

## 4. Select the processing region (Section 4)

Draw a rectangle inside the metasurface or enter coordinates above the image.
The default **Start & size** uses X start, Y start, width and height.
Choose **Start & end** to enter X start, X end, Y start and Y end.
Coordinates start at zero and exclude the end values. Both formats update the same rectangle.

Click **Crop** when the preview looks right. The rectangle
follows the horizontal gold shifts from Section 3 across patterns. All bands
in a pattern share the same crop. Without gold tracking, all patterns use the
same rectangle.

Switch preview patterns to inspect placement. If a shifted rectangle would
cross an image boundary, adjust the coordinates or redraw it. Correct tracking
errors in Section 3. Each folder keeps its own rectangle.

## 5. Fourier filtering and flat-field correction

Both corrections start off. Choose the preview pattern and band above the two tabs.

1. Check **Enable Fourier filtering** to run **Adaptive peaks + Butterworth (C)** on the current band. Compare **Original**, **Filtered** and **Removed signal** for lost detail.
   - In **FFT + peaks**, cyan pairs are active. Click either member of a pair to toggle it. Shift-click to add a missed frequency. **Restore automatic** clears manual edits for this band.
   - The low-pass starts at 0.35 cycles/pixel and order 4. **Use recommended** updates the cutoff and order for all bands by default. Existing switches and peak selections stay unchanged. Under **Advanced settings**, uncheck **Suggest order and cutoff together** to keep a fixed order, or select **Current band** to limit the scope. **Adaptive peaks only (D)** skips the low-pass.
   - If grid lines remain along an edge and your crop is fully inside the MS, try **Advanced settings → Use neighboring MS pixels for padding**. Check the four reported widths and **Diagnostics → Padding geometry**. The app reflects pixels wherever the estimated margin runs out. Leave this off when the material boundary is uncertain.
   - To enable Fourier filtering on every band, including baseline references, open **Parameter assignment** and click **Apply current settings to all bands** under Fourier filtering. You can then adjust individual bands.
   - **General** detects peaks separately for each band. The original **Biresonant preset** is available under **Advanced settings**.
2. **Flat-field correction** shares settings across bands and estimates a background for each image separately. Enable the correction to start with **Robust plane** for tilt. Compare **Before correction**, **Estimated background** and **Corrected**. Use **Robust quadratic** for curvature or **Rolling ball** for a local background.
3. Check the band counts at the bottom. Click **Process all bands** or **Continue without correction** to commit the batch and advance to Section 6.

Each tab has **Advanced settings**. Expand **Diagnostics** for plots and CSV export, **Parameter assignment** for grouping or copying settings, and **Validation tools** to test signal recovery and sweep parameters. Save validation results before changing images or settings.

For an example of circular artifacts in the fitted background, see the [rolling-ball comparison](../output/rolling_ball_diagnostic.png). The image illustrates how a bright point can affect a large neighborhood. The current outlier option edits only the fitting copy.

## 6. Calculate absorbance (Section 6)

1. **Cellpose-SAM + robust selection** previews the current pattern automatically. It uses the [tracking Python environment](README_SEGMENTATION.md#install-and-launch). Choose **Robust automatic** for threshold-based selection without Cellpose, or draw a shared ROI.
2. With **Joint**, Cellpose segments 1555 and 1658 cm⁻¹ separately. Detection in either band excludes that location. If only one is available the app selects it. If both are missing, check the suggested center or choose any processed band. Choose **Brighter** when cell-free MS appears bright.
3. Check that cyan reference pixels lie outside the green cell coverage contours. The optional red overlay shows holes inside individual cell masks. **Advanced settings** includes a 2 px boundary margin and a minimum of 25 reference pixels. If a band has no detections or the reference is too small, review the band and settings or draw a manual ROI.
4. Click **Calculate absorbance** to run the remaining patterns. Elapsed time and the estimated time left for segmentation appear above the preview. **Cancel** stops after the current image. A retry reuses completed predictions with matching settings.
5. Each pattern shares its reference coordinates across bands. Each image computes its own reference (median by default). Inspect the pixel count, mask overlap and baseline reference offset. The project saves the final Cellpose-assisted reference pixels. Run tracking segmentation separately on baseline-corrected absorbance.

With gold, A = −log₁₀(R<sub>corrected</sub> / R₀). Without gold, A = −log₁₀(I<sub>corrected</sub> / I<sub>bg</sub>). The denominator is the current image's spatial reference, not a reference wavenumber from Section 2.

If all centers have baseline correction disabled, use **Continue to CNR**; Section 7 is marked **Skipped**. Otherwise proceed to Section 7.

For a highly confluent field, compare the cyan selection across representative early and late patterns. A warning about weak separation means the intensity classes overlap. Check each band separately before accepting the joint mask. A high pixel count alone cannot establish that the pixels are cell-free.

## 7. Baseline correction (Section 7)

Click **Calculate baseline correction**, compare before/after images, and inspect individual pixel fits as needed.

Only centers enabled in Section 2 produce after-baseline images. Disabled centers retain their original absorbance, without a fabricated after-baseline result. Mixed configurations process only the enabled centers.

For later single-cell analysis, include the baseline-corrected stage CSVs in Section 10 and prepare a single-band grayscale time series. Follow the [segmentation guide](README_SEGMENTATION.md#choosing-the-input-for-tracking) to generate fresh labels.

Before/after colorbars are independently calculated from their images by default. Compare numerical values and ticks, not just apparent brightness.

## 8. CNR, image inspection, and downloads (Section 8)

1. Select the background by drawing an ROI or reusing Section 6's analyte-free pixels.
2. Background statistics A<sub>bg</sub> and σ<sub>bg</sub> appear once the background is selected, before a target ROI is required.
3. Select a target ROI without overlapping the background. Check the valid pixel counts.
4. Click **Calculate CNR for all images** and wait for results.

CNR uses the target mean, background mean, and background standard deviation. Insufficient valid background pixels or zero background standard deviation do not give a valid CNR. Recalculate after changing upstream parameters or ROIs.

- Each stage has an independent colorbar and X/Y pixel axes. Default percentiles are 0–100.
- Changing display/CNR percentiles affects adjusted CNR. **Set lower limit to 0 · display only** changes the display only.
- **Horizontal flip / Vertical flip** change display orientation, not raw values. Line endpoints move with the image while S/E lettering remains readable.
- For **Select line start / end**, choose Horizontal or Vertical, then click the start and end to inspect the line profile. Distance is in pixels.
- **Download current image · PNG** saves the current image and its information/parameters. A complete line profile is included when present.

## 9. Timelapse (Section 9, optional)

Select the stage, wavenumber, pattern range, and frame rate, then build and inspect the preview. Use **Horizontal flip** and **Vertical flip** independently or together. Changes apply immediately to playback and the next MP4 export. Section 8 has its own orientation settings. Use **Skip Timelapse** if no video is needed.

One colorbar range applies to the entire video. At default percentiles, limits use the global minimum and maximum across **all included patterns at the selected wavenumber and stage**. Changing stage or wavenumber establishes a new range; before/after-baseline stages are not mixed. Percentile limits also use the included video data.

Video timing depends on source-file timestamps, which copying can change; check against your acquisition records. MP4 export requires FFmpeg; see the [installation guide](INSTALLATION.md). Download videos separately: they are not automatically included in the processing ZIP.

## 10. Export and retain raw data (Section 10)

Enter a ZIP filename and open the export-content options. **Required reproduction settings and selections always remain included.** Raw arrays, stage CSVs, auxiliary arrays, and result tables are selectable.

| Export choice | Contents and purpose |
| --- | --- |
| Lightweight reproducible settings (default) | Required processing settings, selections, verification information, and default summary tables; no embedded full raw arrays or large stage image matrices |
| Complete reproducible project | Raw input arrays and all optional outputs, suitable for archiving without the original input directory; potentially large |
| Custom export | Select raw arrays, stage CSVs, auxiliary arrays, and tables; required items cannot be deselected |

Cellpose-assisted projects preserve the exact final reference coordinates and method settings. Reproduction uses those coordinates. Intermediate contours remain in memory during the original session. Applying settings to new data runs a new segmentation. With **Robust automatic**, the optional threshold-based geometry has its own [mask files](README_PROCESSING.md#robust-automatic-and-shared-intensity-checks).

Stage CSV names start with `[1]_` through `[6]_` in processing order (raw, reflectance, Fourier, flat-field, absorbance, baseline). Auxiliary files share their stage number; skipped stages leave gaps. The combined spectrum table is `spectrum/[1]_full_spectrum.csv`. Stage CSVs contain numeric matrices. Download PNGs using the corresponding image button. Line profiles, videos, and complete display state are not automatically restored from the project.

**Keep matching original data with a lightweight ZIP: the ZIP alone is insufficient for later recalculation.** Projects containing raw inputs can reproduce selected patterns/bands using those embedded inputs. Retain raw data, the project ZIP, software version, and any needed PNG/MP4 files. Confirm downloads finish before exiting.

## 11. Reopen a project or apply its settings to new data

Choose a project ZIP under **Import processing ZIP** in Section 1, or under **Add a dataset** in the multi-folder workspace.

### Reproduce the original analysis

1. Select **Reproduce original processing**.
2. If the project includes raw inputs, select **Raw images inside the ZIP**.
3. For a lightweight project, select **Choose local raw data folder** or **Choose raw CSV files · one pattern** and provide matching originals.
4. Start import/reproduction and wait while Sections 2–8 are recalculated using the saved parameters and ROIs.
5. Inspect the verification report rather than relying on the appearance of an image.

Raw inputs are checked for pattern, wavenumber, dimensions, and numeric fingerprint. Substituting different data is not reproduction. **exact** means an exact match; **within_tolerance** means agreement within the recorded tolerance; **mismatch** means disagreement; **unverified** means verification was incomplete. Inspect the report and environment differences for the latter two outcomes.

Project import limits are **1 GiB compressed / 4 GiB expanded**. Selecting external raw data does not bypass the ZIP upload limit for an older large project. If the original session remains available, export a new lightweight project. Legacy result-only ZIPs without reproduction metadata cannot restore the full processing workflow.

### Apply saved parameters to another dataset

Select **Apply saved settings to new raw data** and provide a new folder or CSV inputs. This reuses band mappings and processing parameters, without reusing old crops, spatial ROIs, selected pixels, or results for a new sample. New data must contain the required bands. After import, start at Section 3 to review normalization, choose new regions, and process through CNR.

## 12. Compare multiple folders

Enable **Compare multiple folders in dataset tabs** in Section 1. In the workspace, use **Add a dataset** to import each dataset. Complete the required processing and CNR in each tab.

Double-click a tab name to rename it. Its **×** button removes that dataset from the current session after confirmation; it does not delete original disk files. The tab's `n/10` indicates its current Section, not necessarily its highest completed processing step.

### Default parameter sharing

| Section | Shared settings | Default |
| --- | --- | --- |
| 2 | Center/reference wavenumbers and baseline configuration | Off |
| 3 | Gold normalization parameters | On |
| 5 | Fourier / flat-field parameters | Off |
| 6 | Reference method, model settings, polarity, margin and pixel limits. Selection bands and ROIs stay local. | On |

Sharing switches apply across the workspace; spatial ROIs remain independent. Disable the corresponding switch when folders need different settings. Re-enabling sharing uses the first folder that completed that Section and may require recalculation in other folders.

### Final comparison

1. Calculate CNR in each tab, then open **Final comparison**.
2. Select the shared **Image stage**.
3. **Wavenumber selection** defaults to **Choose wavenumber per folder**. Choose each folder's band and pattern on its card. Alternatively, use the common-wavenumber mode.
4. Click **Refresh comparison**.
5. Colorbars are independent by default. For a common scale, enable **Use the same colorbar limits across folders · current stage only**. Automatic limits use the current compared images' minimum and maximum. Enter manual limits if needed, or select **Use selected images’ min / max** to restore automatic limits.
6. Use display flips, each folder's line profile, and PNG downloads as needed. **Export all datasets** creates a multi-dataset project, with lightweight contents by default.

Shared limits apply only to the currently selected stage and images. They do not include other stages or change CNR.

### If comparison images do not appear

Read **Why comparison is blocked**. It identifies the folders and Sections with conflicting enabled sharing settings, displays the relevant parameters, and provides **Open Section** buttons. If differences are intentional, turn off the corresponding sharing switch. Otherwise, unify the settings and recompute affected steps. Incomplete or outdated CNR results must also be resolved.

If there is no common wavenumber, use per-folder selection. A center with baseline correction disabled has no after-baseline image; choose **Absorbance before baseline** or a center with completed baseline correction.

Import multi-dataset ZIPs through the workspace. When folders require different external raw-data directories, extract the outer ZIP and import each dataset's inner project ZIP separately, selecting its matching raw directory. Imports do not restore every display setting, sharing switch, line profile, or video; review these again.

## 13. Before ending an analysis

- Confirm the detected patterns, bands, centers, and baseline settings match the experiment.
- Inspect gold, on-MS, analyte-free, and CNR selections.
- Recalculate after upstream changes and check CNR validity and background statistics.
- Know which stage, band, and independent/shared color scale you are comparing.
- Confirm the ZIP download completed, matching raw data is retained for lightweight projects, and needed PNG/MP4 files are saved separately.

For setup or launch errors, see the [installation guide](INSTALLATION.md). For algorithms and exported-file details, see the [Processing reference](README_PROCESSING.md).


### Include the full spectrum in the final ZIP

In Section 10, use **Section 1 · Full spectrum** to include its parameters and
verification results, include all measured raw bands, or omit it. The lightweight
preset saves parameters; the complete preset includes the raw spectrum inputs.
Calculate Section 1 first: export keeps the last successfully calculated spectrum
and valid filter settings for each dataset. Uncalculated ROI edits are not saved.
For parameters-only reproduction, select the original folder or all measured
spectral CSVs in the project import controls. The importer checks input identities,
recomputes the spectrum, and restores its two ROIs and Fourier/SG settings.

Export before closing the UI. Closing the last tab normally stops the CLI server after 10 seconds. Ctrl+C stops the server and the page attempts to close; if the browser blocks closure, it displays a stopped-server message.
