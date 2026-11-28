"""Single-source export pipeline."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import codecs, quality, tools, verify
from .config import PROTECTED_METADATA, JobConfig, to_dict
from .errors import CancelledError, ProcessingError, SourceProtectionError
from .filters import FilterPlan, build_plan
from .probe import MediaInfo, probe

ProgressCallback = Callable[[float, str], None]   # (fraction 0..1, message)

MUXER = {"mp4": "mp4", "mov": "mov", "mkv": "matroska", "webm": "webm"}


def output_path_for(source: Path, job: JobConfig, output_dir: Path) -> Path:
    return output_dir / f"{source.stem}__{job.name}{codecs.CONTAINER_EXT[job.export.container]}"


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def guard_output(source: Path, output: Path, overwrite: bool, protected: list[Path] = ()) -> None:
    src, out = source.resolve(), output.resolve()
    for p in [src, *(Path(x).resolve() for x in protected)]:
        if out == p or _same_file(out, p):
            raise SourceProtectionError(f"Refusing to write over source file {p}")
    if out.exists() and not overwrite:
        raise SourceProtectionError(f"Output already exists: {out} (use overwrite to replace)")


def build_command(source: Path, info: MediaInfo, job: JobConfig, plan: FilterPlan,
                  output: Path, threads: Optional[int] = None) -> list[str]:
    e = job.export
    cmd = [tools.ffmpeg_bin(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
           "-progress", "pipe:1", "-nostats"]
    if threads:
        cmd += ["-filter_threads", str(threads)]
    cmd += plan.input_args + ["-i", str(source), "-map", "0:v:0"]
    if plan.has_audio:
        cmd += ["-map", "0:a:0"]
    meta = job.edit.metadata
    cmd += ["-map_metadata", "0", "-map_chapters", "0" if meta.preserve_chapters else "-1"]
    cmd += ["-vf", plan.vf]
    cmd += codecs.video_encoder_args(e, threads)
    cmd += codecs.color_tag_args(plan.color_tags)
    if plan.has_audio:
        if plan.audio_filters:
            cmd += ["-af", plan.af]
        a = info.primary_audio
        cmd += codecs.audio_encoder_args(e, a.sample_rate, a.channels)
    else:
        cmd += ["-an"]
    cmd += ["-sn", "-dn"]
    for k, val in meta.set.items():
        cmd += ["-metadata", f"{k}={val}"]
    if e.container in ("mp4", "mov"):
        flags = "+use_metadata_tags"
        if e.faststart:
            flags += "+faststart"
        cmd += ["-movflags", flags]
    cmd += ["-f", MUXER[e.container], str(output)]
    return cmd


def _run_ffmpeg(cmd: list[str], duration: Optional[float], progress: Optional[ProgressCallback],
                cancel: Optional[threading.Event]) -> None:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            bufsize=1)
    stderr_lines: list[str] = []
    t_err = threading.Thread(target=lambda: stderr_lines.extend(proc.stderr), daemon=True)
    t_err.start()

    def read_progress():
        for line in proc.stdout:
            key, _, val = line.strip().partition("=")
            if key == "out_time_us" and val.isdigit() and duration and progress:
                progress(min(0.999, int(val) / 1e6 / duration), "encoding")
    t_out = threading.Thread(target=read_progress, daemon=True)
    t_out.start()
    while proc.poll() is None:
        if cancel is not None and cancel.wait(0.2):
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise CancelledError("Processing cancelled")
        elif cancel is None:
            time.sleep(0.2)
    t_out.join(2)
    t_err.join(2)
    if proc.returncode != 0:
        msg = "".join(stderr_lines).strip() or f"exit code {proc.returncode}"
        raise ProcessingError(f"FFmpeg failed: {msg[-2000:]}")


def export(source: str | Path, job: JobConfig, output_dir: str | Path, *,
           threads: Optional[int] = None, overwrite: bool = False,
           compute_quality: bool = True, protected: list[Path] = (),
           progress: Optional[ProgressCallback] = None,
           cancel: Optional[threading.Event] = None,
           source_info: Optional[MediaInfo] = None,
           source_sha256: Optional[str] = None) -> dict:
    """Export one job from one source. Returns a report dictionary.

    The output is first written to a hidden temporary file in ``output_dir`` and
    atomically renamed on success; the temporary file is removed on failure or
    cancellation. The source is never modified (its hash is re-checked).
    """
    started = time.time()
    source = Path(source)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    job.validate()
    info = source_info or probe(source)
    src_hash = source_sha256 or quality.sha256_file(source)
    plan = build_plan(info, job.edit, job.export)
    out = output_path_for(source, job, output_dir)
    guard_output(source, out, overwrite, protected)
    tmp = out.with_name(f".{out.stem}.partial{out.suffix}")
    cmd = build_command(source, info, job, plan, tmp, threads)
    report = {
        "job": job.name, "source": str(source.resolve()), "source_sha256": src_hash,
        "output": str(out.resolve()), "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "settings": to_dict(job), "ffmpeg_command": cmd, "notes": list(plan.notes),
        "expected": {"width": plan.width, "height": plan.height, "duration": plan.duration,
                     "frame_rate": plan.frame_rate, "audio": plan.has_audio},
    }
    if progress:
        progress(0.0, "starting")
    try:
        _run_ffmpeg(cmd, plan.duration, progress, cancel)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

    if progress:
        progress(0.999, "validating")
    report["validation"] = verify.verify_output(out, plan, threads)
    report["output_sha256"] = quality.sha256_file(out)
    report["hash_note"] = quality.HASH_NOTE
    src_after = quality.sha256_file(source)
    report["source_unchanged"] = src_after == src_hash
    if not report["source_unchanged"]:  # should be impossible, but verify
        raise SourceProtectionError(f"Source file hash changed during processing: {source}")

    out_tags = report["validation"].get("output_info", {}).get("tags", {})
    missing = [k for k in PROTECTED_METADATA if k in info.tags and k != "creation_time"
               and k not in out_tags]
    if missing:
        report["notes"].append(f"Container did not retain attribution tags {missing}")
    report["metadata"] = {"source": info.tags, "output": out_tags,
                          "source_chapters": len(info.chapters)}

    if compute_quality:
        if plan.alignment_preserving:
            report["quality"] = quality.compare(source, out)
        else:
            report["quality"] = {"aligned": False, "metrics": {},
                                 "note": "Skipped: edits change timing or geometry, so the output "
                                         "is not frame-aligned with the source."}
    report["status"] = "ok" if report["validation"]["passed"] else "validation_failed"
    report["elapsed_seconds"] = round(time.time() - started, 3)
    if progress:
        progress(1.0, "done")
    return report
