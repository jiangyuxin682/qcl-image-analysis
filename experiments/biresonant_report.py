"""Build the English study report from the saved numerical results."""

import argparse
from pathlib import Path

import matplotlib as mpl
import numpy as np
import pandas as pd
from matplotlib.font_manager import FontProperties, findfont
from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--data", type=Path, default=Path("outputs/biresonant_filter_study/final")
)
parser.add_argument(
    "--output", type=Path, default=Path("output/pdf/Biresonant_filter_study.pdf")
)
args = parser.parse_args()
args.output.parent.mkdir(exist_ok=True, parents=True)
for font, weight in [("R", "normal"), ("B", "bold")]:
    pdfmetrics.registerFont(
        TTFont(font, findfont(FontProperties(family="DejaVu Sans", weight=weight)))
    )

W, H = 940, 700
pdf = Canvas(str(args.output), pagesize=(W, H))
pdf.setTitle("Biresonant QCL imaging | Filter comparison")
pdf.setAuthor("QCL image analysis")
ink = "#122C38"
muted = "#47616D"
accent = "#007463"
tint = "#DFF3EB"
pale = "#F0F5F6"
slate = "#DBE4E7"
white = "#FFFFFF"
methods = ["Original", "A", "B", "C", "D", "E"]
names = [
    "No Fourier filter",
    "Gaussian low-pass",
    "Butterworth low-pass",
    "Adaptive peaks + Butterworth",
    "Adaptive peaks only",
    "Row parity + method C",
]


def read(name):
    return pd.read_csv(args.data / f"{name}.csv")


data = read("metrics")
base = data[data.stage == "baseline"]
raw = data[data.stage == "filter"]
bands = sorted(base.band.unique())
rec = read("recovery").set_index(["method", "width_px"])
cut = read("cutoffs")
synth = read("synthetic")
frames = np.load(args.data / "images.npz")


def rect(x, y, w, h, color):
    pdf.setFillColor(HexColor(color))
    pdf.rect(x, H - y - h, w, h, stroke=0, fill=1)


def text(x, y, t, size=12, b=False, color=ink, right=False, limit=860):
    font = "B" if b else "R"
    width = pdfmetrics.stringWidth(str(t), font, size)
    assert width <= limit and (x >= width if right else x + width <= W - 25), (
        t,
        width,
        limit,
    )
    pdf.setFont(font, size)
    pdf.setFillColor(HexColor(color))
    (pdf.drawRightString if right else pdf.drawString)(x, H - y, str(t))


def para(x, y, words, width=852, size=12, leading=18, color=muted):
    line = ""
    for word in words.split():
        test = (line + " " + word).strip()
        if pdfmetrics.stringWidth(test, "R", size) > width:
            text(x, y, line, size, color=color)
            y += leading
            line = word
        else:
            line = test
    text(x, y, line, size, color=color)
    return y


def page(label, title, sub):
    rect(0, 0, W, 6, accent)
    text(40, 33, "QCL    /    BIRESONANT IMAGING", 10, True, accent)
    text(900, 33, label.upper(), 10, True, accent, True)
    text(40, 72, title, 26, True)
    text(40, 97, sub, 12, False, muted)
    rect(40, 661, 860, 1, slate)
    text(
        40,
        682,
        "HeLa   /   pattern0     •     2 µm per pixel     •     233 × 233 px on-MS crop",
        10,
        color=muted,
    )
    text(900, 682, f"{pdf.getPageNumber():02d}", 11, True, accent, True)


def table(y, heads, rows, widths, highlight=(), left=1, h=30, sz=11):
    assert sum(widths) == 860
    for i, row in enumerate([heads] + rows):
        fill = (
            ink if not i else tint if i - 1 in highlight else pale if i % 2 else white
        )
        rect(40, y, 860, h, fill)
        x = 40
        for j, (item, w) in enumerate(zip(row, widths, strict=True)):
            text(
                x + 10 if j < left else x + w - 10,
                y + h * 0.5 + sz * 0.34,
                item,
                sz,
                not i or i - 1 in highlight or j == 0,
                white if not i else accent if i - 1 in highlight else ink,
                j >= left,
                w - 17,
            )
            x += w
        y += h
    rect(40, y, 860, 1, slate)
    return y


def note(y, title, words, height=82):
    rect(40, y, 860, height, tint)
    rect(40, y, 4, height, accent)
    text(56, y + 23, title, 13, True, accent)
    bottom = para(56, y + 44, words, 824, 11.5, 16, ink)
    assert bottom < y + height - 5


def draw(a, x, y, d, lo, hi, cmap="inferno", height=None):
    norm = np.clip((a - lo) / (hi - lo), 0, 1)
    im = Image.fromarray(mpl.colormaps[cmap](norm, bytes=True)[:, :, :3])
    height = height or d
    pdf.drawImage(ImageReader(im), x, H - y - height, d, height)


def scale(lo, hi, unit):
    draw(np.linspace(0, 1, 300)[None, :], 40, 636, 170, 0, 1, height=8)
    text(222, 644, f"{lo:.5f}   to   {hi:.5f}   {unit}", 10, False, muted)
    text(
        900,
        644,
        "Original P0.5–P99.5   •   same range across methods",
        10,
        False,
        muted,
        True,
    )


def end():
    pdf.showPage()


page(
    "01    /    Decision",
    "Which filter best preserves detail?",
    "One bidirectional scan  •  12 measured wavenumbers  •  8 baseline-corrected maps  •  5 filter designs",
)
note(
    120,
    "Start with C for the strong grid. Keep D for checking fine features.",
    "At 0.35 cycles/pixel, C retained 91% of the peak of a 6 µm test spot. D retained nearly all of it but left more periodic signal. Adding row-parity correction in E made little difference to the final maps.",
)
text(40, 238, "Matched comparison at 0.25 cycles/pixel", 16, True)
text(
    900,
    238,
    "Median across 8 final maps   /   4 µm peak from injections",
    10,
    False,
    muted,
    True,
)
rows = []
for m, n in zip(methods, names):
    s = base[base.method == m]
    rows.append(
        [
            m,
            n,
            f"{s.grid_pct.median():.3f}%",
            f"{s.edge_pct.median():.1f}%",
            f"{s.cnr.median():.2f}",
            f"{rec.loc[(m, 2), 'peak_pct']:.1f}%",
        ]
    )
table(
    254,
    ["Method", "Fourier processing", "Grid left", "Edges", "ROI CNR", "4 µm peak"],
    rows,
    [95, 288, 125, 105, 110, 137],
    (3,),
    2,
    32,
    11.5,
)
para(
    40,
    502,
    "Grid left measures RMS amplitude in selected frequency windows relative to the unfiltered map. Lower values indicate less signal there. Edges measure agreement with smoothed image gradients. Neither metric isolates biological detail.",
)
para(
    40,
    559,
    "The ROI contrast-to-noise ratio (CNR) uses one fixed target and a quiet background patch. Smoothing can raise CNR while reducing narrow peaks. The injection results separate these effects.",
)
text(40, 635, "Scope", 11, True, accent)
text(
    91,
    635,
    "Offline comparison on one field. The acquisition software and Section 5 remain unchanged.",
    11,
    color=muted,
)
end()

page(
    "02    /    Measured data",
    "The strongest improvement is at 1725–1760 cm⁻¹",
    "Residual RMS in the monitored Fourier windows after flat-field correction, absorbance and linear baseline subtraction.",
)
rows = []
for w in bands:
    z = base[base.band == w].set_index("method")
    rows.append(
        [str(w), f"{1000 * z.loc['Original', 'grid']:.3f}"]
        + [f"{z.loc[m, 'grid_pct']:.2f}%" for m in methods[1:]]
    )
table(
    126,
    ["Band (cm⁻¹)", "Original (mAU)", "A", "B", "C", "D", "E"],
    rows,
    [128, 157, 115, 115, 115, 115, 115],
    range(4, 8),
    h=32,
)
text(
    40,
    441,
    "Original gives the absolute RMS in milli-absorbance units. A–E give the fraction left at a cutoff of 0.25 cycles/pixel.",
    11,
    color=muted,
)
note(
    465,
    "At 1085 cm⁻¹, inspect the original alongside any filtered map.",
    "The original had the lowest absolute RMS in the monitored windows. With C, the combined value fell to 87.37%, but the vertical-stripe component rose to 124.2%. D increased the combined value. A had the lowest combined value here.",
)
para(
    40,
    580,
    "At 1658 cm⁻¹, the fixed-ROI CNR rose from 2.95 to 20.12 with C and 20.79 with A. Across 1725–1760 cm⁻¹ the CNR with C stayed below 2 at this same location. The lower grid signal alone cannot establish cellular contrast.",
)
end()

page(
    "03    /    Signal recovery",
    "Narrow features lose height before they lose area",
    "Each entry is a median over 8 center bands and 10 locations. FWHM is the full width at half maximum.",
)
rows = []
for w in (2, 3, 5, 8, 12, 18, 30):
    rows.append(
        [f"{w * 2} µm", f"{w} px"]
        + [f"{rec.loc[(m, w), 'peak_pct']:.1f}%" for m in methods[1:]]
        + [f"{rec.loc[('C', w), k]:.1f}%" for k in ("width_pct", "integral_pct")]
    )
table(
    128,
    [
        "FWHM",
        "Pixels",
        "A peak",
        "B peak",
        "C peak",
        "D peak",
        "E peak",
        "C width",
        "C area",
    ],
    rows,
    [108, 80, 96, 96, 96, 96, 96, 96, 96],
    (0, 1),
    2,
    32,
)
note(
    406,
    "A 4 µm peak becomes about 51% wider with C at 0.25 cycles/pixel.",
    "The recovered peak is only 58.7% of the input even though the integrated signal is 104.5%. A preserved integral can hide substantial blur. For 10 µm features C recovers 94.9% of the peak.",
)
para(
    40,
    521,
    "Each trial multiplies one measured center-band image by 10 raised to the negative of a Gaussian spot with 0.020 peak absorbance. The filter, plane and background reference are refit. Subtracting the unperturbed result cancels both unchanged baseline endpoints.",
)
para(
    40,
    593,
    "Area sums the response within 1.5 FWHM of the center. Width uses 32 interpolated half-height crossings relative to the sampled input. These post-acquisition tests measure processing loss only. They cannot establish optical resolution.",
)
end()

page(
    "04    /    Sensitivity",
    "A higher cutoff recovers more fine detail",
    "Cutoff is defined at half amplitude for both low-pass filters. Butterworth order is fixed at 2.",
)
cs = cut.groupby(["cutoff", "method"])[["grid_pct", "edge_pct"]].median()
ss = synth.groupby(["cutoff", "method"]).rmse.median()
rows = []
for f in sorted(cut.cutoff.unique()):
    rows.append(
        [f"{f:.2f}"]
        + [f"{cs.loc[(f, m), 'grid_pct']:.3f}%" for m in "ACE"]
        + [f"{cs.loc[(f, 'C'), 'edge_pct']:.2f}%"]
        + [f"{ss.loc[(f, m)] * 1e6:.1f}" for m in "CE"]
    )
table(
    124,
    [
        "Cycles/px",
        "A grid",
        "C grid",
        "E grid",
        "C edges",
        "C error ×10⁶",
        "E error ×10⁶",
    ],
    rows,
    [112, 107, 107, 107, 125, 151, 151],
    (2, 4),
    h=29,
)
para(
    40,
    321,
    "Grid and edges are medians across the eight real baseline maps. Error is the median reflectance RMSE in six synthetic scenes containing known spots, tilt, noise and regular plus alternating stripes. The outer 10 pixels are excluded.",
    size=11,
)
text(40, 380, "C peak recovery on measured images", 15, True)
d = pd.concat([read("injections").assign(cutoff=0.25), read("detail_sweep")])
q = d[d.method == "C"].groupby(["cutoff", "width_px"]).peak_pct.median()
table(
    396,
    ["Cutoff (cycles/px)", "4 µm peak", "6 µm peak", "10 µm peak"],
    [
        [f"{f:.2f}"] + [f"{q.loc[f, w]:.2f}%" for w in (2, 3, 5)]
        for f in (0.25, 0.3, 0.35)
    ],
    [245, 205, 205, 205],
    (2,),
    h=28,
)
note(
    533,
    "Choose the cutoff by feature size.",
    "At 0.35, median grid RMS rises by 1.24 percentage points versus 0.25, while 4 µm peak recovery rises by 18 points. For stronger grid suppression, 0.25 remains useful. The synthetic error minimum at 0.20 reflects that particular scene.",
    93,
)
end()
page(
    "05    /    Bidirectional scan",
    "What does the extra step in E remove?",
    "1799 cm⁻¹  •  upper-left 72 × 72 px of the crop  •  signed reflectance differences  •  zero is white",
)
a = frames["filter_Original_1799"]
alt = frames["parity_1799"]
c = frames["filter_C_1799"]
e = frames["filter_E_1799"]
for j, (label, z) in enumerate(
    [
        ("Estimated alternating signal", alt),
        ("Original minus C", a - c),
        ("E minus C", e - c),
    ]
):
    x = 40 + j * 294
    text(x, 140, label, 12, True)
    draw(z[:72, :72], x, 156, 270, -0.025, 0.025, "RdBu_r")
    text(x, 446, f"Full-crop RMS   {np.sqrt(np.mean(z * z)):.6f}", 11, color=muted)
draw(np.linspace(0, 1, 300)[None, :], 40, 466, 180, 0, 1, "RdBu_r", 10)
text(235, 476, "−0.025 to +0.025  /  shared reflectance scale", 10, color=muted)
para(
    40,
    508,
    "The alternating component reached 1.30% RMS of mean reflectance at 1799 cm⁻¹. C already suppressed most of this frequency range. Across 40 band and cutoff combinations, the largest absolute C–E difference in residual grid fraction was below 0.025 percentage points.",
)
para(
    40,
    588,
    "E estimates coherent periodic differences between alternate rows. It leaves row positions unchanged. These differences do not establish a mechanical offset or justify applying another stage correction to the exported images.",
)
end()

page(
    "06    /    Reflectance",
    "Grid suppression before flat-field correction",
    "Residual RMS as a percentage of the original reflectance in each band. The final column describes the first step of E.",
)
rows = []
par = read("parity").set_index("band")
for w, g in raw.groupby("band"):
    z = g.set_index("method")
    rows.append(
        [str(w)]
        + [f"{z.loc[m, 'grid_pct']:.2f}%" for m in methods[1:]]
        + [f"{par.loc[w, 'alternating_rms_pct']:.3f}%"]
    )
table(
    125,
    ["Band (cm⁻¹)", "A", "B", "C", "D", "E", "Parity RMS"],
    rows,
    [130, 115, 115, 115, 115, 115, 155],
    (0, 2, 3, 11),
    h=29,
)
para(
    40,
    531,
    "Shading marks the four baseline reference bands. Parity RMS measures the component removed before peak suppression in E, divided by the mean reflectance of the entire crop. The other columns use the Fourier-window RMS denominator.",
)
para(
    40,
    593,
    "For 1799 cm⁻¹, C leaves 4.73% of monitored amplitude before flat-field correction. Changes to this endpoint contribute to every baseline-corrected map from 1555 through 1760 cm⁻¹.",
)
end()

page(
    "07    /    Protocol",
    "How to read the comparisons",
    "All ROI bounds exclude their upper limit. The scan covers 320 × 260 pixels. Crop coordinates start at zero.",
)
z = frames["baseline_C_1658"]
lo, hi = np.percentile(z, [0.5, 99.5])
draw(z, 40, 134, 308, lo, hi)
for x, y, w, h, color in [(36, 17, 10, 9, "#52FFFA"), (70, 159, 43, 32, "#A0FF63")]:
    r = 308 / 233
    pdf.setStrokeColor(HexColor(ink))
    pdf.setLineWidth(4)
    pdf.rect(40 + r * x, H - 134 - r * (y + h), w * r, h * r, stroke=1, fill=0)
    pdf.setStrokeColor(HexColor(color))
    pdf.setLineWidth(2.1)
    pdf.rect(40 + r * x, H - 134 - r * (y + h), w * r, h * r, stroke=1, fill=0)
text(40, 463, "1658 cm⁻¹   /   C at 0.25 cycles/pixel", 11, True)
para(
    40,
    485,
    "Cyan marks the target. Green marks the background used for R₀ and CNR.",
    310,
    11,
    16,
)


def block(y, title, words):
    text(375, y, title, 13, True, accent)
    return para(375, y + 21, words, 518, 11.5, 16)


bottom = block(
    145,
    "1    Normalize and crop",
    "Divide each raw image by its own median gold intensity in x [298, 308), y [7, 250). Crop x [35, 268), y [12, 245). Apply each method to all 12 bands, including the baseline references.",
)
assert bottom < 247
bottom = block(
    251,
    "2    Estimate absorbance",
    "Refit a robust Huber plane for every image. Use the mean corrected reflectance in x [70, 113), y [159, 191) as R₀. Compute −log₁₀(R/R₀). The background appeared quiet on the 1658 map. No cell-free control was available.",
)
assert bottom < 371
bottom = block(
    378,
    "3    Subtract a linear baseline",
    "Interpolate 1070 and 1100 cm⁻¹ at 1085. For 1555, 1600, 1658, 1725, 1740, 1745 and 1760 cm⁻¹, interpolate 1502 and 1799. Original follows these same steps with Fourier filtering disabled.",
)
assert bottom < 508
note(
    536,
    "The fixed target is a contrast proxy.",
    "CNR divides the absolute difference between target and background means by the sample standard deviation of the background. The target covers x [36, 46), y [17, 26). The same two regions are used for every method and band.",
    91,
)
end()

page(
    "08    /    Protocol",
    "Filter and measurement settings",
    "These frequency families were chosen from this field. Their performance on other antenna designs remains untested.",
)
for j, (title, body) in enumerate(
    [
        (
            "A and B    /    Matched low-pass filters",
            "Reflect-pad by 16 pixels. For radial frequency r and cutoff f, A uses 2 raised to −(r/f)² and B uses 1 / (1 + (r/f)⁴). After inversion and cropping, restore the input mean. All image plates use f = 0.25 cycles/pixel unless labeled otherwise.",
        ),
        (
            "D and C    /    Adaptive peak suppression",
            "D caps each candidate amplitude at the local median plus 3 scaled median absolute deviations in a 5–8 bin ring. Preserve phase and soften gain with a 0.75-bin Gaussian shoulder. C applies B after D. Search half-width is 0.028 cycles/pixel.",
        ),
        (
            "E    /    Alternating-row component",
            "Separate even and odd rows. Require coherent X carriers with prominent common and alternating signals. Demodulate by row parity, smooth the complex envelope along Y with a 6-row Gaussian, subtract the gated alternating signal and apply C.",
        ),
        (
            "Frequency windows    /    Absolute frequencies in cycles per pixel",
            "Monitor 0.116, 0.253 and 0.369 on both axes, their X components and zero near |fy| = 0.5, and the two permutations of (0.116, 0.369). Sum squared magnitudes in the union within ±0.018 per axis after demeaning and Hann windowing. Report the square root relative to Original.",
        ),
        (
            "Edge retention    /    Smoothed gradient projection",
            "Smooth each map with a 1.5 px Gaussian. Exclude an 8 px border. On the strongest 10% of original gradients, divide the sum of filtered–original gradient dot products by the original gradient energy. Residual stripes can affect this score.",
        ),
    ]
):
    y = 136 + 101 * j
    text(40, y, title, 13, True, accent)
    bottom = para(40, y + 23, body, 850, 11.5, 17)
    assert bottom < y + 93
text(
    40,
    637,
    "The synthetic controls use the same frequency families. Independent scans are needed to validate transfer.",
    11,
    True,
    ink,
)
end()


def plate(title, subtitle, arr, labels, unit, label):
    page(label, title, subtitle)
    lo, hi = np.percentile(arr[0], [0.5, 99.5])
    for i, (a, name) in enumerate(zip(arr, labels)):
        x = 66 + (i % 3) * 291
        y = 136 + (i // 3) * 255
        text(x, y - 8, name, 11.5, True, accent if i == 3 else ink)
        draw(a, x, y, 225, lo, hi)
    scale(lo, hi, unit)
    end()


labels = [
    "Original",
    "A   Gaussian",
    "B   Butterworth",
    "C   Adaptive + Butterworth",
    "D   Adaptive only",
    "E   Row parity + C",
]
for stage, ws in [("filter", [1085, 1658, 1799]), ("baseline", bands)]:
    pre = stage == "filter"
    for w in ws:
        ref = "1070 and 1100" if w == 1085 else "1502 and 1799"
        rows = raw if pre else base
        t = rows[rows.band == w].set_index("method")
        plate(
            ("Reflectance" if pre else "Baseline-corrected absorbance")
            + f"   /   {w} cm⁻¹",
            ("Before plane correction" if pre else f"References at {ref} cm⁻¹")
            + "   •   Percentages show monitored RMS relative to Original.",
            [frames[f"{stage}_{m}_{w}"] for m in methods],
            [f"{n}   {t.loc[m, 'grid_pct']:.1f}%" for m, n in zip(methods, labels)],
            "reflectance" if pre else "AU",
            "Image atlas    /    " + ("Reflectance" if pre else "Absorbance"),
        )

for w in (1658, 1745):
    page(
        "Image atlas    /    Cutoff",
        f"Fine detail at {w} cm⁻¹",
        "Method C   •   baseline-corrected absorbance   •   lower row shows 72 × 72 px crops. Some grid texture returns at 0.35.",
    )
    orig = frames[f"baseline_Original_{w}"]
    lo, hi = np.percentile(orig, [0.5, 99.5])
    for i, key in enumerate(["C", "C30", "C35"]):
        x = 66 + i * 291
        z = frames[f"baseline_{key}_{w}"]
        text(x, 129, f"{[0.25, 0.30, 0.35][i]:.2f} cycles/pixel", 12, True)
        draw(z, x, 139, 225, lo, hi)
        pdf.setLineWidth(1)
        pdf.setStrokeColor(HexColor("#68FFEC"))
        r = 225 / 233
        pdf.rect(x + 9 * r, H - 139 - 72 * r, 72 * r, 72 * r, stroke=1, fill=0)
        draw(z[:72, 9:81], x, 392, 225, lo, hi)
    scale(lo, hi, "AU")
    end()
pdf.save()
