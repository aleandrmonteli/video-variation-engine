import json
import threading
from pathlib import Path

import pytest

from videngine import pipeline, quality
from videngine.config import load_job
from videngine.errors import CancelledError, ProcessingError, SourceProtectionError
from videngine.probe import probe, stream_durations


def run(src, out_dir, data, **kw):
    return pipeline.export(src, load_job(data), out_dir, threads=2, **kw)


def assert_ok(r):
    failed = [c for c in r["validation"]["checks"] if not c["passed"]]
    assert r["status"] == "ok", failed


def test_default_export_and_report(sample, tmp_path):
    before = quality.sha256_file(sample)
    r = run(sample, tmp_path, {"name": "plain"})
    assert_ok(r)
    out = Path(r["output"])
    assert out.name == "sample__plain.mp4" and out.is_file()
    assert r["source_unchanged"] and quality.sha256_file(sample) == before
    assert r["output_sha256"] == quality.sha256_file(out)
    assert "do not establish" in r["hash_note"]
    q = r["quality"]
    assert q["aligned"] and q["metrics"]["ssim"]["value"] > 0.98
    assert q["metrics"]["psnr"]["value"] > 35
    assert q["metrics"]["vmaf"]["value"] is not None or "libvmaf" in q["metrics"]["vmaf"]["error"]
    # attribution metadata preserved
    tags = probe(out).tags
    assert tags["artist"] == "Test Author" and tags["copyright"] == "CC-BY test"
    assert not list(tmp_path.glob(".*partial*"))
    json.dumps(r)  # report must be serialisable


@pytest.mark.parametrize("export", [
    {"container": "mkv", "video_codec": "h265", "bit_depth": 10, "audio_codec": "opus"},
    {"container": "webm", "video_codec": "vp9", "audio_codec": "opus", "preset": "ultrafast"},
    {"container": "mkv", "video_codec": "av1", "audio_codec": "opus", "preset": "ultrafast", "crf": 40},
    {"container": "mov", "video_codec": "h264", "audio_codec": "pcm"},
    {"container": "mp4", "video_codec": "h264", "rate_control": "cbr", "bitrate_kbps": 800},
    {"container": "mp4", "video_codec": "h265", "rate_control": "vbr", "bitrate_kbps": 600},
    {"container": "webm", "video_codec": "vp9", "rate_control": "vbr", "bitrate_kbps": 500, "audio_codec": "none"},
    {"container": "mp4", "video_codec": "h264", "bit_depth": 10, "sample_rate": 44100, "channels": "mono"},
])
def test_codec_matrix_exports(sample, tmp_path, export):
    r = run(sample, tmp_path, {"name": "m", "export": export})
    assert_ok(r)
    info = probe(r["output"])
    v = info.primary_video
    expected_codec = {"h264": "h264", "h265": "hevc", "av1": "av1", "vp9": "vp9"}[export["video_codec"]]
    assert v.codec == expected_codec
    assert v.bit_depth == export.get("bit_depth", 8)
    if export.get("audio_codec") == "none":
        assert not info.audio
    if export.get("sample_rate"):
        assert info.primary_audio.sample_rate == 44100 and info.primary_audio.channels == 1


def test_geometry_and_temporal_export(sample, tmp_path):
    r = run(sample, tmp_path, {"name": "gt", "edit": {
        "geometry": {"rotation": 90, "scale_percent": 50},
        "temporal": {"speed": 2.0, "trim_start": 0.4, "frame_rate": 30, "fade_in": 0.2}}})
    assert_ok(r)
    info = probe(r["output"])
    assert (info.primary_video.width, info.primary_video.height) == (120, 160)
    assert info.duration == pytest.approx(0.8, abs=0.1)
    assert r["quality"]["aligned"] is False


def test_slow_motion_interpolation_av_sync(sample, tmp_path):
    r = run(sample, tmp_path, {"name": "slow", "edit": {"temporal": {
        "speed": 0.5, "frame_rate": 30, "interpolation": True}}})
    assert_ok(r)
    v, a = stream_durations(r["output"])
    assert v == pytest.approx(4.0, abs=0.15) and abs(v - a) < 0.1


def test_color_texture_audio_export(sample, tmp_path):
    r = run(sample, tmp_path, {"name": "cta", "edit": {
        "color": {"brightness": 0.05, "contrast": 1.1, "saturation": 1.3, "temperature": 5000,
                  "highlights": -0.2, "red_gain": 1.1},
        "texture": {"denoise": 2, "sharpen": 0.6, "vignette": 0.3, "deband": True},
        "audio": {"gain_db": -6, "pitch_semitones": -2, "fade_in": 0.3, "fade_out": 0.3,
                  "balance": 0.4, "eq": [{"frequency": 3000, "gain_db": -3, "q": 2}],
                  "compress": True, "normalize": True}}})
    assert_ok(r)
    q = r["quality"]
    assert q["aligned"] and q["metrics"]["ssim"]["value"] < 0.99   # visible change, still aligned


def test_lut_with_awkward_path(sample, tmp_path):
    lut_dir = tmp_path / "luts"
    lut_dir.mkdir()
    lut = lut_dir / "my lut, v1 'x':y.cube"
    lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(
        f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n")
    r = run(sample, tmp_path, {"name": "lut", "edit": {"texture": {"lut_file": str(lut)}}})
    assert_ok(r)
    assert r["quality"]["metrics"]["ssim"]["value"] > 0.98   # identity LUT


def test_metadata_override_keeps_attribution(sample, tmp_path):
    r = run(sample, tmp_path, {"name": "meta", "edit": {"metadata": {"set": {"title": "New"}}}})
    tags = probe(r["output"]).tags
    assert tags["title"] == "New" and tags["copyright"] == "CC-BY test"


def test_hdr_preserve_and_tonemap(sample_hdr, tmp_path):
    r = run(sample_hdr, tmp_path, {"name": "keep", "export": {
        "container": "mkv", "video_codec": "h265", "bit_depth": 10, "preset": "ultrafast"}})
    assert_ok(r)
    v = probe(r["output"]).primary_video
    assert v.color_transfer == "smpte2084" and v.bit_depth == 10
    r = run(sample_hdr, tmp_path, {"name": "sdr", "export": {"hdr_policy": "tonemap_sdr"}})
    assert_ok(r)
    v = probe(r["output"]).primary_video
    assert v.color_transfer == "bt709" and v.bit_depth == 8


def test_never_overwrites_source(sample, tmp_path):
    job = load_job({"name": "x"})
    with pytest.raises(SourceProtectionError):
        pipeline.guard_output(sample, sample, overwrite=True)
    # An existing output path that resolves to the source (symlink) is refused even with overwrite
    link = tmp_path / "sample__x.mp4"
    link.symlink_to(sample)
    with pytest.raises(SourceProtectionError, match="source"):
        pipeline.export(sample, job, tmp_path, overwrite=True)
    assert link.is_symlink() and quality.sha256_file(sample) == quality.sha256_file(link)


def test_existing_output_requires_overwrite(sample, tmp_path):
    run(sample, tmp_path, {"name": "dup"})
    with pytest.raises(SourceProtectionError, match="already exists"):
        run(sample, tmp_path, {"name": "dup"})
    assert run(sample, tmp_path, {"name": "dup"}, overwrite=True)["status"] == "ok"


def test_cancellation_cleans_temp(sample_long, tmp_path):
    cancel = threading.Event()
    seen = []
    def prog(f, m):
        seen.append(f)
        if f > 0.05:
            cancel.set()
    with pytest.raises(CancelledError):
        run(sample_long, tmp_path, {"name": "c", "export": {"preset": "slow"}},
            progress=prog, cancel=cancel)
    assert not list(tmp_path.iterdir())
    assert any(0 < f < 1 for f in seen)


def test_ffmpeg_failure_is_reported_and_cleaned(sample, tmp_path, monkeypatch):
    real = pipeline.build_command
    def broken(*a, **k):
        cmd = real(*a, **k)
        cmd[cmd.index("-vf") + 1] = "nosuchfilter"
        return cmd
    monkeypatch.setattr(pipeline, "build_command", broken)
    with pytest.raises(ProcessingError, match="FFmpeg failed"):
        run(sample, tmp_path, {"name": "bad"})
    assert not list(tmp_path.iterdir())


def test_no_audio_source(sample_noaudio, tmp_path):
    r = run(sample_noaudio, tmp_path, {"name": "na"})
    assert_ok(r)
    assert not probe(r["output"]).audio


def test_command_uses_argument_list(sample, tmp_path):
    job = load_job({"name": "cmd", "edit": {"metadata": {"set": {"title": "a; rm -rf /"}}}})
    from videngine.filters import build_plan
    info = probe(sample)
    cmd = pipeline.build_command(sample, info, job, build_plan(info, job.edit, job.export),
                                 tmp_path / "o.mp4")
    assert isinstance(cmd, list) and "title=a; rm -rf /" in cmd
