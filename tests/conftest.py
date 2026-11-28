"""Shared fixtures. All test media is generated synthetically with FFmpeg (lavfi)."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def make_media(path: Path, *, size="320x240", rate=25, duration=2.0, audio=True,
               extra_out: list[str] | None = None, vcodec="libx264", pix_fmt="yuv420p",
               channels=2, metadata: dict | None = None) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
           "-i", f"testsrc2=size={size}:rate={rate}:duration={duration}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}"]
    cmd += ["-c:v", vcodec, "-pix_fmt", pix_fmt]
    if audio:
        cmd += ["-c:a", "aac", "-ac", str(channels)]
    for k, v in (metadata or {}).items():
        cmd += ["-metadata", f"{k}={v}"]
    cmd += (extra_out or []) + [str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def sample(media_dir) -> Path:
    return make_media(media_dir / "sample.mp4",
                      metadata={"title": "Sample", "artist": "Test Author", "copyright": "CC-BY test"})


@pytest.fixture(scope="session")
def sample_noaudio(media_dir) -> Path:
    return make_media(media_dir / "silent.mp4", audio=False)


@pytest.fixture(scope="session")
def sample_mono(media_dir) -> Path:
    return make_media(media_dir / "mono.mp4", channels=1)


@pytest.fixture(scope="session")
def sample_hdr(media_dir) -> Path:
    return make_media(media_dir / "hdr.mkv", vcodec="libx265", pix_fmt="yuv420p10le", duration=1.0,
                      extra_out=["-x265-params", "log-level=error", "-color_primaries", "bt2020",
                                 "-color_trc", "smpte2084", "-colorspace", "bt2020nc"])


@pytest.fixture(scope="session")
def sample_long(media_dir) -> Path:
    return make_media(media_dir / "long.mp4", size="1280x720", duration=30.0)
