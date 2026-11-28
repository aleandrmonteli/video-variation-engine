"""Streamlit interface for the Video Variation Engine.

Run with:  streamlit run videngine/gui/app.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import cv2
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from videngine import batch, codecs, presets, quality, tools  # noqa: E402
from videngine.config import STANDARD_SIZES, ConfigError, load_job  # noqa: E402
from videngine.errors import EngineError  # noqa: E402
from videngine.preview import render_preview  # noqa: E402
from videngine.probe import probe  # noqa: E402

st.set_page_config(page_title="Video Variation Engine", page_icon="🎬", layout="wide")

WORKSPACE = Path(st.session_state.get("workspace", "workspace")).resolve()
UPLOADS, OUTPUTS = WORKSPACE / "uploads", WORKSPACE / "output"
for d in (UPLOADS, OUTPUTS):
    d.mkdir(parents=True, exist_ok=True)

ss = st.session_state
ss.setdefault("sources", [])
ss.setdefault("run", None)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def safe_name(name: str) -> str:
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("._") or "upload"
    return f"{stem[:80]}{ext}"


def save_upload(f) -> Path:
    target = UPLOADS / safe_name(f.name)
    i = 1
    while target.exists():  # never overwrite a previously imported source
        target = UPLOADS / f"{Path(safe_name(f.name)).stem}_{i}{Path(f.name).suffix.lower()}"
        i += 1
    with open(target, "wb") as out:
        out.write(f.getbuffer())
    return target


def add_source(path: Path) -> None:
    path = path.resolve()
    if str(path) in [s["path"] for s in ss.sources]:
        return
    try:
        info = probe(path)
    except EngineError as e:
        st.error(f"Could not import {path.name}: {e}")
        return
    ss.sources.append({"path": str(path), "info": info})


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #

with st.sidebar:
    st.title("🎬 Video Variation Engine")
    st.caption("Local editing, export & quality verification. Sources are never modified.")
    all_presets = presets.available()
    st.subheader("Processing")
    max_workers = st.number_input("Parallel exports", 1, max(1, (os.cpu_count() or 2)), 2,
                                  help="Maximum simultaneous FFmpeg processes")
    threads = st.number_input("Threads per export", 1, 32, 2)
    compute_q = st.checkbox("Compute SSIM / PSNR / VMAF", True,
                            help="Only for outputs that stay frame-aligned with the source")
    overwrite = st.checkbox("Replace existing outputs", False, help="Never replaces source files")
    with st.expander("Tool versions"):
        st.json(tools.tool_versions())
        if not quality.vmaf_available():
            st.warning("VMAF unavailable: FFmpeg was built without libvmaf.")
    st.info("Different file hashes do not mean perceptually unique content. This tool is not "
            "designed to influence platform duplicate-content classification.", icon="ℹ️")

tab_src, tab_edit, tab_prev, tab_exp, tab_out = st.tabs(
    ["1 · Sources", "2 · Edit", "3 · Preview", "4 · Export", "5 · Outputs"])

# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

with tab_src:
    st.subheader("Import media")
    st.caption("Only import media you are authorized to edit.")
    ups = st.file_uploader("Drag and drop video files", accept_multiple_files=True,
                           type=["mp4", "mov", "mkv", "webm", "avi", "m4v", "mxf", "ts"])
    if ups and st.button("Import uploaded files", type="primary"):
        for f in ups:
            add_source(save_upload(f))
    c1, c2 = st.columns([4, 1])
    local = c1.text_input("…or a local file path", placeholder="/path/to/video.mp4")
    if c2.button("Add path", width='stretch') and local:
        if Path(local).is_file():
            add_source(Path(local))
        else:
            st.error("File not found")

    for i, s in enumerate(list(ss.sources)):
        info = s["info"]
        v, a = info.primary_video, info.primary_audio
        with st.container(border=True):
            h1, h2 = st.columns([5, 1])
            h1.markdown(f"**{Path(s['path']).name}**  \n`{s['path']}`")
            if h2.button("Remove", key=f"rm{i}"):
                ss.sources.pop(i)
                st.rerun()
            cols = st.columns(5)
            cols[0].metric("Resolution", f"{v.width}×{v.height}")
            cols[1].metric("Frame rate", f"{v.frame_rate:.3f}" if v.frame_rate else "?")
            cols[2].metric("Duration", f"{info.duration:.2f}s" if info.duration else "?")
            cols[3].metric("Video", f"{v.codec} {v.bit_depth or ''}-bit" + (" HDR" if v.is_hdr else ""))
            cols[4].metric("Audio", f"{a.codec} {a.channels}ch {a.sample_rate}Hz" if a else "none")
            meta = {k: info.tags.get(k) for k in ("title", "description", "comment", "artist", "author",
                                                  "copyright", "creation_time", "language") if info.tags.get(k)}
            with st.expander("Metadata & chapters"):
                st.write(meta or "No descriptive metadata")
                if info.chapters:
                    st.table(info.chapters)
                st.json(info.to_dict(), expanded=False)

# --------------------------------------------------------------------------- #
# Edit controls (all neutral by default)
# --------------------------------------------------------------------------- #

with tab_edit:
    top = st.columns([1, 1, 3])
    if top[0].button("Reset all to neutral"):
        for k in list(ss.keys()):
            if str(k).startswith("e_"):
                del ss[k]
        st.rerun()
    job_file = top[1].file_uploader("Load job JSON", type=["json"], label_visibility="collapsed")

    e: dict = {"color": {}, "geometry": {}, "temporal": {}, "texture": {}, "audio": {}, "metadata": {}}

    def put(section, key, value, neutral):
        if value != neutral:
            e[section][key] = value

    with st.expander("🎨 Color", expanded=True):
        c = st.columns(3)
        with c[0]:
            put("color", "brightness", st.slider("Brightness (−1…1)", -1.0, 1.0, 0.0, 0.01, key="e_bri"), 0)
            put("color", "contrast", st.slider("Contrast (×)", 0.0, 3.0, 1.0, 0.01, key="e_con"), 1)
            put("color", "saturation", st.slider("Saturation (×)", 0.0, 3.0, 1.0, 0.01, key="e_sat"), 1)
            put("color", "gamma", st.slider("Gamma", 0.1, 10.0, 1.0, 0.01, key="e_gam"), 1)
            put("color", "exposure", st.slider("Exposure (EV)", -3.0, 3.0, 0.0, 0.05, key="e_exp"), 0)
        with c[1]:
            put("color", "hue", st.slider("Hue (degrees)", -180.0, 180.0, 0.0, 1.0, key="e_hue"), 0)
            if st.checkbox("Change temperature", key="e_tmp_on"):
                e["color"]["temperature"] = st.slider("Temperature (K, 6500 = neutral)", 1000, 40000, 6500, 100,
                                                      key="e_tmp")
            put("color", "tint", st.slider("Tint (−1 green … +1 magenta)", -1.0, 1.0, 0.0, 0.01, key="e_tint"), 0)
            put("color", "red_gain", st.slider("Red gain", 0.0, 2.0, 1.0, 0.01, key="e_rg"), 1)
            put("color", "green_gain", st.slider("Green gain", 0.0, 2.0, 1.0, 0.01, key="e_gg"), 1)
            put("color", "blue_gain", st.slider("Blue gain", 0.0, 2.0, 1.0, 0.01, key="e_bg"), 1)
        with c[2]:
            for k, lab in (("highlights", "Highlights"), ("shadows", "Shadows"),
                           ("blacks", "Blacks"), ("whites", "Whites")):
                put("color", k, st.slider(f"{lab} (−1…1)", -1.0, 1.0, 0.0, 0.01, key=f"e_{k}"), 0)

    with st.expander("📐 Geometry"):
        c = st.columns(3)
        with c[0]:
            put("geometry", "scale_percent", st.slider("Scale (%)", 10.0, 400.0, 100.0, 1.0, key="e_scale"), 100)
            put("geometry", "rotation", st.slider("Rotation (degrees, clockwise)", -360.0, 360.0, 0.0, 1.0,
                                                  key="e_rot"), 0)
            put("geometry", "translate_x", st.number_input("Translate X (px)", -4000, 4000, 0, key="e_tx"), 0)
            put("geometry", "translate_y", st.number_input("Translate Y (px)", -4000, 4000, 0, key="e_ty"), 0)
        with c[1]:
            for k in ("left", "right", "top", "bottom"):
                put("geometry", f"crop_{k}", st.number_input(f"Crop {k} (px)", 0, 8000, 0, key=f"e_c{k}"), 0)
        with c[2]:
            put("geometry", "flip_horizontal", st.checkbox("Flip horizontal", key="e_fh"), False)
            put("geometry", "flip_vertical", st.checkbox("Flip vertical", key="e_fv"), False)
            ar = st.selectbox("Aspect ratio", ["original", "16:9", "9:16", "4:3", "1:1", "21:9", "4:5"], key="e_ar")
            put("geometry", "aspect_ratio", ar, "original")
            if ar != "original":
                e["geometry"]["aspect_mode"] = st.radio("Fit", ["pad", "crop"], horizontal=True, key="e_am")
            if st.checkbox("Lens correction", key="e_lens_on"):
                e["geometry"]["lens_correction"] = {
                    "k1": st.slider("k1", -1.0, 1.0, 0.0, 0.01, key="e_k1"),
                    "k2": st.slider("k2", -1.0, 1.0, 0.0, 0.01, key="e_k2")}
            if st.checkbox("Perspective correction", key="e_persp_on"):
                st.caption("Corner offsets in pixels, towards the centre")
                pc = st.columns(2)
                e["geometry"]["perspective"] = {
                    f"{corner}_{ax}": pc[j % 2].number_input(f"{corner} {ax}", 0, 4000, 0, key=f"e_p{corner}{ax}")
                    for j, (corner, ax) in enumerate((c_, a_) for c_ in
                                                     ("top_left", "top_right", "bottom_left", "bottom_right")
                                                     for a_ in ("x", "y"))}

    with st.expander("⏱ Temporal"):
        c = st.columns(3)
        with c[0]:
            put("temporal", "speed", st.slider("Speed (×)", 0.25, 4.0, 1.0, 0.05, key="e_speed"), 1)
            if st.checkbox("Change frame rate", key="e_fps_on"):
                e["temporal"]["frame_rate"] = float(st.selectbox(
                    "Frame rate", [23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60], index=4, key="e_fps"))
                mode = st.radio("Conversion", ["drop/duplicate", "blend", "motion interpolation"],
                                key="e_fpsmode")
                if mode == "blend":
                    e["temporal"]["blending"] = True
                elif mode == "motion interpolation":
                    e["temporal"]["interpolation"] = True
        with c[1]:
            put("temporal", "trim_start", st.number_input("Trim start (s)", 0.0, 36000.0, 0.0, 0.1, key="e_ts"), 0)
            put("temporal", "trim_end", st.number_input("Trim end (s)", 0.0, 36000.0, 0.0, 0.1, key="e_te"), 0)
        with c[2]:
            put("temporal", "fade_in", st.number_input("Fade in (s)", 0.0, 60.0, 0.0, 0.1, key="e_vfi"), 0)
            put("temporal", "fade_out", st.number_input("Fade out (s)", 0.0, 60.0, 0.0, 0.1, key="e_vfo"), 0)

    with st.expander("🧵 Texture"):
        c = st.columns(3)
        with c[0]:
            put("texture", "blur", st.slider("Blur (Gaussian σ)", 0.0, 20.0, 0.0, 0.1, key="e_blur"), 0)
            put("texture", "sharpen", st.slider("Sharpen (amount)", 0.0, 3.0, 0.0, 0.05, key="e_sharp"), 0)
            put("texture", "grain", st.slider("Grain (strength)", 0.0, 50.0, 0.0, 1.0, key="e_grain"), 0)
        with c[1]:
            put("texture", "denoise", st.slider("Denoise (strength)", 0.0, 20.0, 0.0, 0.5, key="e_dn"), 0)
            put("texture", "vignette", st.slider("Vignette", 0.0, 1.0, 0.0, 0.01, key="e_vig"), 0)
            put("texture", "deband", st.checkbox("Deband", key="e_deband"), False)
            put("texture", "deinterlace", st.checkbox("Deinterlace (bwdif)", key="e_deint"), False)
            put("texture", "anti_aliasing", st.checkbox("Anti-aliasing", key="e_aa",
                                                        help="Not supported by this FFmpeg build; "
                                                             "enabling it reports an error"), False)
        with c[2]:
            lut = st.file_uploader("Color LUT (.cube / .3dl)", type=["cube", "3dl", "dat", "m3d", "csp"],
                                   key="e_lut")
            if lut:
                lp = WORKSPACE / "luts" / safe_name(lut.name)
                lp.parent.mkdir(exist_ok=True)
                lp.write_bytes(lut.getbuffer())
                e["texture"]["lut_file"] = str(lp)

    with st.expander("🔊 Audio"):
        c = st.columns(3)
        with c[0]:
            put("audio", "gain_db", st.slider("Gain (dB)", -60.0, 24.0, 0.0, 0.5, key="e_gain"), 0)
            put("audio", "pitch_semitones", st.slider("Pitch (semitones; 0 = original)", -12.0, 12.0, 0.0, 0.5,
                                                      key="e_pitch"), 0)
            put("audio", "balance", st.slider("Balance (−1 L … +1 R)", -1.0, 1.0, 0.0, 0.05, key="e_bal"), 0)
            st.caption("Audio speed follows video speed to keep A/V sync.")
        with c[1]:
            st.markdown("**Equalizer** (flat by default)")
            bands = []
            for f in (100, 1000, 8000):
                g = st.slider(f"{f} Hz (dB)", -24.0, 24.0, 0.0, 0.5, key=f"e_eq{f}")
                if g:
                    bands.append({"frequency": f, "gain_db": g, "q": 1.0})
            if bands:
                e["audio"]["eq"] = bands
        with c[2]:
            put("audio", "fade_in", st.number_input("Audio fade in (s)", 0.0, 60.0, 0.0, 0.1, key="e_afi"), 0)
            put("audio", "fade_out", st.number_input("Audio fade out (s)", 0.0, 60.0, 0.0, 0.1, key="e_afo"), 0)
            if st.checkbox("Loudness normalization (EBU R128)", key="e_norm"):
                e["audio"]["normalize"] = True
                e["audio"]["normalize_target_lufs"] = st.slider("Target LUFS", -40.0, -5.0, -16.0, 0.5,
                                                                key="e_lufs")
            if st.checkbox("Compression", key="e_comp"):
                e["audio"]["compress"] = True
                e["audio"]["compress_threshold_db"] = st.slider("Threshold (dB)", -60.0, 0.0, -18.0, 1.0,
                                                                key="e_cthr")
                e["audio"]["compress_ratio"] = st.slider("Ratio", 1.0, 20.0, 3.0, 0.5, key="e_crat")

    with st.expander("🏷 Metadata"):
        st.caption("Source metadata, attribution (artist/author/copyright/license) and chapters are "
                   "preserved. Only descriptive fields can be overridden.")
        sets = {}
        for k in ("title", "description", "comment", "language"):
            val = st.text_input(f"Override {k}", key=f"e_meta_{k}")
            if val:
                sets[k] = val
        if sets:
            e["metadata"]["set"] = sets
        put("metadata", "preserve_chapters", st.checkbox("Preserve chapters", True, key="e_chap"), True)

    edit = {k: v for k, v in e.items() if v}
    if job_file is not None:
        try:
            loaded = json.loads(job_file.getvalue())
            edit = loaded.get("edit", {})
            st.success("Loaded edit settings from JSON (overrides the controls above).")
        except json.JSONDecodeError as ex:
            st.error(f"Invalid JSON: {ex}")
    ss.edit = edit
    try:
        load_job({"edit": edit})
        st.success("Edit settings are valid." if edit else "All edits neutral (plain re-encode).")
    except EngineError as ex:
        st.error(str(ex))
    st.download_button("Download edit settings (JSON)", json.dumps({"edit": edit}, indent=2),
                       "job.json", "application/json")
    with st.expander("Current settings JSON"):
        st.json(edit)

# --------------------------------------------------------------------------- #
# Preview
# --------------------------------------------------------------------------- #

with tab_prev:
    if not ss.sources:
        st.info("Import a source first.")
    else:
        names = [Path(s["path"]).name for s in ss.sources]
        idx = st.selectbox("Source", range(len(names)), format_func=lambda i: names[i], key="pv_src")
        src = ss.sources[idx]
        dur = src["info"].duration or 1.0
        t = st.slider("Timestamp (s)", 0.0, float(max(0.0, dur - 0.05)), float(dur / 2), 0.04)
        if st.button("Render before / after", type="primary"):
            try:
                job = load_job({"edit": ss.edit})
                res = render_preview(src["path"], job.edit, job.export, t, info=src["info"])
                st.image(cv2.cvtColor(res["side_by_side"], cv2.COLOR_BGR2RGB), width='stretch')
                m = st.columns(2)
                if "frame_ssim" in res:
                    m[0].metric("Frame SSIM vs source", f"{res['frame_ssim']:.4f}")
                    m[1].metric("Frame PSNR vs source", f"{res['frame_psnr']:.2f} dB")
                if res["omitted"]:
                    st.caption("Not shown in a still preview: " + ", ".join(res["omitted"]))
            except EngineError as ex:
                st.error(str(ex))

# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def _start_run(cfg: batch.BatchConfig) -> None:
    state = {"progress": {}, "report": None, "error": None, "done": False}
    def cb(tid, frac, msg):
        state["progress"][tid] = (frac, msg)
    runner = batch.BatchRunner(cfg, progress=cb)
    def target():
        try:
            state["report"] = runner.run()
            stamp = time.strftime("%Y%m%d-%H%M%S")
            state["report_path"] = str(batch.write_report(state["report"], OUTPUTS / f"report_{stamp}.json"))
        except Exception as ex:  # surfaced in the UI
            state["error"] = str(ex)
        finally:
            state["done"] = True
    th = threading.Thread(target=target, daemon=True)
    state["runner"], state["thread"] = runner, th
    ss.run = state
    th.start()


with tab_exp:
    c = st.columns([2, 3])
    with c[0]:
        chosen = st.multiselect("Named export presets", list(all_presets), default=["web-h264"],
                                format_func=lambda n: f"{n} — {all_presets[n].get('description', '')}")
        custom = st.checkbox("Add a custom export")
    custom_export = {}
    if custom:
        with c[1].container(border=True):
            cc = st.columns(3)
            cont = cc[0].selectbox("Container", list(codecs.CONTAINER_VIDEO))
            vc = cc[0].selectbox("Video codec", sorted(codecs.CONTAINER_VIDEO[cont]))
            ac = cc[0].selectbox("Audio codec", sorted(codecs.CONTAINER_AUDIO[cont]))
            rc = cc[1].selectbox("Rate control", ["crf", "cbr", "vbr"])
            custom_export = {"container": cont, "video_codec": vc, "audio_codec": ac, "rate_control": rc}
            if rc == "crf":
                custom_export["crf"] = cc[1].number_input("CRF", 0, 63, 20)
            else:
                custom_export["bitrate_kbps"] = cc[1].number_input("Video bitrate (kb/s)", 100, 200000, 5000)
            custom_export["preset"] = cc[1].selectbox("Speed preset", codecs.X26X_PRESETS, index=5)
            custom_export["bit_depth"] = cc[2].radio("Bit depth", [8, 10], horizontal=True)
            custom_export["resolution"] = cc[2].selectbox("Resolution", ["original", *STANDARD_SIZES])
            custom_export["hdr_policy"] = cc[2].selectbox("HDR sources", ["preserve", "tonemap_sdr"])
            if ac != "none":
                custom_export["audio_bitrate_kbps"] = cc[2].number_input("Audio bitrate (kb/s)", 32, 1536, 192)
                custom_export["channels"] = cc[2].selectbox("Channels", ["original", "mono", "stereo", "5.1"])
                sr = cc[2].selectbox("Sample rate", ["auto", 48000, 44100])
                if sr != "auto":
                    custom_export["sample_rate"] = sr

    jobs = [{"name": p, "preset": p, "edit": ss.get("edit", {})} for p in chosen]
    if custom:
        jobs.append({"name": "custom", "edit": ss.get("edit", {}), "export": custom_export})

    running = ss.run is not None and not ss.run["done"]
    b = st.columns([1, 1, 4])
    if b[0].button("Start export", type="primary", disabled=running or not ss.sources or not jobs):
        try:
            cfg = batch.BatchConfig(sources=[s["path"] for s in ss.sources],
                                    jobs=[batch.BatchJobSpec(**j) for j in jobs],
                                    output_dir=str(OUTPUTS), max_workers=int(max_workers),
                                    threads_per_job=int(threads), overwrite=overwrite,
                                    compute_quality=compute_q)
            _start_run(cfg)
            st.rerun()
        except (EngineError, ConfigError) as ex:
            st.error(f"Settings rejected before processing: {ex}")
    if b[1].button("Cancel", disabled=not running):
        ss.run["runner"].cancel()

    @st.fragment(run_every=1.0)
    def progress_panel():
        run = ss.run
        if run is None:
            st.caption("No export started yet.")
            return
        for tid, (frac, msg) in sorted(run["progress"].items()):
            st.progress(min(1.0, frac), text=f"{tid} — {msg} ({frac * 100:.0f}%)")
        if run["error"]:
            st.error(run["error"])
        if run["done"] and run["report"]:
            rep = run["report"]
            st.success(f"Finished: {rep['summary']}  ·  report: {Path(run['report_path']).name}")
            rows = []
            for r in rep["results"]:
                q = (r.get("quality") or {}).get("metrics", {})
                rows.append({"source": Path(r["source"]).name, "job": r["job"], "status": r["status"],
                             "output": Path(r["output"]).name if r.get("output") else "",
                             "SSIM": (q.get("ssim") or {}).get("value"),
                             "PSNR": (q.get("psnr") or {}).get("value"),
                             "checks failed": ", ".join(c["name"] for c in r.get("validation", {}).get("checks", [])
                                                        if not c["passed"]) or "",
                             "error": r.get("error", "")})
            st.dataframe(rows, width='stretch')
            st.download_button("Download JSON report", json.dumps(rep, indent=2, default=str),
                               Path(run["report_path"]).name, "application/json")
            if not run.get("_refreshed"):
                run["_refreshed"] = True
                st.rerun(scope="app")

    progress_panel()

# --------------------------------------------------------------------------- #
# Outputs
# --------------------------------------------------------------------------- #

with tab_out:
    files = sorted((p for p in OUTPUTS.iterdir() if p.is_file() and not p.name.startswith(".")),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        st.info("No outputs yet.")
    for p in files:
        with st.container(border=True):
            c = st.columns([4, 1, 1, 1])
            c[0].markdown(f"**{p.name}**  ·  {p.stat().st_size / 1e6:.2f} MB")
            with open(p, "rb") as fh:
                c[1].download_button("Download", fh, p.name, key=f"dl_{p.name}")
            if p.suffix in (".mp4", ".webm", ".mov") and c[2].button("Play", key=f"pl_{p.name}"):
                st.video(str(p))
            if c[3].button("Delete", key=f"del_{p.name}"):
                if p.resolve().parent == OUTPUTS:
                    p.unlink()
                    st.rerun()
