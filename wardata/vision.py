"""Learned photo encoder; independent of OCR and descriptions."""

import io
import os
import urllib.request
from functools import lru_cache

from .backup import checksum

URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx"
SHA = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"


def install(local):
    path = local.home / "clip.onnx"
    if path.exists() and checksum(path) == SHA:
        return
    from .capacity import require_space

    with local.pool() as pool, pool.connection() as db:
        require_space(db, 130_000_000)
    temp = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(URL, timeout=60) as response, temp.open("wb") as file:
            while chunk := response.read(1048576):
                file.write(chunk)
                if file.tell() > 130_000_000:
                    raise ValueError("Размер модели")
        if checksum(temp) != SHA:
            raise ValueError("Контрольная сумма энкодера")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@lru_cache(maxsize=1)
def session(path):
    if not path.is_file() or checksum(path) != SHA:
        raise ValueError("Энкодер недоступен")
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


def encode(local, thumb):
    import numpy as np
    from PIL import Image, ImageOps

    model = session(local.home / "clip.onnx")
    with Image.open(io.BytesIO(thumb), formats=["JPEG"]) as image:
        crop = ImageOps.fit(image.convert("RGB"), (224, 224), method=Image.Resampling.BICUBIC)
        pixels = (np.array(crop) / 255 - [0.48145466, 0.4578275, 0.40821073]) / [
            0.26862954,
            0.26130258,
            0.27577711,
        ]
    vector = model.run(
        ["image_embeds"], {"pixel_values": pixels.transpose(2, 0, 1)[None].astype("float32")}
    )[0].reshape(-1)
    if vector.size != 512 or not np.isfinite(vector).all() or not np.linalg.norm(vector):
        raise ValueError("Вектор недоступен")
    return (vector / np.linalg.norm(vector)).tolist()
