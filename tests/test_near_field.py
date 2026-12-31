"""Near-field review uses finite observation windows and never invents a signal."""

import io
import json

import numpy as np
import pytest
import tifffile

from ui.app_tracking import Workspace
from ui.near_field import signal_mask


def sequence(*sizes):
    labels = np.zeros((len(sizes), 64, 64), dtype=np.uint16)
    for i, size in enumerate(sizes):
        r = abs(size)
        labels[i, 32 - r : 32 + r, 32 - r : 32 + r] = 1
        if size < 0:
            labels[i, 32 - r : 32 + r, 32 : 32 + r] = 2
    s = Workspace()
    s.load_array((labels > 0).astype(float))
    s.masks = dict(enumerate(labels))
    return s


def review(s, auto=True, **updates):
    return s.temporal({"area_changes": True, "followup": 6, **updates}, auto, spots={})


def test_single_frame_merge_and_manual_protection():
    s = sequence(-12, 12, -12)
    original = s.masks[1].copy()
    assert not review(s, False)["updates"]
    result = review(s)
    assert result["updates"][1]["count"] == 2
    np.testing.assert_array_equal(s.masks[1] > 0, original > 0)
    s.edit(1, {"action": "undo"})
    np.testing.assert_array_equal(s.masks[1], original)
    assert not review(s)["updates"]


def test_single_frame_over_split():
    s = sequence(12, -12, 12)
    result = review(s)
    assert result["updates"][1]["count"] == 1
    assert result["issues"][0]["action"] == "merge"
    assert np.max(tifffile.imread(io.BytesIO(s.export(1, False, True)))) == 2
    s = sequence(12, -12, 12)
    s.stack[1, :, 31:33] = 0
    assert not review(s)["updates"]
    assert not review(sequence(2, 12, -12, 12))["updates"]


def test_sustained_count_increase_needs_contraction():
    result = review(sequence(12, 12, -12, -12, -12))
    assert not result["updates"]
    assert [e["kind"] for e in result["issues"]] == ["Count increase"]


@pytest.mark.parametrize(
    ("sizes", "kind"),
    [
        ([12, 3, 0, 0, 0, 0, 0, 0], "No re-spreading observed"),
        ([12, 3, 0, 0, 0, 0, 0], "Incomplete follow-up"),
        ([12, 3, 0, 0, 0, 0, 0, 12], "Local re-spreading"),
        ([12, 3, 0, -4, -8, -11, -12, -12], "Possible division"),
    ],
)
def test_follow_up(sizes, kind):
    s = sequence(*sizes)
    result = review(s)
    assert not result["updates"]
    observation = next(e for e in result["issues"] if "evidence" in e)
    assert observation["kind"] == kind
    assert observation["followed"] == min(6, len(sizes) - 2)
    assert not s.masks[2].any()
    json.dumps(result)


def test_spots_persistent_background_and_supported_remnant():
    s = sequence(12, 0, 0, 12, 12, 12, 12, 12)
    s.stack[:, 8:11, 8:11] = 1
    s.stack[1, 31:34, 31:34] = 1
    results = review(s)
    assert not results["updates"]
    assert sum(e["kind"] == "Possible artefact" for e in results["issues"]) == 8
    peak = next(e for e in results["issues"] if e["kind"] == "Supported small signal")
    assert peak["before"] and peak["after"] and peak["index"] == 1
    assert not s.masks[1].any()
    assert any(e["kind"] == "Local re-spreading" for e in results["issues"])


def test_signal_subset_and_metadata():
    s = sequence(12, -10)
    s.stack[:, 30:34, 30:34] = 0
    raw = s.masks[1].copy()
    signal, limit = signal_mask(-s.stack[1], raw, invert=True)
    assert limit == 0 and not signal[31, 31] and set(np.unique(signal)) == {0, 1, 2}
    with tifffile.TiffFile(
        io.BytesIO(s.export(0, True, signal={"invert": False, "sigma": 3}))
    ) as tif:
        metadata = json.loads(tif.pages[0].description)
        assert (
            metadata["mask_type"] == "near_field_signal"
            and len(metadata["thresholds"]) == 2
        )
        np.testing.assert_array_equal(tif.asarray()[1], signal)
    np.testing.assert_array_equal(s.masks[1], raw)


def test_gradual_shrinkage_and_already_segmented_stationary_spot():
    s = sequence(12, 10, 8, 7, 7, 7, 7, 7, 7)
    for labels in s.masks.values():
        labels[5:8, 5:8] = 4
    results = review(s)
    event = next(e for e in results["issues"] if e.get("reference") == 0)
    assert event["kind"] == "No re-spreading observed" and event["index"] == 2
    assert any(
        e.get("action") == "delete" and e["kind"] == "Possible artefact"
        for e in results["issues"]
    )
    assert not results["updates"]


@pytest.mark.parametrize("count", [2, 3, 4])
def test_contraction_followed_by_multiple_spreading_regions(count):
    s = sequence(12, 2, 0, 0, 5, 10, 12, 12, 12)
    for t in (7, 8):
        for j, part in enumerate(
            np.array_split(s.masks[t][20:44, 20:44], count, axis=1)
        ):
            part[:] = j + 1 if t == 7 else count - j
    results = review(s)
    assert not results["updates"]
    event = next(e for e in results["issues"] if e["kind"] == "Possible division")
    assert (
        event["children"] == count
        and event["return_frame"] == 7
        and event["confirmed"] == 8
    )
    suggestion = next(
        e for e in results["issues"] if e.get("seed_frame") == 7 and e["index"] == 6
    )
    assert len(suggestion["points"]) == count and not suggestion["strong"]
    assert not any(e.get("seed_frame") for e in review(s, suggest=False)["issues"])
    if count > 2:
        assert not any(
            e.get("children") for e in review(s, max_children=count - 1)["issues"]
        )
    before = s.masks[6].copy()
    assert s.edit(6, suggestion)[0]["count"] == count
    np.testing.assert_array_equal(before > 0, s.masks[6] > 0)
    s.edit(6, {"action": "undo"})
    np.testing.assert_array_equal(before, s.masks[6])


def test_a_single_separated_frame_is_not_a_division():
    s = sequence(12, 2, 0, 0, 5, 10, 12, -12, 12)
    assert not any(e.get("children") for e in review(s)["issues"])
    with pytest.raises(ValueError, match="max_children"):
        review(s, max_children=5)
