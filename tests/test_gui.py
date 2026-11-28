"""Smoke tests for the Streamlit interface using Streamlit's AppTest harness."""

import time
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")
APP = str(Path(__file__).resolve().parents[1] / "videngine" / "gui" / "app.py")


def test_app_renders_and_exports(sample, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    at = st_testing.AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert any("Video Variation Engine" in t.value for t in at.title)
    # add a local source through the path input
    at.text_input[0].input(str(sample))
    next(b for b in at.button if b.label == "Add path").click().run()
    assert not at.exception and "sample.mp4" in at.markdown[0].value
    # neutral edits are valid; then change saturation and confirm the JSON changes
    assert any("neutral" in s.value for s in at.success)
    next(s for s in at.slider if s.label.startswith("Saturation")).set_value(0.5).run()
    assert any("valid" in s.value for s in at.success)
    assert at.session_state["edit"] == {"color": {"saturation": 0.5}}
    # start an export and wait for the background batch to finish
    next(b for b in at.button if b.label == "Start export").click().run()
    run = at.session_state["run"]
    for _ in range(120):
        if run["done"]:
            break
        time.sleep(0.5)
    assert run["error"] is None and run["report"]["summary"]["ok"] == 1
    out = tmp_path / "workspace" / "output" / "sample__web-h264.mp4"
    assert out.is_file()
    at.run()
    assert not at.exception


def test_invalid_edit_shows_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    at = st_testing.AppTest.from_file(APP, default_timeout=60).run()
    next(c for c in at.checkbox if c.label == "Anti-aliasing").check().run()
    assert any("anti_aliasing" in e.value for e in at.error)
