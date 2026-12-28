"""Section 6 spatial selection and independent temporal QC."""
import io
import json
import zipfile

import numpy as np
import pytest

from qcl_analysis.reference import (
    cell_geometry,
    reference_statistic,
    robust_reference,
    temporal_qc,
)
from qcl_analysis.roi import ROI
from ui.app_processing import ProcessingState
from ui.reproduction import reproduce


def test_joint_reference_checks_both_interiors_outliers_and_other_band_validity():
    y, x = np.indices((44, 50))
    images = {1555: 1. + (x >= 20), 1658: 120. + 5 * (y >= 20), 1799: np.ones(x.shape)}
    images[1799][26, 28] = np.nan
    images[1555][30, 30] = 30
    pixels, warning = robust_reference(images, [1555, 1658], ROI(5, 44, 3, 40))
    assert not warning
    yy, xx = pixels.T
    assert xx.min() >= 21 and yy.min() >= 21 and xx.max() < 44 and yy.max() < 40
    assert not ((yy == 26) & (xx == 28)).any()
    assert not ((yy == 30) & (xx == 30)).any()
    opposite, _ = robust_reference(images, [1555], polarity='dark')
    assert opposite[:, 1].max() < 20
    with pytest.raises(ValueError, match='contrast'):
        robust_reference(images, [1799])
    with pytest.raises(ValueError, match='minimum'):
        robust_reference(images, [1555, 1658], minimum=1000)


def test_closing_distinguishes_original_holes_bridges_and_open_channels():
    cells = np.zeros((60, 120), bool)
    for x in (0, 40, 80):
        cells[8:52, x:x+36] = True
        cells[18:42, x+10:x+26] = False
    cells[12, 6] = False  # This hole disappears entirely during closing.
    cells[8:18, 57] = False
    cells[8:18, 93:103] = False
    masks = cell_geometry({'cell_mask_1555': cells}, 2, 2)
    original = masks['original_enclosed_region_mask']
    added = masks['closing_only_enclosed_region_mask']
    assert original[12, 6] and original[30, 18]
    assert added[30, 57] and not added[10, 57]
    assert not (original & added).any()
    assert masks['filled_cell_mask'][30, 0]
    excluded = masks['cell_exclusion_mask']
    assert excluded[10, 57] and not excluded[30, 98]
    assert excluded[6, 16] and not excluded[5, 16]
    unclosed = cell_geometry({'cell_mask_1555': cells}, 0, 0)
    assert not unclosed['cell_exclusion_mask'][30, 57]
    assert not unclosed['cell_exclusion_mask'][7, 16]


def test_joint_contour_uses_full_crop_and_does_not_modify_signals():
    a = np.full((80, 100), 2.)
    a[12:50, 10:54] = 1
    a[21:41, 20:44] = 2
    b = a.copy()
    a[12:21, 28:36] = 2
    b[41:50, 28:36] = 2
    images = {1555: a, 1658: b}
    before = {k: v.copy() for k, v in images.items()}
    search = ROI(25, 90, 25, 72)
    for bands, enabled, expected in [([1555], True, True), ([1658], True, True),
                                     ([1555, 1658], False, True), ([1555, 1658], True, False)]:
        masks = {}
        pixels, _ = robust_reference(images, bands, search, closing_radius=0,
                                     exclude_interiors=enabled, masks=masks)
        assert ([32, 32] in pixels.tolist()) == expected
        assert [60, 60] in pixels.tolist()
        if enabled:
            assert not masks['cell_exclusion_mask'][tuple(pixels.T)].any()
        else:
            assert not masks
    assert masks['original_enclosed_region_mask'][32, 32]
    with pytest.raises(ValueError, match='Only 0 candidate pixels'):
        robust_reference(images, [1555, 1658], ROI(17, 46, 18, 44))
    for k, image in images.items():
        np.testing.assert_array_equal(image, before[k])


def test_statistic_and_baseline_offset_use_same_fit_as_section_seven():
    a = np.array([1.] * 9 + [11.])
    assert reference_statistic(a, 'trimmed') == 1
    assert reference_statistic(a, 'median') == 1
    assert reference_statistic(a, 'mean') == 2
    with pytest.raises(ValueError):
        reference_statistic(a, 'unknown')
    bands = [1502, 1555, 1658, 1740, 1799]
    rows = [{'pattern': 'p', 'wavenumber': w, 'r0': 10 ** ((w - 1500) / 1000 + .01 * (w == 1658))} for w in bands]
    temporal_qc(rows, {'p': np.array([[0, 1]])}, ['p'], (2, 2), {1658: [1502, 1555, 1799]})
    assert rows[2]['baseline_reference_offset'] == pytest.approx(.01)
    assert rows[3]['baseline_reference_offset'] is None
    assert rows[0]['mask_jaccard'] is None


def _processed_patterns(tmp_path, indices, image):
    for i in indices:
        folder = tmp_path / f'pattern{i}'
        folder.mkdir()
        for w in (1502, 1555, 1658, 1799):
            a = image(i, w)
            np.savetxt(folder / f'lineScan_{w}_0invcm.csv', a, delimiter=',')
    s = ProcessingState()
    s.discover({'path': str(tmp_path)})
    s.configure({'patterns': [f'pattern{i}' for i in indices],
                 'mapping': {'1555': [1502, 1799], '1658': [1502, 1799]}})
    s.normalize({'has_gold': False})
    s.crop({'roi': {'x_min': 0, 'y_min': 0, 'x_max': 72, 'y_max': 48}})
    s.process({'fourier': {'enabled': False}, 'rolling': {'enabled': False}})
    return s


def test_project_preserves_nonempty_holes_and_legacy_pixel_selection(tmp_path):
    a = np.full((48, 72), 2.)
    a[6:42, 10:56] = 1
    a[14:34, 18:30] = a[14:34, 38:48] = 2
    a[6:14, 42] = 2
    s = _processed_patterns(tmp_path, [0], lambda i, w: a)
    key = ('pattern0', 1555)
    s.calculate({'method': 'robust', 'closing_radius': 1, 'boundary_margin': 3})
    s.correct_baseline({})
    saved, _ = reproduce(s.export())
    masks = saved.r0_masks[key[0]]
    assert masks['original_enclosed_region_mask'][22, 24]
    assert masks['closing_only_enclosed_region_mask'][22, 42]
    assert saved.r0_selection['closing_radius'] == 1
    assert saved.r0_selection['boundary_margin'] == 3
    np.testing.assert_array_equal(saved.r0_pixels[key], s.r0_pixels[key])
    s.calculate({'method': 'robust', 'exclude_interiors': False})
    assert not s.r0_masks and [22, 24] in s.r0_pixels[key].tolist()
    # Simulate a project saved before contour exclusion was introduced.
    for name in ('exclude_interiors', 'closing_radius', 'boundary_margin'):
        del s.r0_selection[name]
    s.correct_baseline({})
    legacy, _ = reproduce(s.export())
    assert not legacy.r0_masks and not legacy.r0_selection['exclude_interiors']
    np.testing.assert_array_equal(legacy.r0_pixels[key], s.r0_pixels[key])


def test_joint_reference_is_independent_and_replays_exact_masks(tmp_path, monkeypatch):
    y, x = np.indices((48, 72))
    s = _processed_patterns(tmp_path, [10, 0, 2],
                            lambda i, w: 1. + (x >= 30 + i) + .001 * y + .1 * (w == 1658))
    key = ('pattern2', 1555)
    preview = s.image({'kind': 'rolling', 'pattern': key[0], 'wavenumber': key[1], 'r0_method': 'robust'})
    s.calculate({'method': 'robust'})
    assert s.r0_selection['selection_bands'] == [1555, 1658]
    assert s.r0_selection['statistic'] == 'median'
    np.testing.assert_array_equal(preview['cell_free_pixels'], s.r0_pixels[key])
    for band in s.bands:
        np.testing.assert_array_equal(s.r0_pixels[key], s.r0_pixels[key[0], band])
    rows = s.signal_trends({'wavenumber': 1658})['records']
    assert rows[0]['mask_jaccard'] is None
    # Two pixels of cell margin on the left and one image edge pixel on the right.
    assert rows[1]['mask_jaccard'] == pytest.approx(37/39)
    assert rows[2]['mask_jaccard'] == pytest.approx(29/37)
    assert rows[1]['pixel_count'] == 37*46
    assert rows[1]['baseline_reference_offset'] == pytest.approx(np.log10(2.1235/2.0235))
    assert s.signal_trends({'wavenumber': 1502})['records'][0]['baseline_reference_offset'] is None
    saved = s.r0_records
    saved_masks = s.r0_masks
    with pytest.raises(ValueError, match='pattern'):
        s.calculate({'method': 'robust', 'minimum_pixels': 99999})
    assert s.r0_records is saved
    assert s.r0_masks is saved_masks
    s.correct_baseline({})
    s.cnr({'background_source':'analyte_free','target':{'x_min': 1,'x_max': 6,'y_min': 2,'y_max': 7}})
    package = s.export()
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        assert b'baseline_reference_offset' in z.read('r0_summary.csv')
        assert 'median' in json.loads(z.read('metadata.json'))['absorbance_formula']
        for name in saved_masks[key[0]]:
            assert f'pattern2/reference_masks/{name}.csv' in z.namelist()
    compact = s.export({'raw_inputs': True, 'auxiliary': False})
    with zipfile.ZipFile(io.BytesIO(compact)) as z:
        assert 'pattern2/reference_masks/combined_cell_mask.bits' in z.namelist()
        assert 'pattern2/reference_masks/combined_cell_mask.csv' not in z.namelist()
    def fail(*args, **kwargs):
        pytest.fail('Saved masks must be reused')
    monkeypatch.setattr(ProcessingState, 'robust_pixels', fail)
    for archive in (package, compact):
        restored, report = reproduce(archive)
        assert report['status'] in {'exact', 'within_tolerance'}
        assert restored.r0_records == saved
        for pattern, masks in saved_masks.items():
            for name, mask in masks.items():
                np.testing.assert_array_equal(restored.r0_masks[pattern][name], mask)
        r = restored.image({'kind': 'rolling','pattern': key[0],'wavenumber': key[1],'r0_method': 'saved'})
        for name in ['cell_free_pixels', 'cell_contour_pixels', 'enclosed_region_pixels']:
            assert r[name] == preview[name]


def test_cellpose_fills_single_cells_only_and_preserves_input():
    from qcl_analysis.reference import (
        cellpose_geometry,
        cellpose_input,
        instance_coverage,
    )
    a = np.array([[1., 0., 0.1], [np.nan, -1., 10.]])
    before = a.copy()
    frame = cellpose_input(a, 'bright')
    assert np.isfinite(frame).all() and frame[0, 2] == pytest.approx(1.)
    np.testing.assert_allclose(cellpose_input(a, 'dark'), -frame)
    np.testing.assert_array_equal(a, before)
    labels = np.zeros((30, 40), int)
    labels[4:24, 4:18] = 1
    labels[10:14, 8:12] = 0
    labels[4:24, 23:28] = 2
    labels[4:8, 18:23] = labels[20:24, 18:23] = 3
    other = np.zeros_like(labels)
    other[26:28, 30:34] = 1
    mask = cellpose_geometry([instance_coverage(labels), instance_coverage(other)], 1)
    assert mask['enclosed_region_mask'][12, 10]
    assert mask['cell_exclusion_mask'][12, 10]
    assert not mask['cell_exclusion_mask'][12, 20]
    assert mask['cell_exclusion_mask'][26, 29]
    assert not mask['cell_exclusion_mask'][26, 28]


def test_cellpose_preview_cache_union_and_final_only_replay(tmp_path, monkeypatch):
    from ui.reference_cellpose import runner
    y, x = np.indices((48, 72))
    s = _processed_patterns(tmp_path, [0, 1], lambda i, w: 1. + (x >= 15) + .001*y + .1*(w == 1658))
    calls = []
    def predict(frame, settings, ready):
        ready()
        progress = s.processing_progress()
        calls.append((progress['pattern'], progress['wavenumber']))
        assert progress['phase'] == 'segment'
        if progress['completed'] > progress['cached']:
            assert progress['remaining_seconds'] >= 0
        labels = np.zeros_like(frame, int)
        start = 24 if progress['wavenumber'] == 1555 else 44
        labels[8:28, start:start+10] = 1
        return labels
    monkeypatch.setattr(runner, 'segment', predict)
    args = {'kind': 'rolling', 'pattern': 'pattern1', 'wavenumber': 1502, 'r0_method': 'cellpose'}
    preview = s.image(args)
    assert calls == [('pattern1', 1555), ('pattern1', 1658)]
    assert [17, 25] not in preview['cell_free_pixels']
    assert [17, 45] not in preview['cell_free_pixels']
    assert [17, 37] in preview['cell_free_pixels']
    s.image(dict(args, r0_options=json.dumps({'boundary_margin': 1}), wavenumber=1658))
    assert len(calls) == 2
    s.calculate({'method': 'cellpose'})
    assert calls[2:] == [('pattern0', 1555), ('pattern0', 1658)]
    assert s.processing_progress()['cached'] == 2
    assert s.processing_progress()['status'] == 'complete'
    for wn in s.bands:
        np.testing.assert_array_equal(s.r0_pixels['pattern1', wn], preview['cell_free_pixels'])
    s.correct_baseline({})
    for auxiliary in [True, False]:
        data = s.export({'raw_inputs': True, 'auxiliary': auxiliary})
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            assert not any('reference_masks/' in name for name in z.namelist())
        restored, report = reproduce(data)
        assert report['status'] in ('exact', 'within_tolerance')
        assert not restored.r0_masks and not restored._cellpose_cache
        assert restored.r0_records == s.r0_records
        r = restored.image(dict(args, r0_method='saved'))
        assert r['cell_free_pixels'] == preview['cell_free_pixels']
        assert 'cell_contour_pixels' not in r
    assert len(calls) == 4
    s.image(dict(args, r0_options=json.dumps({'flow_threshold': .5})))
    assert len(calls) == 6
    s.process({'fourier': {'enabled': False}, 'rolling': {'enabled': False}})
    assert not s._cellpose_cache


def test_cellpose_no_cells_insufficient_and_cancel_are_atomic(tmp_path, monkeypatch):
    from ui.reference_cellpose import runner
    _, x = np.indices((48, 72))
    s = _processed_patterns(tmp_path, [0, 1], lambda i, w: 1. + (x >= 15))
    s.calculate({'method': 'robust'})
    original = s.r0_pixels
    def predict(frame, options, ready):
        ready()
        labels = np.zeros_like(frame, int)
        if options['diameter'] == 10:
            labels[:] = 1
        if options['diameter'] == 20:
            labels[:, :14] = 1
            s.cancel_event.set()
        return labels
    monkeypatch.setattr(runner, 'segment', predict)
    preview = s.image({'kind': 'rolling', 'pattern': 'pattern0', 'wavenumber': 1555, 'r0_method': 'cellpose'})
    assert 'No cells detected' in preview['reference_warning']
    with pytest.raises(ValueError, match='1555.*No cells detected'):
        s.calculate({'method': 'cellpose'})
    with pytest.raises(ValueError, match='minimum'):
        s.calculate({'method': 'cellpose', 'diameter': 10})
    assert s.processing_progress()['status'] == 'failed'
    with pytest.raises(InterruptedError, match='Cancelled'):
        s.calculate({'method': 'cellpose', 'diameter': 20})
    assert s.processing_progress()['status'] == 'cancelled'
    assert s.r0_pixels is original


def test_cellpose_band_fallback_and_settings():
    s = ProcessingState()
    s.mapping = {1502: [1490, 1510]}
    for bands, expected in [([1555,1658], [1555,1658]), ([1658], [1658]),
                            ([1555], [1555]), ([], [1502])]:
        s.bands = [1490, 1502, 1510] + bands
        assert s.cellpose_options({})['selection_bands'] == expected
    assert s.cellpose_options({'selection_bands':[1510]})['selection_bands'] == [1510]
    for bad in [{'model': 'other'}, {'device': 'other'}, {'min_size': 0}, {'diameter': -1},
                {'flow_threshold': -1}, {'cellprob_threshold': np.nan}]:
        with pytest.raises(ValueError):
            s.cellpose_options(bad)
