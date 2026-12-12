"""Small isolated image reader; receives only bytes on stdin and emits JSON."""

import base64
import io
import json
import sys

import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 32_000_000


def visual(image, embedding=True):
    small = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    basis = np.cos(np.pi / 32 * np.outer(np.arange(8), np.arange(32) + 0.5))
    dct = basis @ np.asarray(small) @ basis.T
    bits = "".join("1" if p else "0" for p in (dct > np.median(dct)).ravel())
    # A basic colour descriptor remains usable when the learned encoder is unavailable.
    if not embedding:
        return bits, None
    pixels = np.asarray(image.resize((8, 8)), dtype=float).ravel() / 255
    return bits, pixels.round(5).tolist()


def inspect(stream, embedding=True):
    with Image.open(stream, formats=("JPEG", "PNG", "WEBP", "AVIF", "GIF")) as raw:
        if raw.width * raw.height > Image.MAX_IMAGE_PIXELS:
            raise ValueError
        img = ImageOps.exif_transpose(raw).convert("RGB")
        bits, vector = visual(img, embedding)
        info = {
            "width": img.width,
            "height": img.height,
            "format": raw.format,
            "orientation": raw.getexif().get(274, 1),
            "animated": getattr(raw, "is_animated", False),
            "alpha": "A" in raw.getbands(),
            "profile": bool(raw.info.get("icc_profile")),
        }
        img.thumbnail((384, 384))
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=80)
        return {
            "metadata": info,
            "phash": bits,
            "descriptor": vector,
            "thumb": base64.b64encode(buffer.getvalue()).decode(),
        }


if __name__ == "__main__":
    print(
        json.dumps(
            inspect(io.BytesIO(sys.stdin.buffer.read(64 * 1024 * 1024 + 1)), sys.argv[1] == "1")
        )
    )
