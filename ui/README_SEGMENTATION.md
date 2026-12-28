# QCL Segmentation Workbench

Use this standalone local app to segment a grayscale time-lapse TIFF with
Cellpose-SAM, inspect changes across frames and export corrected label images.
Each frame has its own cell IDs. The same number in two frames can refer to
different cells. The workbench does not run TrackMate or infer cell lineages.

## Choosing the input for tracking

The [Section 6 reference workflow](README_PROCESSING.md#section-6-reference-selection-and-temporal-checks)
uses the same model environment to find regions suitable for R₀. It excludes
cells detected in either selected band. Its saved cyan reference mask marks
background pixels and cannot serve as instance labels.

For downstream single-cell analysis, enable baseline correction for the desired
center, complete Section 7, and prepare a grayscale time series from the
baseline-corrected absorbance arrays. Keep a single wavenumber, consistent
dimensions, acquisition orientation and chronological pattern order. Include
the corrected stage CSVs in Section 10 if preparing the stack from a project.
Use numerical pixel values so that display contrast, colorbars and video flips
do not enter segmentation. Keep a record of each frame's source pattern.

Segment this stack independently below. Editing labels here leaves the saved
Section 6 reference and absorbance unchanged. To change R₀, return to the
Processing Workbench and recalculate the dependent stages.

**Already have masks?** Load the original grayscale stack, then choose
**Import existing mask TIFF**. Go straight to [Temporal consistency](#03-temporal-consistency).
Running Cellpose again can replace your imported labels.

## Install and launch

Use Python 3.12 from the repository root. The separate environment keeps
the model dependencies independent of the [Processing Workbench](README_PROCESSING.md).

**macOS or Linux**

```sh
python3.12 -m venv .venv-tracking
.venv-tracking/bin/python -m pip install -e '.[tracking]'
.venv-tracking/bin/python ui/app_tracking.py
```

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv-tracking
.\.venv-tracking\Scripts\python.exe -m pip install -e ".[tracking]"
.\.venv-tracking\Scripts\python.exe ui\app_tracking.py
```

For Section 6 alone, the first two commands for your system are enough.
For subsequent standalone launches, run just the last command. Open
<http://127.0.0.1:8771/> if the browser does not open. The first model
run may download weights. Images and masks stay on the local computer.

**Export before reloading or replacing a stack.** One server holds one
dataset in memory. A new tab cannot resume an old tab's editing session.
Starting the same version again on the same port reuses that server.
After updating the code, save your results, stop the original server with
Ctrl+C and launch again. To keep the old session alive, append `--port 0`
and use the new address printed in the terminal.

## 01 Import stack

Choose a single-series grayscale TIFF with one 2D image per time point.
The app preserves file order. Each input must fit within 2 GiB both on
disk and decoded. Allow additional RAM for masks, previews and edit history.

| Input | What to check |
| --- | --- |
| TYX or ordinary grayscale pages | T is time, Y is height and X is width. Confirm the displayed frame count and dimensions. |
| ZYX | Confirm reinterpretation only when pages are successive times at the same depth. This leaves the pixels and source file unchanged. |
| RGB, multiple channels or combined Z and T | First export a single channel and one consistent depth as a time series. |
| Optional label TIFF | Match the image stack's frame count, dimensions, order and alignment. Use nonnegative integer labels with background 0 and a different positive ID for each cell within a frame. |

A binary image with every cell labeled 1 counts as one object. Verify alignment
in **Outline** view at the beginning, middle and end of the recording. Matching
array dimensions alone cannot establish alignment.

## 02 Segment and inspect

1. Choose **Cellpose-SAM v2** or **Cellpose-SAM original**. Start with **Auto**
   for the device. Try **CPU** if accelerator inference fails.
2. Use **Run current frame** on representative frames, including touching
   cells, dim cells and periods of rapid change. Compare **Original**,
   **Outline** and **Masks**. The display uses per-frame 1st–99th percentile
   contrast stretching with a fallback to the full range.
3. Once satisfied, choose **Run all frames**. Keep the tab open. **Stop after
   this frame** keeps completed frames. Full-stack export and temporal QC
   require masks for every frame.

Cellpose processes a floating-point copy of each frame independently with
normalization enabled. It receives no neighboring frames. Temporal QC runs
after inference and can also operate on imported masks.

| Control | Initial value | Interpretation |
| --- | ---: | --- |
| Diameter (px) | 0 | Keep native scale. A positive value specifies the approximate cell diameter in pixels for model rescaling. |
| Flow threshold | 0.4 | Higher positive values tolerate larger flow errors. Inspect irregular masks after a change. |
| Cell probability | 0 | Lower values can include weaker signals and additional background. |
| Min. area (px²) | 15 | Remove small predicted masks. Check small cells before increasing it. |
| Invert input | Off | Reverse input contrast for dark cells on a bright background. |

Changing model settings clears previous masks on the next successful run,
even when running a single frame. Rerunning with unchanged settings replaces
the selected predictions and their edit history. Export a backup first.

## 03 Temporal consistency

Start with **Review before applying** and select **Run temporal QC**.
The scan flags decreases in local cell count when the combined mask area
remains approximately stable. Counts may increase. A count change is a
reason to inspect the images, not proof of division, rounding or cell loss.

### Worked example

Suppose frames 185–189 contain the same pair of cells with local counts
**2 → 2 → 1 → 2 → 2**. In frame 187 one outline encloses both cells.
If the reference median is 1,000 px² and the current mask covers 950 px²,
the change is −5%. That falls within the default 20% allowance.

1. Select **F187 · Possible merge** in **Local changes**. Use **Inspect
   selected event** if the first row is already selected.
2. Inspect the amber box in frames 186, 187 and 188. The comparison shows
   immediate neighbors even when the scan window is wider.
3. Choose **Preview split**. Compare both proposed boundaries and areas with
   the neighboring cells. Use **Apply edit** to accept or **Cancel** to
   discard. Try **Two seeds** if the automatic centers are misplaced.
4. Rerun QC after edits. Nearby suggestions marked **Rescan** depend on
   masks that have changed. For a persistent merge the first drop may be
   the only flagged frame until you correct it and scan again.

### How the scan works

For each current mask, the app expands its bounding box by the search
margin. A reference cell qualifies when its center lies in that box and
enough of its own pixels overlap the current mask. For example, 150 shared
pixels out of a 500-pixel reference cell give 30% overlap. A larger search
margin cannot compensate for zero overlap.

The immediately preceding frame must supply multiple matching cells for a
split suggestion. The preceding count must persist for the configured number
of frames. For reference frames with this same count, the app sums the areas
of the matched cells in each frame and takes the median across the window.

```text
area change (%) = 100 × (current area − reference median) / reference median
```

| Control | Default | Effect |
| --- | ---: | --- |
| Window (± frames) | 2 | Search up to two frames on each side. A value of 4 examines up to eight neighbors. |
| Search margin (px) | 10 | Expand the current box on every side for the center test. |
| Max area decrease (%) | 20 | Larger losses stay review-only. Lower this to suggest fewer splits. |
| Min overlap (%) | 30 | Minimum fraction of each reference cell inside the current mask. |
| Persistence (frames) | 2 | Require consecutive preceding counts to agree. For increases, check persistence starting at the increase. Cannot exceed the window. |

**Exclude image boundary events** skips edge cases by default. Disable it
to investigate a cell touching the border. The **Show increases** and
**Show possible missing cells** checkboxes control which additional events
appear. **Suggest watershed splits** enables proposals for connected masks
with evidence for two or three cells.

| Event | What to inspect |
| --- | --- |
| Possible merge / Count decrease | The prior count returns in the next frame / does not immediately return. Check for a missing boundary. |
| Area loss / Uncertain decrease | The area dropped beyond the allowance / preceding counts were insufficiently stable. Inspect manually. |
| Possible division / Count increase | The increase persisted / persistence was unconfirmed. Neither triggers an automatic merge. |
| Possible gap / Lost overlap | Spatial correspondence disappeared and returned within the window / did not return. The percentage here measures foreground lost within the previous footprint. Check movement and drift. |

### How a split is proposed

The app uses the previous cell centers. If the original count returns in the
next frame, it pairs centers by position and averages the paired coordinates.
It places each seed on the nearest pixel inside the current mask. Watershed
uses distance from the mask boundary and local image gradients to divide
only that mask. This preserves its total foreground area.

**Apply strict two-cell matches** can change masks in bulk. It requires a
consistent pair throughout the window, at least two frames on each side,
no edge contact and at most 10% absolute area change. Each proposed half
must cover at least 15% of the mask and five pixels. Each must match a
distinct cell in both immediate neighbors with intersection over union of
at least 0.5. Frames with active edits are protected. **Undo** reverses the
automatic batch for the current frame. Review the results before analysis.

## 04 Correct masks

Enter a frame number or use the slider. Enable **Compare adjacent frames**
for synchronized views. Scroll or use + and − to zoom. Drag in **Pan** mode
or Shift-drag while editing. **Fit** restores the full view. Only the center
frame is editable.

| Tool | Gesture |
| --- | --- |
| Split | Draw a line across one mask, starting and ending outside it. Cut pixels are assigned to the nearest half. |
| Watershed | Click a merged mask. The app estimates two centers from peaks in the distance to the boundary. |
| Two seeds | Click two distinct centers inside the same mask to guide watershed. |
| Merge | Click two different masks. Both regions receive the first label. |
| Delete | Click inside a mask to remove its entire label. |
| Draw | Trace a new cell on empty background. Release to close the polygon. Existing masks cannot overlap it. |

Review the preview before choosing **Apply edit** or **Cancel**.
**Undo** and **Redo** retain up to 30 steps per frame. **Reset frame**
restores the last imported or predicted labels for that frame.

## 05 Export masks

| Download | Contents |
| --- | --- |
| Current TIFF | Current frame with applied edits |
| Stack TIFF | Full sequence with applied edits, in input order |
| Original stack TIFF | Labels before editing, from the latest import or model run |

Exports contain integer labels at the original resolution, with 16 or 32 bits
according to the maximum label. The TIFF metadata records the first frame,
available settings and edited frame numbers. It does not store the undo
history. To resume, load the original intensity stack and the saved
**Stack TIFF**. The imported labels become the new editing baseline.

## Implementation and verification

- [Local server and Cellpose inference](app_tracking.py)
- [Temporal matching and event classification](temporal.py)
- [Mask editing and history](mask_editor.py)
- [Browser interface](static_tracking/index.html) and [interaction logic](static_tracking/app.js)
- [Regression tests](../tests/test_app_tracking.py)

With the segmentation environment active, install the development extras
and run the focused tests from the repository root.

```sh
python -m pip install -e ".[tracking,dev]"
python -m pytest -q tests/test_app_tracking.py
```
