"""Deterministic, non-sensitive codec trial. Run separately from CI."""

import argparse
import json
import random
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw

from wardata import codecs


def create_image(path, index):
    rng = random.Random(index)
    width, height = [(320, 240), (640, 360), (512, 512), (800, 450)][index % 4]
    image = Image.new("RGB", (width, height), "#faf5dc")
    pen = ImageDraw.Draw(image)
    for _ in range(10 + index * 2):
        x, y = rng.randrange(width), rng.randrange(height)
        pen.ellipse(
            [x, y, x + rng.randrange(60), y + rng.randrange(60)],
            fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)),
        )
    pen.text((10, 20), f"WarData trial {index:03d}  23 May 2025", fill="black")
    image.save(path, "JPEG", quality=75 + index % 24)


def create_movie(path, index):
    size = ["320x240", "640x360", "480x270"][index % 3]
    pattern = ["testsrc2", "smptebars", "mandelbrot"][index % 3]
    audio = ["-f", "lavfi", "-i", f"sine=frequency={index * 40 + 250}"] if index % 2 else []
    codecs.process(
        "ffmpeg",
        "-f",
        "lavfi",
        "-i",
        f"{pattern}=size={size}:rate={8 + index % 12}",
        *audio,
        "-t",
        str(1 + index % 3),
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-c:a",
        "aac",
        "-f",
        "mp4",
        "-y",
        path,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", type=int, default=100)
    parser.add_argument("--videos", type=int, default=30)
    args = parser.parse_args()
    base = Path(".local")
    base.mkdir(exist_ok=True)
    records = []
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        path = Path(tmp) / "source"
        out = Path(tmp) / "candidate"
        for kind, n, names in [
            ("photo", args.photos, ["webp", "avif"]),
            ("video", args.videos, ["hevc", "av1"]),
        ]:
            for i in range(n):
                (create_image if kind == "photo" else create_movie)(path, i)
                for codec in names:
                    t = time.perf_counter()
                    try:
                        result = codecs.compress(path, out, kind, codec, path.stat().st_size * 4)
                    except (ValueError, subprocess.SubprocessError) as exc:
                        result = {"codec": codec, "error": type(exc).__name__}
                    records.append(
                        result
                        | {
                            "source": path.stat().st_size,
                            "index": i,
                            "elapsed": time.perf_counter() - t,
                        }
                    )
                (base / "trial.json").write_text(json.dumps(records))
    for codec in ("webp", "avif", "hevc", "av1"):
        rows = [r for r in records if r["codec"] == codec]
        valid = [r for r in rows if "score" in r]
        if rows:
            print(
                codec,
                len(valid),
                "/",
                len(rows),
                "pass",
                sum(r["passed"] for r in valid),
                "median ratio",
                round(statistics.median(r["ratio"] for r in valid), 3) if valid else None,
                "time",
                round(sum(r["elapsed"] for r in rows), 2),
            )


if __name__ == "__main__":
    main()
