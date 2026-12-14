"""Validate the decoded output of a single-video, single-audio MP4 export."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from fractions import Fraction


ENV = dict(os.environ, LC_ALL="C")


def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True, env=ENV, timeout=600)
    if result.returncode:
        raise ValueError(f"{argv[0]} exited {result.returncode}: {result.stderr.strip()[-1500:]}")
    return result


def probe(path, *args):
    return json.loads(run(["ffprobe", "-v", "error", *args, "-of", "json", str(path)]).stdout)


def validate(path, spec):
    fields = {
        "width": int, "height": int, "frames": int, "fps": Fraction,
        "sample_rate": int, "channels": int,
        "lufs_tolerance": float, "max_av_offset_ms": float,
    }
    for key, convert in fields.items():
        value = spec[key]
        if convert is int and type(value) is not int:
            raise ValueError(f"{key} must be an integer")
        if not math.isfinite(float(convert(value))) or convert(value) <= 0:
            raise ValueError(f"{key} must be finite and positive")
    for key in ("target_lufs", "max_true_peak_dbtp"):
        if not math.isfinite(float(spec[key])):
            raise ValueError(f"{key} must be finite")

    checks = []

    def check(name, actual, expected, passed):
        checks.append(dict(name=name, actual=actual, expected=expected, passed=bool(passed)))

    streams = probe(path, "-show_streams")["streams"]
    videos = [s for s in streams if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]]
    audios = [s for s in streams if s["codec_type"] == "audio"]
    check("stream_layout", [len(videos), len(audios)], [1, 1], len(videos) == len(audios) == 1)
    if not checks[-1]["passed"]:
        return checks
    v, a = videos[0], audios[0]
    for name in ("width", "height", "pix_fmt", "color_space", "color_range",
                 "color_transfer", "color_primaries"):
        if name in spec:
            check(name, v.get(name), spec[name], v.get(name) == spec[name])
    for name, actual in (("video_codec", v["codec_name"]), ("audio_codec", a["codec_name"]),
                         ("sample_rate", int(a["sample_rate"])), ("channels", a["channels"])):
        if name in spec:
            check(name, actual, spec[name], actual == spec[name])

    fps = Fraction(spec["fps"])
    period = 1 / fps
    time_base = Fraction(v["time_base"])
    frames = probe(path, "-select_streams", str(v["index"]), "-show_frames", "-show_entries",
                   "frame=best_effort_timestamp").get("frames", [])
    check("decoded_frames", len(frames), spec["frames"], len(frames) == spec["frames"])
    pts = [int(f["best_effort_timestamp"]) * time_base for f in frames if "best_effort_timestamp" in f]
    # Compare successive display timestamps with a one-tick allowance for rounding.
    deltas = [end - start for start, end in zip(pts, pts[1:])]
    deviations = sum(delta <= 0 or abs(delta - period) > time_base for delta in deltas)
    bad_pts = deviations + len(frames) - len(pts)
    check("frame_cadence", bad_pts, 0, bool(pts) and bad_pts == 0)

    def offset(name, seconds):
        actual = round(float(abs(seconds) * 1000), 6)
        limit = float(spec["max_av_offset_ms"])
        check(name, actual, {"max_ms": limit}, actual <= limit)

    timing = [a.get("start_pts"), a.get("duration_ts"), a.get("time_base")]
    if pts and all(value is not None for value in timing):
        base = Fraction(timing[2])
        audio_start = int(timing[0]) * base
        audio_end = audio_start + int(timing[1]) * base
        offset("av_start_offset_ms", audio_start - pts[0])
        offset("av_end_offset_ms", audio_end - (pts[-1] + period))
    else:
        check("av_timing", None, "video PTS and audio stream timing", False)

    try:
        run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
             "-map", f"0:{v['index']}", "-map", f"0:{a['index']}", "-f", "null", "-"])
    except ValueError as exc:
        check("full_decode", str(exc), "no decode errors", False)
        return checks
    check("full_decode", "clean", "clean", True)
    log = run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path),
               "-map", f"0:{a['index']}", "-af", "loudnorm=print_format=json", "-f", "null", "-"]).stderr
    match = re.search(r'\{\s*"input_i"[^}]*\}', log, re.DOTALL)
    if not match:
        raise ValueError("FFmpeg did not emit loudness measurements")
    stats = json.loads(match[0])
    lufs, peak = float(stats["input_i"]), float(stats["input_tp"])
    target, tolerance = float(spec["target_lufs"]), float(spec["lufs_tolerance"])
    maximum = float(spec["max_true_peak_dbtp"])
    check("integrated_lufs", lufs if math.isfinite(lufs) else None,
          {"target": target, "tolerance": tolerance}, math.isfinite(lufs) and abs(lufs - target) <= tolerance)
    check("true_peak_dbtp", peak if math.isfinite(peak) else None,
          {"max": maximum}, math.isfinite(peak) and peak <= maximum)
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()
    try:
        path = args.media.resolve(strict=True)
        if not path.is_file():
            raise ValueError("media must be a regular file")
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            raise ValueError("profile must be a JSON object")
        checks = validate(path, profile)
        with path.open("rb") as media:
            sha256 = hashlib.sha256()
            for block in iter(lambda: media.read(1024 * 1024), b""):
                sha256.update(block)
            digest = sha256.hexdigest()
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, subprocess.TimeoutExpired) as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}))
        else:
            print(f"ERROR {exc}", file=sys.stderr)
        return 2
    passed = all(check["passed"] for check in checks)
    if args.json:
        print(json.dumps({"status": "pass" if passed else "fail", "sha256": digest, "checks": checks},
                         indent=2, allow_nan=False))
    else:
        for check in checks:
            print(f"{'PASS' if check['passed'] else 'FAIL'} {check['name']}: {check['actual']}")
        print(f"{'PASS' if passed else 'FAIL'} {path.name}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
