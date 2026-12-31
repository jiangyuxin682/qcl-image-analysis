"""Run one selected mask in a short, isolated MLX video session."""

import sys
from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx_cv.models.sam3 import SAM3VideoSession
from mlx_cv.models.sam3.sam31_session import _resize_bilinear_nhwc
from PIL import Image


def load_model():
    mx.set_default_device(mx.gpu)
    mx.set_cache_limit(1_000_000_000)
    weights = Path(sys.prefix).parent / "model"
    model = SAM3VideoSession.from_pretrained(weights, local_files_only=True)
    interactive = model._interactive_outputs

    # mlx-cv 0.0.4 normally decodes the prompt again before encoding memory.
    # Preserve the user's entire seed, including any disconnected regions.
    def exact(vision, prompts):
        masks, ious, logits, ptr = interactive(vision, prompts)
        dense = mx.array(np.stack([q.mask for q in prompts]))
        if dense.ndim == 3:
            dense = dense[..., None]
        direct = _resize_bilinear_nhwc(dense, tuple(masks.shape[1:]))[..., 0]
        return (
            mx.where(direct > 0.5, 10.0, -10.0),
            ious,
            mx.full(logits.shape, 10.0),
            ptr,
        )

    model._interactive_outputs = exact
    return model


def propagate(model, images, seed, start):
    result = np.zeros_like(images, dtype=bool)
    for step in (-1, 1):
        path = range(start, -1 if step < 0 else len(images), step)
        if len(path) < 2:
            continue
        state = model.start_session(
            frames=[Image.fromarray(images[i]).convert("RGB") for i in path]
        )
        model.add_prompt(
            state.session_id, frame_index=0, object_id=0, mask=seed.astype("float32")
        )
        for j, i in enumerate(path):
            output = model._run_frame(state, j)
            if not len(output.masks.data):
                break
            result[i] = output.masks.data[0]
            if j and not result[i].any():
                break
        del model.sessions[state.session_id], state
        mx.clear_cache()
    return result


def run(source, destination):
    with np.load(source, allow_pickle=False) as data:
        images, seed, start = data["images"], data["seed"], int(data["start"])
    model = load_model()
    if seed.ndim == 4:
        # One fresh memory per direction and object avoids cross-object drift.
        result = np.stack(
            [
                [propagate(model, images[::step][:2], mask, 0)[1] for mask in side]
                for side, step in zip(seed, (1, -1), strict=True)
            ]
        )
    else:
        result = propagate(model, images, seed, start)
    np.save(destination, result, allow_pickle=False)


if __name__ == "__main__":
    run(*sys.argv[1:])
