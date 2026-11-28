"""Every shipped example configuration must remain valid."""

from pathlib import Path

import pytest

from videngine import batch, presets
from videngine.config import load_job, load_json

EX = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize("path", sorted((EX / "jobs").glob("*.json")), ids=lambda p: p.name)
def test_example_jobs_valid(path):
    load_job(load_json(path))


@pytest.mark.parametrize("name", sorted(p.stem for p in (EX / "presets").glob("*.json")))
def test_example_presets_valid(name):
    presets.build_job("x", name, preset_dirs=[EX / "presets"])


def test_example_batch_parses():
    cfg = batch.load_batch(load_json(EX / "batch.json"), EX)
    assert cfg.output_dir.endswith("output") and len(cfg.jobs) == 5
    for spec in cfg.jobs:
        presets.build_job(spec.name, spec.preset, {"edit": spec.edit, "export": spec.export},
                          [Path(d) for d in cfg.preset_dirs])
