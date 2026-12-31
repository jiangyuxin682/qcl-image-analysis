# QCL Image Analysis

[Project status](docs/PROJECT_STATUS.md) · [Next steps](docs/TODO.md) · [Design decisions](docs/DESIGN_DECISIONS.md)

Process QCL microscopy images, compare datasets, and save reproducible processing projects locally. The current **QCL Processing Workbench** (`ui/app_processing.py`) runs in your browser, with computation and files on your own computer.

## Start here

Read these guides in order:

1. **[Beginner installation guide: macOS / Windows](ui/INSTALLATION.md)**: obtaining the source, installing Python 3.12, creating an environment, installing dependencies, launching, FFmpeg, and troubleshooting.
2. **[User guide](ui/QUICKSTART.md)**: raw CSV input, Sections 1–10, CNR, timelapse, folder comparison, exporting, and reproducing an analysis.
3. **[Processing reference](ui/README_PROCESSING.md)**: detailed parameters, algorithms, output files, and verification.

For a printable overview, see the [six-page methods and validation guide](output/pdf/QCL_processing_review.pdf).

## Standalone plots in Section 1

Open **Import data & inspect full spectrum** to use either viewer without loading QCL images.

- [FTIR spectra](ui/README_PROCESSING.md#ftir-spectra) plots a sample reflectance spectrum. Add a reference to compare both curves and calculate absorbance. Switch between cm⁻¹ and µm, inspect points, zoom, and download the current PNG or full absorbance CSV.
- [Incubator operating data](ui/README_PROCESSING.md#incubator-operating-data) plots a device log with synchronized zoom and independent statistics. Medium temperature smoothing defaults to a 5 s median window and Gaussian σ of 120 s. Statistics use raw readings by default.

Each panel has its own **Clear plots** button. Keep the source files and download results separately before closing the tab. Processing ZIPs exclude both viewers.

## Cellpose-SAM segmentation

**Section 6** uses Cellpose-SAM to exclude cells from the absorbance reference.
Install the [model environment](ui/INSTALLATION.md#cellpose-setup) to use this
default. The core installation also supports threshold-based **Robust automatic**,
a shared rectangle and ranked pixels without a model.

Open **Cell segmentation** from the Processing Workbench sidebar. Choose
**Current processing** after cropping, or **Processing ZIP** to read saved
stage images without replacing your processing session. Choose one stage
and wavenumber, segment, review small signals and temporal changes, then
export integer mask TIFFs. Labels are local to each frame. The standalone
TIFF editor remains available on port 8771. See the
[segmentation guide](ui/README_SEGMENTATION.md).

## Installation and updates

Follow [the installation guide](ui/INSTALLATION.md) in order:

1. Fork the upstream repository into your GitHub account.
2. Prepare Git in the VS Code terminal and clone your fork.
3. Install Python 3.12 using WinGet on Windows or Homebrew on macOS.
4. Create the project-local `.venv`, install `.[ui]`, and run `pip check`.
5. For Cellpose-SAM, create `.venv-tracking` and install `.[tracking]` there.
6. Launch using the explicit environment path below.

The guide includes every command, first-time package-manager setup, optional
FFmpeg installation, troubleshooting, and **Sync fork → git pull** updates.
Python must be **>=3.12 and <3.13**. Do not copy `.venv` between computers.

After installation, launch from the project root:

Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe ui\app_processing.py
```

macOS:

```bash
.venv/bin/python ui/app_processing.py
```

Open **http://127.0.0.1:8766** if the browser does not open automatically.
Keep the terminal running. Export before pressing Ctrl+C to stop the app;
sessions are not saved automatically. Closing the last UI tab normally stops the
CLI server after 10 seconds. Ctrl+C also stops it; automatic tab closure depends
on browser permissions, with a stopped-server message as fallback. Subsequent sessions require only the
launch command. A processing project ZIP is an analysis archive, not an installer.

## Current processing workflow

```text
Raw intensity → optional gold normalization → on-MS crop
→ optional Fourier filtering → optional flat-field correction
→ select spatial reference → absorbance
→ optional baseline correction per center → CNR
→ optional timelapse → processing project ZIP
```

Inputs are normally `lineScan_<integer wavenumber>_0invcm.csv` files in pattern folders. Select a local acquisition/stacks/pattern folder, or multiple CSV bands from one pattern. Section 8 provides stage images, independent colorbars, CNR, display flips, line profiles, and PNG downloads.

| Step | Starting settings and checks |
| --- | --- |
| [3 · Gold](ui/README_PROCESSING.md#gold-normalization-and-horizontal-tracking) | Check the detected strip and any tilt. Automatic X uses the first selected pattern and lowest included band. Each image selects its own pixels and uses its own median. |
| [4 · Crop](ui/README_PROCESSING.md#section-4--shared-on-ms-crop) | Draw once or enter **Start & size**. **Start & end** uses exclusive end coordinates. The crop follows the measured X shifts. |
| [5 · Spatial correction](ui/README_PROCESSING.md#section-5--parameters-and-preview) | Both corrections start off. Enabling Fourier selects adaptive peaks plus Butterworth. Enabling flat-field selects a robust plane. Inspect removed signal and fitted background. |
| [6 · Absorbance](ui/README_PROCESSING.md#section-6-reference-selection-and-temporal-checks) | Preview the current pattern. With 1555 and 1658 cm⁻¹, exclude cells found in either band and select uniform reference pixels passing both bands. Calculate to process the batch. |
| [8–9 · Orientation](ui/README_PROCESSING.md#image-orientation-png-downloads-and-background-preview) | CNR and timelapse have independent horizontal and vertical flips. Section 9 applies its orientation to playback and MP4 export. |

In the multi-folder workspace, double-click a tab to rename it and use its × button to remove it. Parameter sharing defaults off in Sections 2 and 5, and on in Sections 3 and 6; spatial ROIs remain independent. Final comparison defaults to a separate wavenumber for each folder and offers optional shared color limits for the current stage, including manual limits. If comparison is blocked, diagnostics identify the affected folders and sections.

**Exports default to lightweight projects without full raw image arrays.** Reproduction requires matching external raw data unless you include raw inputs in the export. Stage CSVs and auxiliary arrays are optional; required reproduction settings always remain included. Saved settings can also be applied to new raw data, with new spatial selections. Project import limits are 1 GiB compressed and 4 GiB expanded. Download PNGs and MP4s separately as needed.

## Other interfaces

- [Original Image Workbench (legacy)](ui/README.md): `ui/app.py`, default port 8765, with the older independent on-MS/out-MS workflow.
- [Fourier Image Lab](ui/README_FOURIER_LAB.md): `ui/app_fourier_lab.py`, default port 8767, for experiments and filter inspection.

## Development and notebooks

| Directory | Contents |
| --- | --- |
| `src/qcl_analysis/` | Numerical processing functions |
| `ui/` | Local interfaces, import/export, launchers, and user documentation |
| `notebooks/` | Exploration and validation |
| `tests/` | Numerical, API, and browser-state helper tests |
| [experiments/](experiments/README.md) | Offline biresonant filter study, original settings and [study PDF](output/pdf/Biresonant_filter_study.pdf) |
| `packaging/` | Internal build tooling; not part of user installation |

For development, install `python -m pip install -e ".[dev,ui]"` in a Python 3.12 environment and run `python -m pytest tests experiments/test_biresonant_filters.py`. When using the environment above, replace `python` with `.venv/bin/python` on macOS or `.\.venv\Scripts\python.exe` on Windows.

Browser helper tests are in `tests/test_*.cjs`. With Node.js installed, run the suite using `node --test tests/*.cjs` in a shell with glob expansion, or run each file using `node tests/<test_filename>.cjs`. **Node.js is not needed to run the workbench.**

Notebook users can install `python -m pip install -e ".[notebook,ui]"` and select this Python environment in their notebook editor. This extra installs kernel/widget dependencies, not the JupyterLab application; install JupyterLab separately if needed. First-time image analysis users should start with the Processing UI.

Keep research inputs and exported results outside the source folder, or in the Git-ignored `data/` and `outputs/` directories. [pyproject.toml](pyproject.toml) defines the Python dependency requirements.
