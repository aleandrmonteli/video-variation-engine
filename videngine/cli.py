"""Command-line interface: ``videngine <command>``."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from pathlib import Path

from . import __version__, batch, codecs, pipeline, presets, quality, tools
from .config import load_json
from .errors import CancelledError, EngineError
from .probe import probe


def _progress_bar(label: str):
    last = {"pct": -1}
    def cb(frac: float, msg: str) -> None:
        pct = int(frac * 100)
        if pct != last["pct"]:
            last["pct"] = pct
            bar = "#" * (pct // 4)
            sys.stderr.write(f"\r{label[:40]:<40} [{bar:<25}] {pct:3d}% {msg:<10}")
            sys.stderr.flush()
            if frac >= 1:
                sys.stderr.write("\n")
    return cb


def _install_sigint(cancel: threading.Event, on_cancel=None):
    def handler(signum, frame):
        sys.stderr.write("\nCancelling... (temporary files will be removed)\n")
        cancel.set()
        if on_cancel:
            on_cancel()
    signal.signal(signal.SIGINT, handler)


def _job_from_args(args) -> "presets.JobConfig":
    overrides = load_json(args.config) if args.config else {}
    overrides.pop("name", None)
    preset_name = args.preset or overrides.pop("preset", None)
    if args.preset:
        overrides.pop("preset", None)
    name = args.name or (preset_name if preset_name else "export")
    return presets.build_job(name, preset_name, overrides, [Path(d) for d in args.preset_dir])


def cmd_probe(args) -> int:
    for f in args.files:
        info = probe(f)
        d = info.to_dict()
        if args.hash:
            d["sha256"] = quality.sha256_file(f)
        print(json.dumps(d, indent=2))
    return 0


def cmd_export(args) -> int:
    job = _job_from_args(args)
    if args.dry_run:
        info = probe(args.source)
        from .filters import build_plan
        plan = build_plan(info, job.edit, job.export)
        out = pipeline.output_path_for(Path(args.source), job, Path(args.output_dir))
        print(json.dumps({"output": str(out), "command": pipeline.build_command(
            Path(args.source), info, job, plan, out, args.threads), "notes": plan.notes,
            "expected": {"width": plan.width, "height": plan.height, "duration": plan.duration}},
            indent=2))
        return 0
    cancel = threading.Event()
    _install_sigint(cancel)
    info = probe(args.source)
    result = pipeline.export(args.source, job, args.output_dir, threads=args.threads,
                             overwrite=args.overwrite, compute_quality=not args.no_quality,
                             progress=_progress_bar(f"{Path(args.source).name}:{job.name}"),
                             cancel=cancel, source_info=info)
    report = batch.single_report(result, info)
    rpath = Path(args.report or Path(args.output_dir) / f"{Path(args.source).stem}__{job.name}.report.json")
    batch.write_report(report, rpath)
    _print_result(result)
    print(f"Report: {rpath}")
    return 0 if result["status"] == "ok" else 2


def _print_result(r: dict) -> None:
    status = r.get("status")
    print(f"[{status}] {r.get('job')} <- {r.get('source')}")
    if r.get("output") and status in ("ok", "validation_failed"):
        print(f"    output: {r['output']}")
        for c in r["validation"]["checks"]:
            mark = "PASS" if c["passed"] else "FAIL"
            print(f"    {mark} {c['name']}: expected {c['expected']}, got {c['actual']}")
        q = r.get("quality") or {}
        for name, m in (q.get("metrics") or {}).items():
            print(f"    {name}: {m.get('value') if m.get('value') is not None else m.get('error')}")
        if q.get("note"):
            print(f"    quality: {q['note']}")
        for n in r.get("notes", []):
            print(f"    note: {n}")
    if r.get("error"):
        print(f"    error: {r['error']}")


def cmd_batch(args) -> int:
    cfg_path = Path(args.config)
    cfg = batch.load_batch(load_json(cfg_path), cfg_path.parent.resolve())
    if args.output_dir:
        cfg.output_dir = args.output_dir
    if args.max_workers:
        cfg.max_workers = args.max_workers
    runner = batch.BatchRunner(cfg, progress=lambda tid, f, m: _progress_bar(tid)(f, m)
                               if f in (0.0, 1.0) else None)
    _install_sigint(runner.cancel_event)
    report = runner.run()
    rpath = Path(args.report or Path(cfg.output_dir) / "batch_report.json")
    batch.write_report(report, rpath)
    for r in report["results"]:
        _print_result(r)
    print(f"Summary: {report['summary']}  Report: {rpath}")
    return 0 if report["summary"]["ok"] == len(report["results"]) else 2


def cmd_compare(args) -> int:
    res = quality.compare(args.reference, args.distorted, metrics=args.metrics)
    res["reference_sha256"] = quality.sha256_file(args.reference)
    res["distorted_sha256"] = quality.sha256_file(args.distorted)
    res["identical_bytes"] = res["reference_sha256"] == res["distorted_sha256"]
    res["hash_note"] = quality.HASH_NOTE
    print(json.dumps(res, indent=2))
    return 0


def cmd_preview(args) -> int:
    from .preview import render_preview
    job = _job_from_args(args)
    res = render_preview(args.source, job.edit, job.export, args.time, args.out)
    print(json.dumps({k: v for k, v in res.items() if k in ("path", "timestamp", "omitted",
                                                            "frame_psnr", "frame_ssim")}, indent=2))
    return 0


def cmd_presets(args) -> int:
    for name, p in presets.available([Path(d) for d in args.preset_dir]).items():
        print(f"{name:<24} {p.get('description', '')}")
    return 0


def cmd_capabilities(args) -> int:
    enc = tools.encoders()
    caps = {"tool_versions": tools.tool_versions(), "video_codecs": {}, "audio_codecs": {},
            "vmaf": quality.vmaf_available(),
            "containers": {c: {"video": sorted(codecs.CONTAINER_VIDEO[c]),
                               "audio": sorted(codecs.CONTAINER_AUDIO[c])} for c in codecs.CONTAINER_VIDEO}}
    for c, cands in codecs.VIDEO_ENCODERS.items():
        e = next((x for x in cands if x in enc), None)
        caps["video_codecs"][c] = {"encoder": e, "pix_fmts_8_10bit": sorted(
            p for p in tools.encoder_pix_fmts(e) if p in ("yuv420p", "yuv420p10le")) if e else [],
            "rate_control": sorted(codecs.RATE_CONTROL.get(e, [])) if e else []}
    for c, cands in codecs.AUDIO_ENCODERS.items():
        caps["audio_codecs"][c] = next((x for x in cands if x in enc), None)
    caps["unsupported_features"] = ["texture.anti_aliasing (no suitable FFmpeg filter)",
                                    "audio.speed different from video speed (breaks A/V sync)",
                                    "HDR static mastering metadata passthrough"]
    if not caps["vmaf"]:
        caps["unsupported_features"].append("VMAF (FFmpeg built without libvmaf)")
    print(json.dumps(caps, indent=2))
    return 0


def cmd_gui(args) -> int:
    import subprocess
    app = Path(__file__).resolve().parent / "gui" / "app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(args.port),
           "--server.address", args.address, "--server.maxUploadSize", str(args.max_upload_mb),
           "--browser.gatherUsageStats", "false"]
    return subprocess.call(cmd)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="videngine", description="Video Variation Engine: local video "
                                "editing, export and quality verification built on FFmpeg.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("probe", help="Inspect media files with FFprobe")
    s.add_argument("files", nargs="+")
    s.add_argument("--hash", action="store_true", help="Include SHA-256")
    s.set_defaults(func=cmd_probe)

    def job_args(sp):
        sp.add_argument("--preset", help="Named preset (see 'videngine presets')")
        sp.add_argument("--config", help="JSON job file with 'edit' and/or 'export' sections")
        sp.add_argument("--name", help="Job name used in the output file name")
        sp.add_argument("--preset-dir", action="append", default=[], help="Extra preset directory")

    s = sub.add_parser("export", help="Export one source with one job")
    s.add_argument("source")
    s.add_argument("-o", "--output-dir", default="output")
    job_args(s)
    s.add_argument("--threads", type=int, default=None)
    s.add_argument("--overwrite", action="store_true", help="Replace an existing output (never a source)")
    s.add_argument("--no-quality", action="store_true", help="Skip SSIM/PSNR/VMAF")
    s.add_argument("--report", help="Path of the JSON report")
    s.add_argument("--dry-run", action="store_true", help="Print the FFmpeg command without running it")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("batch", help="Run a batch configuration (sources x jobs)")
    s.add_argument("config")
    s.add_argument("-o", "--output-dir")
    s.add_argument("--max-workers", type=int)
    s.add_argument("--report")
    s.set_defaults(func=cmd_batch)

    s = sub.add_parser("compare", help="SSIM/PSNR/VMAF + SHA-256 between two aligned files")
    s.add_argument("reference")
    s.add_argument("distorted")
    s.add_argument("--metrics", nargs="+", default=["ssim", "psnr", "vmaf"],
                   choices=["ssim", "psnr", "vmaf"])
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("preview", help="Render a before/after still frame")
    s.add_argument("source")
    s.add_argument("--time", type=float, default=None, help="Timestamp in seconds (default: middle)")
    s.add_argument("--out", default="preview.png")
    job_args(s)
    s.set_defaults(func=cmd_preview)

    s = sub.add_parser("presets", help="List named presets")
    s.add_argument("--preset-dir", action="append", default=[])
    s.set_defaults(func=cmd_presets)

    s = sub.add_parser("gui", help="Launch the Streamlit interface (local only by default)")
    s.add_argument("--port", type=int, default=8501)
    s.add_argument("--address", default="127.0.0.1")
    s.add_argument("--max-upload-mb", type=int, default=4096)
    s.set_defaults(func=cmd_gui)

    s = sub.add_parser("capabilities", help="Show available encoders, filters and unsupported features")
    s.set_defaults(func=cmd_capabilities)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except CancelledError as e:
        print(f"Cancelled: {e}", file=sys.stderr)
        return 130
    except EngineError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
