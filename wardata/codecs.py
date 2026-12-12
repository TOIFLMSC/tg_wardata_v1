"""Constrained local FFmpeg commands. Accept only file/pipe protocols and known containers."""

import json
import os
import re
import subprocess

FORMATS = "mov,matroska,webm,ogg,wav,mp3,flac,aac,avi,jpeg_pipe,png_pipe,webp_pipe,image2pipe"


def process(tool, *args, timeout=60):
    return subprocess.run(
        [tool, "-hide_banner", "-loglevel", "info", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        env={k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ},
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def inputs(path):
    return [
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        FORMATS,
        "-threads",
        "2",
        "-i",
        path,
    ]


def probe(path):
    data = json.loads(
        process(
            "ffprobe",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,duration",
            "-of",
            "json",
            *inputs(path),
            timeout=15,
        ).stdout
    )
    seconds = float(data["format"].get("duration", 0))
    if not 0 < seconds < 86400:
        raise ValueError("duration")
    if any(s.get("width", 0) * s.get("height", 0) > 16_000_000 for s in data["streams"]):
        raise ValueError("resolution")
    return {"seconds": seconds, "streams": data["streams"]}


def still(path, second=0):
    return process(
        "ffmpeg",
        "-ss",
        str(second),
        *inputs(path),
        "-an",
        "-sn",
        "-frames:v",
        "1",
        "-vf",
        "scale=1280:1280:force_original_aspect_ratio=decrease",
        "-f",
        "image2pipe",
        "-c:v",
        "mjpeg",
        "-q:v",
        "3",
        "pipe:1",
    ).stdout


def speech(path, second=0):
    return process(
        "ffmpeg",
        "-ss",
        str(second),
        *inputs(path),
        "-vn",
        "-sn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-t",
        "300",
        "-f",
        "wav",
        "pipe:1",
    ).stdout


def compress(path, out, kind, codec, maximum):
    if kind == "photo":
        if codec == "webp":
            options = ["-c:v", "libwebp", "-quality", "87", "-f", "webp"]
        elif codec == "avif":
            options = [
                "-c:v",
                "libaom-av1",
                "-crf",
                "25",
                "-cpu-used",
                "7",
                "-still-picture",
                "1",
                "-f",
                "avif",
            ]
        else:
            raise ValueError("codec")
    elif codec in ("av1", "hevc"):
        options = [
            "-map",
            "0",
            "-c:a",
            "copy",
            "-c:v",
            "libsvtav1" if codec == "av1" else "libx265",
            "-crf",
            "27",
            "-preset",
            "8" if codec == "av1" else "fast",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
        ]
    else:
        raise ValueError("codec")
    process(
        "ffmpeg",
        *inputs(path),
        "-threads",
        "2",
        "-fs",
        str(maximum),
        *options,
        "-y",
        out,
        timeout=600,
    )
    process("ffmpeg", "-xerror", *inputs(out), "-map", "0", "-f", "null", "-", timeout=300)
    if kind == "video":
        before, after = probe(path), probe(out)
        keys = ["codec_type", "width", "height", "avg_frame_rate"]
        if abs(before["seconds"] - after["seconds"]) > 0.08 or [
            [s.get(k) for k in keys] for s in before["streams"]
        ] != [[s.get(k) for k in keys] for s in after["streams"]]:
            raise ValueError("streams")
    result = process(
        "ffmpeg",
        *inputs(out),
        *inputs(path),
        "-lavfi",
        "ssim" if kind == "photo" else "libvmaf=n_threads=2",
        "-f",
        "null",
        "-",
        timeout=300,
    )
    pattern = rb"All:([0-9.]+)" if kind == "photo" else rb"VMAF score: ([0-9.]+)"
    match = re.search(pattern, result.stderr)
    if not match:
        raise ValueError("quality")
    score = float(match[1])
    ratio = out.stat().st_size / path.stat().st_size
    return {
        "codec": codec,
        "bytes": out.stat().st_size,
        "ratio": ratio,
        "score": score,
        "passed": ratio <= 0.85 and score >= (0.98 if kind == "photo" else 95),
    }
