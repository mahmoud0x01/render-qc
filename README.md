# Render QC

A Python command-line quality gate for finished MP4 exports. It checks the media a reviewer will receive, including the decoded video timeline and the audio after AAC encoding.

## Run the reviewer demo

Requires Python 3.9+ and FFmpeg/ffprobe with libx264 and the loudnorm filter (FFmpeg 5.1+ recommended).

```sh
git clone https://github.com/mahmoud0x01/render-qc.git
cd render-qc
python3 demo.py
```

```text
passing          exit 0  all checks passed
missing-frame    exit 1  decoded_frames, frame_cadence
peak-overshoot   exit 1  true_peak_dbtp
audio-delayed    exit 1  av_end_offset_ms, av_start_offset_ms
silent-audio     exit 1  integrated_lufs, true_peak_dbtp
```

The runner generates five short MP4s, runs the actual CLI and asserts the exact checks that should fail. It returns zero if all five outcomes match. The dropped-frame fixture preserves timestamps to leave a hole in cadence. The peak fixture adds a short gain spike while keeping integrated loudness inside the accepted band on the tested encoders.

## Check an export

```sh
python3 render_qc.py /path/to/coffee.mp4 --profile profiles/howbrief.json --json
```

| Exit | Meaning |
| --- | --- |
| 0 | All checks pass |
| 1 | At least one check fails |
| 2 | Validator could not run, such as a missing FFmpeg binary or malformed profile |

The MP4 profile defines geometry, rational frame rate, expected decoded frames, codec, color tags, audio format and thresholds. Individual frame presentation timestamps are checked against the required period, with one stream time-base tick for rounding. A separate FFmpeg decode treats decode errors as fatal. The JSON report includes media SHA-256, measured values and expectations. An out-of-range start or end offset flags a stream alignment failure. Confirm lip-sync and caption meaning by reviewing the content itself.

The real production case, full set of assets, renderer and QC report are in the [how.brief media skill](https://github.com/mahmoud0x01/howbrief-media-skill). The peak regression was inspired by an encoded AAC export whose true peak exceeded its delivery target after encoding.
