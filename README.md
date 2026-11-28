# Video Variation Engine

A local, open-source video processing application for **authorized content
editing, export compatibility and reproducible video quality research**, built
on FFmpeg/FFprobe with Python, NumPy and OpenCV, and an optional Streamlit
interface.

* Every edit is **off/neutral by default**. An empty configuration is a plain re-encode.
* **Sources are never modified or overwritten.** Each export reads the original
  source directly, writes to a hidden temporary file and is renamed only on
  success. The source's SHA-256 is checked again after processing.
* Every export is **validated** (full decode, dimensions, duration, frame rate,
  A/V sync) and recorded in a **JSON report** with settings, the exact FFmpeg
  command, tool versions, hashes and quality metrics.
* Unsupported requests are **reported as errors**. They are never silently ignored.

> **Scope.** A different SHA-256 means only that two files differ byte for byte.
> It does **not** show that the content is perceptually unique, and it does not
> predict how any platform will classify a video. This project does not try to
> defeat duplicate-content detection or platform enforcement systems, and it
> must not be used for that. Process only media you are authorized to edit.

---

## Installation

Requirements: Python ≥ 3.10 and **FFmpeg ≥ 5 with FFprobe** on `PATH` (or
set `VIDENGINE_FFMPEG` / `VIDENGINE_FFPROBE`). For all features, the FFmpeg
build needs `libx264`, `libx265`, `libsvtav1` or `libaom`, `libvpx`, `libopus`,
`librubberband` (pitch shift) and `libzimg` (HDR tone mapping). `libvmaf` is
optional.

```bash
# Debian/Ubuntu
sudo apt install ffmpeg
# macOS
brew install ffmpeg
```

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[gui,test]"        # or: pip install -r requirements.txt
```

Check what your FFmpeg build supports:

```bash
videngine capabilities
```

## Quick start

```bash
./examples/make_sample_media.sh                      # synthetic test media
videngine probe examples/media/sample.mp4 --hash     # inspect with FFprobe
videngine export examples/media/sample.mp4 -o out    # default: MP4/H.264 CRF 20
videngine export examples/media/sample.mp4 -o out --preset webm-vp9
videngine export examples/media/sample.mp4 -o out --config examples/jobs/color-correction.json --name graded
videngine preview examples/media/sample.mp4 --config examples/jobs/color-correction.json --out preview.png
videngine batch examples/batch.json                  # sources × jobs, in parallel
videngine compare examples/media/sample.mp4 out/sample__graded.mp4
videngine gui                                        # http://127.0.0.1:8501
```

Each `export` writes `<source>__<job>.<ext>` and `<source>__<job>.report.json`.
Use `--dry-run` to print the FFmpeg command without running it. `Ctrl+C`
cancels cleanly and removes temporary files.

## Graphical interface

`videngine gui` (or `streamlit run videngine/gui/app.py`) opens a local web UI
with five tabs:

1. **Sources**: drag-and-drop upload or a local path. Shows FFprobe details,
   metadata and chapters.
2. **Edit**: manual controls for every category, all neutral by default, with
   live validation. You can import or export the settings as JSON.
3. **Preview**: a before/after still frame at any timestamp, with frame SSIM
   and PSNR. Temporal and audio edits can't be shown in a still, so they are
   listed instead.
4. **Export**: pick named presets and/or a custom export. Exports run in the
   background with per-export progress and a Cancel button. Results are shown
   in a table, and the JSON report can be downloaded.
5. **Outputs**: download, play or delete outputs. Only files in the output
   folder can be deleted.

Uploaded files are saved to `./workspace/uploads` (an existing upload is never
overwritten). Outputs go to `./workspace/output`. The server binds to
`127.0.0.1` by default.

## Configuration

A job is JSON with optional `edit` and `export` sections. Unknown keys and
out-of-range values are rejected with a message that names the setting.

### Edit controls (units and neutral defaults)

| Category | Setting | Unit / range | Neutral |
|---|---|---|---|
| **color** | `brightness` | additive, −1…1 | 0 |
| | `contrast`, `saturation` | multiplier, 0…3 | 1 |
| | `gamma` | 0.1…10 | 1 |
| | `exposure` | EV stops, −3…3 | 0 |
| | `hue` | degrees, −180…180 | 0 |
| | `temperature` | Kelvin 1000…40000 (6500 = neutral for the filter) | `null` (unchanged) |
| | `tint` | −1 green … +1 magenta | 0 |
| | `red_gain`, `green_gain`, `blue_gain` | 0…2 | 1 |
| | `highlights`, `shadows`, `blacks`, `whites` | −1…1 (tone curve) | 0 |
| **geometry** | `scale_percent` | 10…400 % | 100 |
| | `rotation` | degrees, clockwise. Multiples of 90 rotate the canvas; other angles keep the frame size and fill with black | 0 |
| | `translate_x`, `translate_y` | pixels (+ = right/down), exposed edges are black | 0 |
| | `crop_left/right/top/bottom` | pixels | 0 |
| | `flip_horizontal`, `flip_vertical` | bool | false |
| | `perspective` | corner offsets in px toward the centre (`top_left_x`, …) | `null` (off) |
| | `lens_correction` | `{k1, k2}`, −1…1 | `null` (off) |
| | `aspect_ratio` / `aspect_mode` | `"W:H"` with `pad` (letterbox) or `crop` (centre) | `"original"` |
| **temporal** | `speed` | 0.25…4 × (audio follows automatically, pitch preserved) | 1 |
| | `frame_rate` | fps 1…240 | `null` (original) |
| | `trim_start`, `trim_end` | seconds removed from each end | 0 |
| | `interpolation` / `blending` | motion-interpolated / blended fps conversion | false |
| | `fade_in`, `fade_out` | seconds | 0 |
| **texture** | `blur` | Gaussian σ 0…20 | 0 |
| | `sharpen` | unsharp amount 0…3 | 0 |
| | `grain` | noise strength 0…50 | 0 |
| | `denoise` | hqdn3d strength 0…20 | 0 |
| | `deband`, `deinterlace` | bool (`deband`, `bwdif`) | false |
| | `vignette` | 0…1 | 0 |
| | `lut_file` | path to `.cube/.3dl/.dat/.m3d/.csp` | `null` |
| | `anti_aliasing` | **unsupported**, see below | false |
| **audio** | `gain_db` | −60…24 dB | 0 |
| | `speed` | must equal video speed (or be `null`) | `null` (follows video) |
| | `pitch_semitones` | −12…12 (Rubber Band) | 0 (original pitch) |
| | `eq` | list of `{frequency, gain_db, q}` | `[]` (flat) |
| | `balance` | −1 left … +1 right (stereo) | 0 (centred) |
| | `fade_in`, `fade_out` | seconds | 0 |
| | `normalize` (+ `normalize_target_lufs`) | EBU R128 loudnorm | false (−16 LUFS) |
| | `compress` (+ `compress_threshold_db`, `compress_ratio`) | acompressor | false |
| **metadata** | `preserve` | must stay `true` | true |
| | `preserve_chapters` | bool | true |
| | `set` | overrides for `title`, `description`, `comment`, `language` | `{}` |

Attribution and provenance tags (`artist`, `author`, `copyright`, `composer`,
`license`, `creation_time`) are always copied from the source and cannot be
overridden. For MP4/MOV, `use_metadata_tags` is enabled so that non-standard
keys survive too.

### Export settings

| Setting | Values | Default |
|---|---|---|
| `container` | `mp4`, `mov`, `mkv`, `webm` | `mp4` |
| `video_codec` | `h264`, `h265`, `av1`, `vp9` | `h264` |
| `rate_control` | `crf`, `cbr`, `vbr` (+ `bitrate_kbps`, `max_bitrate_kbps`) | `crf` |
| `crf` | 0–51 (x264/x265), 0–63 (AV1/VP9) | 20 |
| `preset` | `ultrafast` … `placebo` (mapped to each encoder's speed scale) | `medium` |
| `bit_depth` | 8 (`yuv420p`), 10 (`yuv420p10le`) | 8 |
| `resolution` | `original`, `2160p`/`1440p`/`1080p`/`720p`/`480p`/`360p`, or `WxH` (fit + letterbox) | `original` |
| `hdr_policy` | `preserve` (requires 10-bit H.265/AV1/VP9) or `tonemap_sdr` | `preserve` |
| `audio_codec` | `aac`, `opus`, `pcm`, `none` | `aac` |
| `audio_bitrate_kbps` | 32–1536 | 192 |
| `sample_rate` | 44100, 48000, or `null` (source rate if 44.1/48 kHz, else 48 kHz; Opus is always 48 kHz) | `null` |
| `channels` | `original`, `mono`, `stereo`, `5.1` | `original` |
| `faststart` | MP4/MOV moov atom at front | true |

Valid codec/container combinations:

| Container | Video | Audio |
|---|---|---|
| mp4 | h264, h265, av1, vp9 | aac, opus |
| mov | h264, h265 | aac, pcm |
| mkv | h264, h265, av1, vp9 | aac, opus, pcm |
| webm | vp9, av1 | opus |

Colour tags (primaries, transfer, matrix, range) are carried over from the
source. Full-range sources are converted to limited (TV) range for delivery.
HDR sources (PQ/HLG) are either preserved as 10-bit HDR or tone-mapped to
BT.709 SDR on explicit request. Silent HDR→SDR conversion never happens.

### Named presets

`videngine presets` lists them. The built-in presets choose a delivery format
only and apply no creative edits:
`web-h264` (default), `web-h264-720p`, `archive-h265-10bit`, `webm-vp9`,
`av1-mkv`, `edit-master-mov`, `streaming-cbr-1080p`. To add your own, put
JSON files in a directory and pass `--preset-dir DIR` (see
`examples/presets/`). Settings you pass with `--config` are merged over the
preset.

### Batch configuration

```json
{
  "sources": ["media/a.mp4", "media/b.mov"],
  "output_dir": "output",
  "max_workers": 2,
  "threads_per_job": 2,
  "overwrite": false,
  "compute_quality": true,
  "preset_dirs": ["presets"],
  "jobs": [
    {"name": "web", "preset": "web-h264"},
    {"name": "graded", "preset": "web-h264", "edit": {"color": {"contrast": 1.08}}}
  ]
}
```

Relative paths resolve against the config file's directory. The batch workflow
runs in this order:

1. Import and inspect every source with FFprobe, and hash it.
2. Resolve presets and validate every job and every source×job plan, plus
   encoder availability and output collisions, **before encoding anything**.
3. Run up to `max_workers` FFmpeg processes, each limited to
   `threads_per_job` threads, and each reading directly from the original
   source.
4. Validate each output.
5. Write `batch_report.json`. Errors in one export are recorded and the
   batch continues. Cancellation stops running exports and skips queued ones.

## Quality verification

| Check | How |
|---|---|
| Integrity | SHA-256 of source (before and after) and output |
| Playback | full decode with `ffmpeg -xerror -f null` (all streams) |
| Dimensions / frame rate | compared with the exact values the engine predicted |
| Duration | within ±max(0.15 s, 2 frames) |
| A/V sync | start offset ≤ 45 ms (ITU-R BT.1359 detectability; encoder priming ignored), stream end difference ≤ 100 ms |
| SSIM / PSNR | FFmpeg `ssim`/`psnr`, only when frames are aligned with the source |
| VMAF | FFmpeg `libvmaf` if compiled in; otherwise reported as unavailable |

Metrics are computed **only for aligned inputs**: colour, texture, codec and
output-resolution changes keep alignment, while trims, speed, frame-rate,
crop, rotation and similar edits do not. In those cases the report says why
the metrics were skipped, because the numbers would be meaningless. `compare`
scales the distorted file to the reference resolution when the aspect ratios
match.

## Unsupported features (reported, not ignored)

| Feature | Behaviour |
|---|---|
| `texture.anti_aliasing` | Error. No suitable filter in standard FFmpeg builds (`nnedi` needs an external weights file). |
| `audio.speed` ≠ video speed | Error. It would break A/V synchronization. |
| Opus at 44.1 kHz | Error. Opus output is 48 kHz. |
| CBR with SVT-AV1 | Error. Use CRF or VBR (libaom supports CBR if installed). |
| VMAF without `libvmaf` | Reported as unavailable in the report and the UI. |
| HDR mastering-display metadata (ST 2086 / MaxCLL) | Transfer/primaries tags are preserved. Static mastering metadata is not, and the report adds a note. |
| Subtitle / data streams | Not carried over (`-sn -dn`). Only the first video and audio streams are processed. |

## Project layout

```
videngine/
  config.py     settings dataclasses, neutral defaults, strict validation
  codecs.py     codec/container matrix, encoder selection and arguments
  probe.py      FFprobe wrapper
  filters.py    edit settings → FFmpeg filter graphs (+ exact expected geometry)
  pipeline.py   single-source export: safe paths, progress, cancellation, temp cleanup
  verify.py     post-export validation
  quality.py    SHA-256, SSIM, PSNR, VMAF, alignment checks, frame metrics
  preview.py    before/after stills (FFmpeg + OpenCV)
  batch.py      batch manager and JSON reports
  presets.py    built-in and user presets
  tools.py      FFmpeg discovery, capabilities, tool versions
  cli.py        command-line interface
  gui/app.py    Streamlit interface
tests/          pytest suite (synthetic media generated on the fly)
examples/       presets, job and batch configurations, sample-media script
```

## Tests

```bash
python -m pytest -q
```

The tests generate synthetic media with FFmpeg's `testsrc2` and `sine` sources,
so no third-party footage is needed. They cover: config validation, the
codec/container matrix, filter construction, real exports for every codec,
container, bit depth and rate-control mode, all edit categories, HDR
preserve/tone-map, LUT paths with special characters, metadata preservation,
source protection (including symlinks), overwrite rules, cancellation and
temp-file cleanup, FFmpeg failure handling, quality metrics and alignment,
previews, parallel batches, batch cancellation, the CLI, the Streamlit app
(via `streamlit.testing`) and every shipped example configuration.

## Security notes

* FFmpeg is always called with argument lists (`subprocess` with no shell).
  Paths and metadata are never interpolated into a shell string. Filter option
  values such as LUT paths are escaped for FFmpeg's filtergraph syntax.
* Inputs are validated before any processing starts. Output paths are checked
  so that they never resolve to a source file.
* The GUI listens on localhost only, unless you pass `--address`.

## License

The original project code is MIT-licensed (see `LICENSE`). Third-party
dependencies and their licenses are listed in `THIRD_PARTY_LICENSES.md`.
