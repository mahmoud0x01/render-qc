"""Generate controlled fixtures, then assert the CLI rejects specific faults."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent


def fixture(path, video_filter, audio_filter, offset="0"):
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x240:rate=30:duration=4",
        "-itsoffset", offset, "-f", "lavfi", "-i", "sine=f=997:r=48000:d=4",
        "-vf", video_filter, "-af", audio_filter, "-fps_mode", "passthrough",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        "-ac", "2", str(path),
    ], check=True)


def main():
    base = "volume=7dB"
    cases = [
        ("passing", "null", base, "0", set()),
        ("missing-frame", "select=not(eq(n\\,60))", base, "0", {"decoded_frames", "frame_cadence"}),
        ("peak-overshoot", "null", base + ",volume=13dB:enable='between(t,2,2.035)'",
         "0", {"true_peak_dbtp"}),
        ("audio-delayed", "null", base, "0.2", {"av_start_offset_ms", "av_end_offset_ms"}),
        ("silent-audio", "null", "volume=0", "0", {"integrated_lufs", "true_peak_dbtp"}),
    ]
    with tempfile.TemporaryDirectory() as temp:
        for name, video, audio, offset, expected in cases:
            path = Path(temp, f"{name}.mp4")
            fixture(path, video, audio, offset)
            result = subprocess.run([sys.executable, str(ROOT / "render_qc.py"), str(path),
                                     "--profile", str(ROOT / "profiles/demo.json"), "--json"],
                                    check=False, capture_output=True, text=True)
            report = json.loads(result.stdout)
            by_name = {c["name"]: c for c in report.get("checks", [])}
            rejected = {key for key, check in by_name.items() if not check["passed"]}
            if rejected != expected or result.returncode != int(bool(expected)):
                raise SystemExit(f"{name}: expected {expected}, got {report}")
            details = ", ".join(sorted(rejected)) or "all checks passed"
            print(f"{name:16s} exit {result.returncode}  {details}", flush=True)


if __name__ == "__main__":
    main()
