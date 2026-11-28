# Third-party dependencies

The MIT license in `LICENSE` covers only this project's original code. The
project calls or imports the following third-party software, each under its own
license. Nothing from these projects is bundled in this repository.

| Dependency | How it is used | License |
|---|---|---|
| [FFmpeg / FFprobe](https://ffmpeg.org/legal.html) | External executables invoked by subprocess | LGPL-2.1+; builds with `--enable-gpl` (e.g. with libx264/libx265) are GPL-2.0+ |
| [x264](https://www.videolan.org/developers/x264.html) (via FFmpeg) | H.264 encoding | GPL-2.0+ |
| [x265](https://www.x265.org/) (via FFmpeg) | H.265/HEVC encoding | GPL-2.0+ |
| [SVT-AV1](https://gitlab.com/AOMediaCodec/SVT-AV1) / [libaom](https://aomedia.googlesource.com/aom/) (via FFmpeg) | AV1 encoding | BSD-3-Clause-Clear / BSD-2-Clause, plus AOM patent license |
| [libvpx](https://chromium.googlesource.com/webm/libvpx) (via FFmpeg) | VP9 encoding | BSD-3-Clause |
| [libopus](https://opus-codec.org/license/) (via FFmpeg) | Opus audio | BSD-3-Clause |
| [Rubber Band](https://breakfastquay.com/rubberband/) (via FFmpeg) | Pitch shifting | GPL-2.0+ (commercial license available) |
| [zimg](https://github.com/sekrit-twc/zimg) (via FFmpeg `zscale`) | HDR→SDR tone mapping | WTFPL |
| [libvmaf](https://github.com/Netflix/vmaf) (optional, via FFmpeg) | VMAF metric | BSD-2-Clause-Patent |
| [NumPy](https://numpy.org/) | Frame arithmetic | BSD-3-Clause |
| [OpenCV](https://opencv.org/license/) (`opencv-python-headless`) | Preview composition, frame SSIM | Apache-2.0 (wheels also bundle FFmpeg under LGPL) |
| [Streamlit](https://github.com/streamlit/streamlit) (optional) | Graphical interface | Apache-2.0 |
| [pytest](https://docs.pytest.org/) (tests only) | Automated tests | MIT |

Codec availability and licensing depend on the FFmpeg build you install. If you
redistribute FFmpeg together with this project, follow FFmpeg's license
obligations for the configuration you ship. Patent licensing for H.264/H.265 is
your responsibility in jurisdictions where it applies.
