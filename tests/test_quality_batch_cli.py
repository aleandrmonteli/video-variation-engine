import json
import threading
from pathlib import Path

import numpy as np
import pytest

from videngine import batch, cli, quality
from videngine.config import ConfigError
from videngine.preview import render_preview
from videngine.config import load_job
from conftest import make_media


def test_sha256_known_value(tmp_path):
    f = tmp_path / "x"
    f.write_bytes(b"abc")
    assert quality.sha256_file(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_compare_identical_and_misaligned(sample, tmp_path):
    r = quality.compare(sample, sample, metrics=("ssim", "psnr"))
    assert r["aligned"] and r["metrics"]["ssim"]["value"] == pytest.approx(1.0)
    assert r["metrics"]["psnr"]["value"] == float("inf")
    short = make_media(tmp_path / "short.mp4", duration=1.0)
    r = quality.compare(sample, short)
    assert not r["aligned"] and r["metrics"] == {} and "durations" in r["alignment_reason"]


def test_compare_scales_resolution(sample, tmp_path):
    big = make_media(tmp_path / "big.mp4", size="640x480")
    r = quality.compare(sample, big, metrics=("ssim",))
    assert r["aligned"] and "scaled" in r["note"]


def test_vmaf_reported_not_hidden(sample):
    r = quality.compare(sample, sample, metrics=("vmaf",))
    m = r["metrics"]["vmaf"]
    if quality.vmaf_available():
        assert m["value"] > 90
    else:
        assert m["value"] is None and "libvmaf" in m["error"]


def test_frame_metrics():
    a = np.random.default_rng(0).integers(0, 255, (64, 64, 3), dtype=np.uint8)
    assert quality.frame_psnr(a, a) == float("inf")
    assert quality.frame_ssim(a, a) == pytest.approx(1.0)
    b = np.clip(a.astype(int) + 20, 0, 255).astype(np.uint8)
    assert quality.frame_psnr(a, b) < 30 and quality.frame_ssim(a, b) < 1


def test_preview(sample, tmp_path):
    job = load_job({"edit": {"color": {"saturation": 0}, "geometry": {"flip_horizontal": True},
                             "temporal": {"speed": 2}}})
    r = render_preview(sample, job.edit, job.export, 1.0, tmp_path / "p.png")
    assert Path(r["path"]).is_file() and "speed" in r["omitted"]
    after = r["after"]
    assert np.allclose(after[..., 0], after[..., 1], atol=6)   # desaturated -> grey
    assert r["side_by_side"].shape[1] > after.shape[1] * 2 - 10


def batch_cfg(tmp_path, sources, **kw):
    data = {"sources": [str(s) for s in sources], "output_dir": str(tmp_path / "out"),
            "jobs": [{"name": "h264", "preset": "web-h264"},
                     {"name": "vp9", "preset": "webm-vp9", "export": {"preset": "ultrafast"}},
                     {"name": "bw", "edit": {"color": {"saturation": 0}}}],
            "max_workers": 3, "threads_per_job": 1}
    data.update(kw)
    return batch.load_batch(data)


def test_batch_parallel(sample, sample_noaudio, tmp_path):
    events = []
    lock = threading.Lock()
    def prog(tid, f, m):
        with lock:
            events.append((tid, f))
    runner = batch.BatchRunner(batch_cfg(tmp_path, [sample, sample_noaudio]), progress=prog)
    rep = runner.run()
    assert rep["summary"]["ok"] == 6, [r.get("error") for r in rep["results"]]
    assert [r["job"] for r in rep["results"]] == ["h264", "vp9", "bw"] * 2
    assert len(list((tmp_path / "out").glob("*.*"))) == 6
    assert {tid for tid, f in events if f == 1.0} == {f"{s.name}:{j}" for s in (sample, sample_noaudio)
                                                      for j in ("h264", "vp9", "bw")}
    assert rep["tool_versions"]["ffmpeg"].startswith("ffmpeg")
    p = batch.write_report(rep, tmp_path / "rep.json")
    assert json.loads(p.read_text())["summary"]["ok"] == 6


def test_batch_preflight_validation(sample, tmp_path):
    with pytest.raises(ConfigError, match="unique"):
        batch.BatchRunner(batch.load_batch({"sources": [str(sample)], "jobs": [{"name": "a"}, {"name": "a"}]}))
    with pytest.raises(ConfigError, match="not found"):
        batch.BatchRunner(batch.load_batch({"sources": ["/nope.mp4"], "jobs": [{"name": "a"}]}))
    with pytest.raises(ConfigError, match="not supported"):
        batch.BatchRunner(batch.load_batch({"sources": [str(sample)], "jobs": [
            {"name": "a", "export": {"container": "webm"}}]}))


def test_batch_cancel(sample_long, tmp_path):
    runner = None
    def prog(tid, f, m):
        if f > 0.02:
            runner.cancel()
    cfg = batch.load_batch({"sources": [str(sample_long)], "output_dir": str(tmp_path / "o"),
                            "jobs": [{"name": "a", "export": {"preset": "slow"}},
                                     {"name": "b", "export": {"preset": "slow"}},
                                     {"name": "c", "export": {"preset": "slow"}}],
                            "max_workers": 1})
    runner = batch.BatchRunner(cfg, progress=prog)
    rep = runner.run()
    assert rep["summary"]["cancelled"] == 3
    assert not list((tmp_path / "o").iterdir())


def test_cli_end_to_end(sample, tmp_path, capsys):
    assert cli.main(["presets"]) == 0
    assert "web-h264" in capsys.readouterr().out
    assert cli.main(["probe", str(sample), "--hash"]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"]
    cfg = tmp_path / "job.json"
    cfg.write_text(json.dumps({"edit": {"color": {"contrast": 1.2}}}))
    out = tmp_path / "out"
    assert cli.main(["export", str(sample), "-o", str(out), "--preset", "web-h264",
                     "--config", str(cfg), "--name", "cli"]) == 0
    rep = json.loads((out / "sample__cli.report.json").read_text())
    assert rep["results"][0]["settings"]["edit"]["color"]["contrast"] == 1.2
    assert cli.main(["export", str(sample), "-o", str(out), "--dry-run", "--name", "dry"]) == 0
    assert "command" in capsys.readouterr().out and not (out / "sample__dry.mp4").exists()
    assert cli.main(["compare", str(sample), str(out / "sample__cli.mp4"), "--metrics", "psnr"]) == 0
    assert '"identical_bytes": false' in capsys.readouterr().out
    assert cli.main(["preview", str(sample), "--out", str(tmp_path / "p.png")]) == 0
    assert cli.main(["capabilities"]) == 0
    capsys.readouterr()
    bad = tmp_path / "bad.json"
    bad.write_text('{"export": {"container": "webm"}}')
    assert cli.main(["export", str(sample), "-o", str(out), "--config", str(bad)]) == 1
    assert "not supported in webm" in capsys.readouterr().err


def test_cli_batch(sample, tmp_path):
    cfg = tmp_path / "b.json"
    cfg.write_text(json.dumps({"sources": [str(sample)], "output_dir": "out",
                               "jobs": [{"name": "a"}]}))
    assert cli.main(["batch", str(cfg)]) == 0
    assert (tmp_path / "out" / "batch_report.json").is_file()
