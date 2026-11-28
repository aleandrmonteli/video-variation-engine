"""Batch manager: many sources x many jobs, with parallelism limits and cancellation."""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import pipeline, presets, quality, tools
from .config import ConfigError, JobConfig, from_dict
from .errors import CancelledError, EngineError
from .probe import probe

BatchProgress = Callable[[str, float, str], None]  # (task_id, fraction, message)


@dataclass
class BatchJobSpec:
    name: str
    preset: Optional[str] = None
    edit: dict = field(default_factory=dict)
    export: dict = field(default_factory=dict)


@dataclass
class BatchConfig:
    sources: list[str]
    jobs: list[BatchJobSpec]
    output_dir: str = "output"
    max_workers: int = 2
    threads_per_job: int = 2
    overwrite: bool = False
    compute_quality: bool = True
    preset_dirs: list[str] = field(default_factory=list)

    def validate(self) -> list[JobConfig]:
        if not self.sources:
            raise ConfigError("batch.sources must list at least one file")
        if not self.jobs:
            raise ConfigError("batch.jobs must list at least one job")
        cpu = os.cpu_count() or 1
        if not (1 <= self.max_workers <= max(1, cpu * 2)):
            raise ConfigError(f"batch.max_workers must be within 1..{max(1, cpu * 2)}")
        if not (1 <= self.threads_per_job <= 64):
            raise ConfigError("batch.threads_per_job must be within 1..64")
        names = [j.name for j in self.jobs]
        if len(set(names)) != len(names):
            raise ConfigError("batch.jobs names must be unique")
        for s in self.sources:
            if not Path(s).is_file():
                raise ConfigError(f"batch.sources: file not found: {s}")
        stems = [Path(s).stem for s in self.sources]
        if len(set(stems)) != len(stems):
            raise ConfigError("batch.sources must have unique file names (outputs are named after them)")
        return [presets.build_job(j.name, j.preset, {"edit": j.edit, "export": j.export},
                                  [Path(d) for d in self.preset_dirs]) for j in self.jobs]


def load_batch(data: dict, base_dir: Path | None = None) -> BatchConfig:
    cfg = from_dict(BatchConfig, data, "batch")
    if base_dir:  # resolve relative paths against the config file location
        cfg.sources = [str((base_dir / s) if not Path(s).is_absolute() else s) for s in cfg.sources]
        if not Path(cfg.output_dir).is_absolute():
            cfg.output_dir = str(base_dir / cfg.output_dir)
        cfg.preset_dirs = [str((base_dir / d) if not Path(d).is_absolute() else d) for d in cfg.preset_dirs]
    return cfg


class BatchRunner:
    def __init__(self, config: BatchConfig, progress: Optional[BatchProgress] = None):
        self.config = config
        self.jobs = config.validate()
        self.progress = progress
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> dict:
        cfg = self.config
        out_dir = Path(cfg.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        started = time.time()
        sources = [Path(s) for s in cfg.sources]

        # 1) Import + inspect every source once, record hashes before processing.
        src_records = {}
        for s in sources:
            info = probe(s)
            src_records[str(s)] = {"info": info, "sha256": quality.sha256_file(s)}

        # 2) Pre-flight: validate every plan before encoding anything.
        from .filters import build_plan
        for s in sources:
            for job in self.jobs:
                build_plan(src_records[str(s)]["info"], job.edit, job.export)
                pipeline.guard_output(s, pipeline.output_path_for(s, job, out_dir),
                                      cfg.overwrite, sources)

        # 3) Process each export directly from the original source.
        tasks = [(s, j) for s in sources for j in self.jobs]
        results: list[dict] = [{}] * len(tasks)

        def work(src: Path, job: JobConfig) -> dict:
            tid = f"{src.name}:{job.name}"
            if self.cancel_event.is_set():
                return {"job": job.name, "source": str(src), "status": "cancelled"}
            cb = (lambda f, m: self.progress(tid, f, m)) if self.progress else None
            try:
                return pipeline.export(
                    src, job, out_dir, threads=cfg.threads_per_job, overwrite=cfg.overwrite,
                    compute_quality=cfg.compute_quality, protected=sources, progress=cb,
                    cancel=self.cancel_event, source_info=src_records[str(src)]["info"],
                    source_sha256=src_records[str(src)]["sha256"])
            except CancelledError:
                return {"job": job.name, "source": str(src), "status": "cancelled"}
            except EngineError as e:
                return {"job": job.name, "source": str(src), "status": "error", "error": str(e)}
            except Exception as e:  # unexpected: keep the batch going, record traceback
                return {"job": job.name, "source": str(src), "status": "error", "error": repr(e),
                        "traceback": traceback.format_exc()}

        with ThreadPoolExecutor(max_workers=cfg.max_workers) as pool:
            futs = {pool.submit(work, s, j): i for i, (s, j) in enumerate(tasks)}
            for f in as_completed(futs):
                results[futs[f]] = f.result()
        summary = {k: sum(1 for r in results if r["status"] == k)
                   for k in ("ok", "validation_failed", "error", "cancelled")}
        report = {
            "report_version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "tool_versions": tools.tool_versions(),
            "output_dir": str(out_dir.resolve()),
            "max_workers": cfg.max_workers, "threads_per_job": cfg.threads_per_job,
            "sources": [{"path": str(Path(k).resolve()), "sha256": v["sha256"],
                         "info": v["info"].to_dict()} for k, v in src_records.items()],
            "results": results, "summary": summary,
            "elapsed_seconds": round(time.time() - started, 3),
            "hash_note": quality.HASH_NOTE,
        }
        return report


def write_report(report: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, indent=2, default=str))
    os.replace(tmp, path)
    return path


def single_report(result: dict, source_info) -> dict:
    return {"report_version": 1, "created_at": datetime.now(timezone.utc).isoformat(),
            "tool_versions": tools.tool_versions(),
            "sources": [{"path": result.get("source"), "sha256": result.get("source_sha256"),
                         "info": source_info.to_dict()}],
            "results": [result], "hash_note": quality.HASH_NOTE}
