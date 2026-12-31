# QCL Segmentation Workbench

Open **Cell segmentation** from the Processing Workbench sidebar, Section 1
or Section 8. It uses the same [Cellpose environment](INSTALLATION.md#cellpose-setup)
as Section 6. The standalone TIFF editor is also available. Both editors
assign local labels independently in each frame. **Ground Truth** adds
provisional cross-frame IDs and human-reviewed lineage records.

## Choose the source

- **Current processing** becomes available after the Section 4 crop. Choose
  any committed stage and a single available wavenumber. CNR is optional.
  The editor prefers baseline-corrected absorbance when available.
- **Processing ZIP** validates a single project archive up to 1 GiB. It lists
  stages with a numeric CSV for every selected pattern at that band. To make
  a compact ZIP for this purpose, select **After baseline** under **Optional
  stage images · CSV** in Section 10. For comparison bundles choose an inner
  `results.zip`.

If the ZIP lacks raw images, click **Choose raw image folder**. Select the
original experiment directory or its **stacks** subfolder containing
`pattern*/lineScan_*_0invcm.csv`. The editor checks pattern, band, dimensions
and numeric fingerprints, then uses the saved crop for each pattern. A
different experiment with the same filenames will fail verification. You can
retry without re-uploading the ZIP. The editor ignores source paths recorded
in the archive. The folder can contain cells throughout the experiment.

If the ZIP contains processed images you can also choose **Use processed
images only**. A settings-only ZIP requires the matching originals to
reconstruct the stages. Processing sessions and segmentation snapshots are
independent. Linking a folder does not replace existing masks. **Load images**
starts a new snapshot.

Click **Load images**. The editor copies the numeric crop to a float32 stack
in frame order, with no movie flips, colormap or display contrast. Each image
must have the same shape and finite values. Frame 1 denotes the first selected
pattern. The preview shows its original pattern name. Changing source selectors
takes effect only after loading. **Back to processing** keeps the editor open
in memory. If upstream processing changes, export any edits before reloading.

### Static artefacts in the Processing Workbench

**Load images** automatically checks sequences of at least 12 frames. The
editor searches for compact bright and dark spots in the temporal median of
local contrast (Gaussian σ 0.8 and 2.5 px). The signed response must exceed
one quarter of its median magnitude in at least 84% of frames and 70% of
each third of the sequence. It also checks size, strength and variability.
Detection uses raw intensity when available and the selected stage otherwise.
The selected stage also contributes local peaks. Each wavenumber counts once,
regardless of the number of stages. With three or more bands, automatic
correction requires support within 3 px in at least two other bands. With
two available bands, both must agree. With one, the check requires stronger
peaks and at least 95% persistence. Polarity can differ between bands.
The selected image stage and wavenumber remain the primary input to Cellpose.

When only one of several auxiliary bands agrees, review the location once
in **Static artefacts → Uncertain locations**. Use **Inspect** to center
the blue box, then **Confirm defect** or **Keep signal** before segmentation.
On **Segment all**, an unchanged automatic map is checked again using exposed
background in the selected stage. This requires at least 12 unobstructed
frames spanning half the series. Stable, high-contrast locations can be added.
Frames with a small predicted object mostly inside a newly confirmed area
are segmented again. Imported and manually edited masks are protected.

Expand **Static artefacts → Show map** to inspect the orange regions. A
region represents affected QCL pixels. The image cannot establish how many
individual antennas are missing. Before segmentation or mask import, use
**Edit map on image** to add or remove regions, **Restore auto** to start over,
or uncheck correction. **Map TIFF** saves the binary image for **Import map**
on the same crop and alignment. Check the overlay after importing. Save any
existing masks before reloading the images to change the map.

The editor estimates the fixed offset at each marked pixel from its median
difference over time from the surrounding unmarked pixels. **Corrected input**
shows the copy used for segmentation and review. Variable signal is retained.
The original images, processing data and imported masks remain unchanged.
Small residual peaks inside the map or its 2 px review margin require
evidence of local contraction, a transient contrast change and subsequent
area recovery. The margin itself is never corrected or excluded. The
**Near-field signal** view and TIFF exclude enabled map pixels from both
background estimation and the output. Footprint masks can span them.

## Enhanced QCL

Choose **Baseline-corrected absorbance → 1555 → Load images**. **Enhanced
QCL** is available for primary stacks up to 256 MiB. **Test this frame**
checks the primary prediction. **Segment all** runs the primary model,
refines static defects, compares the available inputs, checks the time
series and runs Segmentation QC. Turn off extra passes in **Segment → Advanced
settings** or choose **Primary only**. **Segmentation QC → Advanced settings**
controls the separate 1555/1658 check and the slower TTA passes.

For a partly reviewed segmentation ZIP, use **Open segmentation ZIP**.
If comparison inputs are missing, use **Link processing ZIP** and, when
prompted, **Link raw folder**. Original arrays must match saved
fingerprints. The app can reconstruct missing absorbance by replaying the
recipe separately. Unavailable checks are skipped. Click **Check masks**,
then **Run QC**, then **Save ZIP**. This keeps edited masks intact.
**Segment all** starts a new model run and can replace edits. New ZIPs
retain comparison images and active predictions for reuse.

* **1555 − 1502** subtracts aligned pre-baseline absorbance images. **90/10**
  weights baseline-corrected 1555 and 1658 after scaling each frame to its
  1st–99th percentile range. Each band receives its own static correction.
  Spectral measurements keep the original values and band identities.
* Use **B** to inspect the predictions. **Segmentation confidence** shows
  the minimum best-match IoU of each current mask across available inputs.
  Green is at least 0.85, amber is 0.70 to below 0.85, red is below 0.70
  and purple indicates a missing match. **Segmentation disagreement** dims
  high-agreement cells. Model predictions can share errors.
* Segmentation QC records both IoUs, the largest relative area difference and
  the minimum symmetric fraction of rim pixels within one pixel of the
  corresponding rim. Agreement below 0.85, boundary stability below 0.70
  or an area difference above 30% flags spread cells. Manual revisions
  are protected from duplicate disagreement suggestions.
* **Missing cell candidates** are review-only proposals from 1555 − 1502.
  Interior candidates must be at least 90% unoccupied, retain a connected
  region larger than 80 pixels and have at most 10% fixed-defect overlap on
  the remaining pixels. A primary mask with IoU of at least 0.30 must
  exist within two frames on each side. **Enter** accepts the preview,
  **K** keeps the current result and **S** skips the event.
* **Smart priority** ranks manual flags, missing cell candidates, division
  and merge risks first. Boundary-only regions and small signals are generally
  lower priority. Mixed regions stay visible. Choose **Low confidence first**
  or **Frame order** to change the order. Both comparison predictions
  must agree to raise a new structural merge or split warning.
* **Nuclear candidates · experimental** marks internal dark spots supported
  by both bands away from static defects. Nuclear identity is uncertain.
  This optional view never changes QC scores or masks.

## Segment, review and export

1. Click **Test this frame** on a representative image, then **Segment all**.
   The app checks a completed stack automatically. Zero detected cells is
   a valid result. The analysis does not change Section 6 reference pixels.
2. To reuse masks, reopen **Image source → Import existing masks**, choose
   the matching footprint TIFF and click **Check masks**. With incomplete
   stacks only unlabelled peaks in the segmented frames can be checked.
3. In **Review**, choose **Needs review → Start review**. Review opens
   a focused viewer. Use **Exit review** to return to the full panel.
   Press **F** and click an outline to mark a region for **Flagged by me**.
   The flag and location persist through Check masks and project recovery.
   The dropdown above
   the filmstrip lists related findings. Each keeps its own frame and decision.
   The three queues are **Suggested edits**, **Continuity** and **Count observations**.
   **Gallery** shows nine events per page. Select a tile for full inspection.
4. Use the filmstrip to inspect contraction and recovery. Click a thumbnail
   or press **Space** for a local loop. Zoom and pan are linked. **B** cycles
   available bands. A reference view displays the primary mask over the
   auxiliary image. Acquisition times can differ between bands.
5. In Outline view with comparison enabled, inspect the image, current mask
   and proposed mask. Orange shows proposed outlines, blue added pixels,
   red removed pixels. **Enter** accepts the displayed edit. **K** keeps
   the current finding. **Keep remaining** asks before keeping other pending
   non-division findings in this group. **S** skips pending findings until
   you select **Skipped**. Use **Kept → Reopen finding** to reconsider.
6. For a possible division, choose **1 → 2**, **1 → 3**, **Other**,
   **No division** or **Uncertain**, then **Record**. The observation and its
   candidate mask IDs are stored separately from changes to the outlines.
   **Check masks** refreshes affected findings while carrying over matching
   unchanged decisions. **Recheck** flags regions affected by edits or undo.
7. Choose **Applied edits** and compare **Before edits** with **Outline**.
   **Undo** reverses a batch in the current frame. **Review CSV** includes
   event group, status, position, follow-up, division decisions and local IDs.
   Choose **Footprints** or **Near-field signal**, then **Download TIFF**.

Press **?** for shortcuts. Use **←/→** for frames, **↑/↓** for events,
**H** for outlines, **E** for manual tools, **A** for Add peak, **D** for
Split, **M** for Merge, **Delete** for the delete tool and **Esc** to cancel.
Undo uses **⌘Z** on Mac or **Ctrl+Z** on Windows, with Shift for redo.
Select **Review every edit** in **Review settings** to turn off automatic edits.

## Propagate a correction with SAM 3.1

Start a new analysis from **Current processing** or **Processing ZIP** and run
**Segment all**. A new stack starts with empty masks, locks and review history.
If you already have a fresh segmentation ZIP, open it and use **Check masks**
to generate findings. No previous manual review is required.

1. Check the source outline. For one cell with two separated footprints, use
   **M** to merge them and accept the edit. The gap remains background.
2. Press **P** or choose **Manual corrections → Propagate**. Click inside the
   cell. **Lock mask** protects its label in this frame. Use the same tool to
   unlock it before changing the outline or re-segmenting the frame.
3. Select earlier frames, later frames or both. The default is two frames in
   each direction, with a maximum of five. Choose **Preview · SAM 3.1**.
4. Compare current and proposed orange outlines against the green neighbors.
   Check only the frames you want to change. **Apply selected & lock source**
   records one undoable edit per chosen frame and protects the source. **Close**
   discards a preview. A separate lock change takes effect immediately.
5. Undo on the affected frames individually. Recheck findings and rerun QC
   after editing. **Save ZIP** includes locks and edit history. Pending
   proposals stay out of the ZIP.

The local MLX worker uses a single mask prompt and starts each direction
independently. With both aligned bands it blends 75% 1555 and 25% 1658 after
per-frame scaling. Otherwise it uses the primary image. This input is separate
from the Enhanced QCL comparison. A missing match, abrupt contraction, competing
regions, weak contrast or a protected edit can stop proposals in one direction.
These checks are heuristics. Check dim cells and possible divisions manually.
Labels remain frame-local and the operation creates no tracking IDs.

The worker expects the local Apple Silicon installation under
`~/Library/Application Support/QCL-Image-Analysis/sam31-mlx` with
`env/bin/python`, `mlx-cv 0.0.4` and the local `model/` weights. It uses
private MLX video-session methods to preserve the exact prompt in memory.
Retest this step when changing the MLX package. Cellpose segmentation and
manual edits can run independently of this optional worker.

## Ground Truth annotation

1. Complete the segmentation or open a segmentation ZIP. Save a copy of the
   automatic result. Open **Ground Truth** in the top bar. Existing masks and
   edits stay in the project. Use a fresh stack for an independent analysis.
2. Inspect F1 in the full field. Click a cell or select its number in the list.
   Before building trajectories, **Play** or **Space** loops the image stack.
   Browse with the slider or arrow keys. Other frames are read-only references
   without assigned cell IDs. Click **Back to F1** to resume editing.
   Use the usual correction tools. Annotate only the visible near-field footprint.
   Merge disconnected regions belonging to the same cell. Press **U** for
   uncertainty or **X** for an unresolvable observation, optionally adding a
   reason. **Confirm F1 & build trajectories** accepts the remaining F1 masks.
3. Review by cell with **↑ ↓**. Choose **Family first** for adjacent parent
   and daughter tracks or **Initial cells first**. Boundary tracks have lower
   priority. **Follow cell** follows centroids, including the nearest observation
   through gaps. Use **Full field** for missing cells. **Space** loops the current
   track. **← →** move one frame. The graph and gallery are clickable.
4. **C** confirms the selected observation. **Confirm cell & next** accepts
   remaining unmarked observations on this track. Explicit uncertainty and
   rechecks survive bulk confirmation. Editing confirmed masks asks permission
   and reopens only affected observations and field checks. Use **Undo** on
   individual frames for mask edits. Identity and lineage changes have their
   own tools. Save a ZIP before major changes to the graph.
   After watching a full track, **Confirm entire trajectory…** shows how many
   frames will change. Choose all including rechecks, unreviewed only, or an
   inclusive frame range with optional rechecks. Confirming applies only to
   visible masks of the selected ID. Gaps, mask-free observations, Uncertain
   and Unresolvable labels stay unchanged. The selection stays on this cell.
   Use **↓** for the next cell. Save the editable project with **Save ZIP**.
5. Under **Identity & division**, select the target cell first. **Assign ID**
   changes one frame and gives a displaced mask a separate ID. **Swap from here**
   exchanges suffixes. **Break here** creates a separate suffix. **Reconnect**
   joins a later track at its first frame. **Mark invisible** stores a clicked
   position without a mask. Resolve a removed mask by marking it invisible,
   assigning a replacement or removing the event. For **Mark division**, keep
   the parent selected, navigate to the first daughter frame and click each
   daughter. **Unlink division** keeps the separate IDs.
6. For a misplaced shared boundary, press **R** and click 2–4 current masks.
   Compare both references, each raw SAM estimate and the joint proposal.
   Each color should identify the same cell in both references. Only the union
   of the selected footprints can be redistributed. Fix wrong IDs first.
   Use **Split** for a single merged mask. **P** still propagates one correction.
7. Open **Coverage & export**. Resolve flagged observations, inspect gaps,
   then visit every unchecked full field for detections missing from all
   tracks. Use **Draw** for a missed footprint. Confirm the field when checked.
   **Save ZIP** records the editable graph, annotation log, source images,
   available aligned reference stages, original and current masks and review.
   Keep the processing ZIP and external raw folder for reproducibility.
   Supplemental arrays use a 700 MiB budget. The project limit is 1 GiB.
8. The separate **Segmentation ZIP** and **Tracking ZIP** are analysis exports.
   Each includes all labels, a confirmed-only stack and per-observation flags.
   Local mask IDs and cross-frame cell IDs have separate columns. Filter
   `interior_reference` to omit tracks touching the image edge. Inspect
   unreviewed areas and incomplete fields before treating zeros as background.
   Frame numbers in CSV start at 1. Internal JSON indices start at 0.

The initial assignment uses one-to-one matching with overlap, centroid
distance, shape, area and available 1555/1658 intensities. Weak assignments
and disagreement between forward and reverse choices are flagged. It can
bridge up to six missing observations without generating masks. Scores
are heuristics. Check track fragments, neighboring cells and divisions by
eye. A single field cannot establish accuracy on independent experiments.

## Orientation and playback

**Flip H** mirrors left and right. **Flip V** mirrors top and bottom.
Both apply to the full stack, reference bands, previews, event strips,
galleries and overlays. Pan, zoom, clicks and manual edits still refer
to the original acquisition pixels. The two switches can be combined.
Use **Play** or **Space** for the whole stack. During focused review,
playback loops over the event.

**Export images & masks → Frame PNG** saves the full current image with
the chosen overlay and orientation. **Stack MP4** renders all frames in
order at the displayed speed using FFmpeg. The PNG and video omit
interface elements, event boxes and zoom. MP4 pads odd dimensions to
even sizes and uses lossy compression. Use the original arrays for
quantitative comparisons. **Match view flips for TIFF** creates an
oriented copy of the requested mask TIFF. Leave it off for masks that
will be imported back into this project. CSV and ZIP retain original
coordinates. Project ZIPs remember the display flips separately.

## Segmentation QC in the Processing Workbench

Use **Segmentation QC → Run QC** with a complete mask stack. **Outline**
is the normal view. Click **Show QC** to inspect the overlay. Rerun QC
after mask edits, division decisions or a new temporal scan. QC preserves
all masks, including low-quality and edge-touching cells.

- **Segmentation quality** shows reliable outlines in green, uncertain
  outlines in amber, low quality in red and edited outlines in blue.
  A manual edit can still carry a warning. Purple marks only the pixels
  of a mask on the outermost rows or columns.
- **Input agreement**, **Field of view** and **Spectral quality** are
  separate overlays. The measurement band changes the spectral overlay.
  Click a cell for its area, edge distance and available 1555 / 1658 means.
  Expand **Detailed metrics** or **Spectral measurements** for more values.
  **Edit mask** opens manual tools and **Flag for review** queues the area.
- **QC CSV** includes every mask with its frame, local ID, flags, metrics
  and measurements. The UI no longer writes a final selected column.
  Visibility describes one frame. Tracking and final selection come later.
- **Prepare for tracking** exports a reopenable segmentation ZIP once
  every frame has masks. A prompt reports unresolved events, including
  skipped and stale findings. The ZIP keeps all regions and review decisions
  and records the handoff in review/events.json. This step does not assign
  track IDs or link lineages.

- Use **Advanced settings → Link processing ZIP** to add processed bands
  to an older project. The selected stage, pattern order and primary pixels
  must match. Only 1555 and 1658 cm⁻¹ can contribute to mask agreement.
  The static defect check can still use all available raw bands. The linked
  1085 and 1740 images contribute measurements only.

### Interpreting the initial rules

These are provisional rules for review. The labels are not calibrated
probabilities. Adjacent-frame evidence takes the higher of the two best
overlaps, and the smaller available absolute fractional area change.
Boundary support measures the fraction of valid edge pixels with gradient
above the clear-background median plus three robust standard deviations.
Boundary support and temporal or cross-band IoU below 0.70 are flagged,
with severe conflicts below 0.40. The area-change flag starts above 30%.
Area and overlap warnings are relaxed during contraction and division
events. An unflagged spread state is an assumption. Recorded divisions
requiring recheck are marked separately. Empty event regions retain
missing status without a fabricated mask or zero-valued measurement.

The optional stability check uses horizontal and vertical flips plus three
quarter-turn rotations. It scores only initially uncertain, non-border,
unedited spread candidates, using median IoU after reversing all five
transforms. A frame with any such candidate needs five full-image model
passes. The review and severe thresholds are 0.85 and 0.60. Low quality
requires multiple severe conflicts including disconnected labels or poor
stability. Edited instances are flagged again for disconnected labels or
multiple severe conflicts. **Keep** and a division decision apply to the
finding, without certifying an entire instance.

A mask touching the crop edge is flagged **Border**. At the default
3 px safety distance, masks 1–2 px from the edge are marked **Near**.
Static defects are excluded from pixel statistics. The default measurement
review flags are over 10% defective area, fewer than five valid pixels or
missing background noise estimates. Local background is sampled within
seven pixels of the footprint with a one-pixel guard around all cells and
at least 20 clear pixels. CNR is signed and low absorbance alone does not
exclude a measurement.

Effective area uses only 1555 cm⁻¹ pixels above the frame's robust background
threshold (default 3 σ). If unavailable it stays blank. The same effective
region is sampled across measurement bands. Full-footprint sums cover
valid pixels only, with no correction for missing area. The mean 1555/1658
ratio uses common valid footprint pixels and requires both measurements
to pass, denominator magnitude above three noise units and absolute
denominator CNR of at least three. Consider acquisition time differences
and possible motion before interpreting ratios or band disagreement.

## Save and resume

Use **Save ZIP** in the top bar and reopen with **Image source →
Open segmentation ZIP**. A segmentation ZIP is independent of the processing
project. It includes the input time series, available processed reference,
static map, model and review settings, initial and current masks, regional
edit examples, undo history, division decisions and review progress.
Use projects up to 1 GiB compressed and 2 GiB expanded. The original raw
folder stays separate. If the selected segmentation input was raw, its
cropped pixels are included. For processed inputs with saved fingerprints,
**Link raw folder** verifies the selected band's originals and adds a raw
view for this session.

Autosave keeps one recovery copy per dataset in this browser on this server
address and port. The top bar reports the latest local save separately from
ZIP export. Wait for **Autosaved here**, then use **Resume autosave**.
The active review event, frame, display orientation and zoom are restored.
Turning autosave off lets you remove the local copy. Browser storage may
be unavailable or evicted. Save a ZIP for portability and before switching datasets.

The ZIP contains numeric NPY arrays and JSON metadata. Under **training_data**
the index lists manual and reviewer-accepted crops with their before/after
labels. Frame indices in JSON start at zero. The displayed frame number
and CSV use one-based numbering. Reconcile any later undo, reset or redo
against final masks before training. Unreviewed pixels and automatically
corrected labels are not human annotations.

## Standalone TIFF workflow

**Already have masks?** Load the original grayscale stack, then choose
**Image source → Import existing masks**. Go straight to [Temporal consistency](#03-temporal-consistency).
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
2. Use **Test this frame** on representative frames, including touching
   cells, dim cells and periods of rapid change. Compare **Image only**,
   **Outline** and **Footprint masks**. The display uses per-frame 1st–99th percentile
   contrast stretching with a fallback to the full range.
3. Once satisfied, choose **Segment all**. Keep the tab open. **Stop after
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

### Event grouping

Nearby count changes with overlapping reference masks, consecutive signals,
and evidence of contraction and recovery can share a review event. Ordinary
groups span at most six frame intervals. Recurring stationary peaks can span
longer windows. A fixed location alone never authorizes automatic deletion.
An event contains at most one division candidate.

### Automatic corrections

For a 1555 cm⁻¹ input, the integrated editor uses the available 1658 cm⁻¹
stack at the same processed stage with matching patterns and dimensions
(1555 for a 1658 input, otherwise 1658, up to 512 MiB per reference stack).
For additional two-part merge candidates, the proposed parts must each match
a distinct mask with IoU ≥ 0.65 on both adjacent frames, ≥ 0.50 two frames
away on both sides, and ≥ 0.80 in the corresponding auxiliary frame.
Area change must be within 10%. This is an additional route to a correction,
independent of existing strict temporal checks. Disable it under Review
advanced settings if the images are misregistered. Imported labels in
near-field review and prior manual edits are protected.

The default **Auto-correct strict matches** checks a frozen copy of the
segmentation. Automatic edits preserve the foreground area. Frames with
existing edit history are protected, including after undo.

- **2 → 1 → 2**. Neighboring centers are paired by distance, averaged and
  projected into the combined mask. Seeded watershed uses image gradients,
  distance from the boundary and a compactness term. A strict split requires
  two distinct matches on both sides, at most 10% area difference from each
  reference pair, no edge contact, and two parts each at least 5 pixels and
  15% of the combined area. Each part must match a different mask in both
  immediate neighbors with intersection over union at least 0.75. A three-frame
  sequence can qualify with one neighbor on each side. Longer windows check
  the rest of the available reference groups too.
- **1 → 2 → 1**. Only touching pieces are considered for a join. Up to two
  frames on each side must support one footprint with intersection over
  union at least 0.9 and area within 10%. A visible seam, an intensity step,
  weak background contrast or recent loss of foreground blocks automatic
  joining. Inspect uncertain joins manually.
- The default matching window is ±2 frames. Adjust the margin, minimum
  overlap and persistence only after inspecting examples. Low confidence
  proposals stay in the review list. Gaps are never automatically filled.

### Observing contraction

A contraction is flagged for a twofold reduction in overlapping area, including
a sequence of smaller decreases with unambiguous overlap. A disappearance with
a small signal inside the prior mask is lower-confidence evidence and is marked
**Unconfirmed small signal**. A gap alone cannot establish contraction.

By default inspect the **six frames after** the change, in acquisition order.
Local recovery requires overlapping masks with combined area at least 70% of
the previous footprint. The largest stable group of 2–4 regions with distinct
spatial matches in two consecutive frames is flagged. One extra frame can
confirm a group first seen on the last follow-up frame. Adjust **Max. regions
after contraction** in **Review settings**. Motion, drift, missed masks
and unrelated neighboring cells can affect these observations.

Select **Events → Possible divisions** to see the contraction and related
**Possible adhesion** suggestions. The editor checks up to two earlier
spreading frames for merged masks, using the later regions to seed a split.
Inspect each suggested split before clicking **Accept**. The local count does not establish parent or daughter identities.

| Observation | Interpretation |
| --- | --- |
| Count increase | More masks are visible. Counts alone cannot establish division. |
| Possible division | Contraction evidence followed by a sustained group and area recovery. |
| Local re-spreading | Local area recovered without a sustained group. |
| No re-spreading observed | The full window elapsed without local recovery. The cause remains unknown. |
| Incomplete follow-up | The series ended before the full window elapsed without a detected return. |

### Small signals and artefacts

Use spatially aligned images. For unmasked peaks the detector subtracts two
Gaussian smooths (σ 0.8 and 5 px). The cutoff is the larger of the background
median plus four robust standard deviations (1.4826 × MAD) and 12% of the
smoothed 1st–99th percentile range. Connected regions above half the peak
contrast are limited to 80 px² by default. A second pass lowers the noise
multiplier to 70% (minimum 2). A weaker peak requires a mask at least three
times its area at that location both before and after within the window.

A peak or small mask recurring within two pixels in at least 80% of clear
frames is a **Possible artefact**. At least six clear frames are required by
default. Large masks obscure the location and are excluded. Reviews use
crop coordinates, so check image registration. Inspect the artefact filter
before removing a stationary signal. No small signal is automatically added
or deleted.

## 04 Correct masks

Enter a frame number or use the slider. Enable **Compare adjacent frames**
for synchronized views. Scroll or use + and − to zoom. Drag in **Pan** mode
or Shift-drag while editing. **Fit** restores the full view. Only the center
frame is editable.

| Tool | Gesture |
| --- | --- |
| Split | Draw a line across one mask, starting and ending outside it. Cut pixels are assigned to the nearest half. |
| Watershed | Click a merged mask. The app estimates two centers from peaks in the distance to the boundary. |
| Two seeds / Three seeds | Click the corresponding number of centers inside the same connected mask. |
| Add peak | Click an isolated missed signal to preview its half-prominence footprint. |
| Brush + / Brush − | Start in a mask and drag to extend or trim its boundary. |
| Merge | Click two different masks. Both regions receive the first label. |
| Delete | Click inside a mask to remove its entire label. |
| Draw | Trace a new cell on empty background. Release to close the polygon. Existing masks cannot overlap it. |

Review the preview before choosing **Apply edit** or **Cancel**.
**Undo** and **Redo** retain up to 30 steps per frame. **Reset frame**
restores the last imported or predicted labels for that frame.

## 05 Export masks

**Footprints** exports estimated cell outlines with applied edits.
**Before edits** retains the original imported or predicted stack.
**Near-field signal** retains the same IDs only inside edited footprints
where the selected image exceeds the background median by three robust
standard deviations by default (1.4826 × MAD). Inverted input selects lower
values. Background excludes labelled pixels and a one-pixel margin.
Each signal TIFF records the threshold and polarity. This is a relative
contrast mask in the selected band. Neither it nor the estimated footprint
establishes a physical contact boundary. Thresholding the quantity being
measured can bias intensity statistics.

Exports contain integer labels at the original resolution, with 16 or 32 bits
according to the maximum label. The TIFF metadata records the first frame,
available settings and edited frame numbers. It does not store the undo
history. To resume, load the original intensity stack and the saved
**Footprints · full stack**. The imported labels become the new editing baseline.

## Implementation and verification

- [Local server and Cellpose inference](app_tracking.py)
- [Static artefact detection and input correction](static_artefacts.py)
- [Near-field review and signal masks](near_field.py)
- [Temporal matching and event classification](temporal.py)
- [Mask editing and history](mask_editor.py)
- [Browser interface](static_tracking/index.html) and [interaction logic](static_tracking/app.js)
- [Regression tests](../tests/test_app_tracking.py)

With the segmentation environment active, install the development extras
and run the focused tests from the repository root.

```sh
python -m pip install -e ".[tracking,dev]"
python -m pytest -q tests/test_app_tracking.py tests/test_near_field.py tests/test_static_artefacts.py
```
