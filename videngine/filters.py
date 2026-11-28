"""Translate edit settings into FFmpeg filter chains.

All geometry is computed numerically in Python so the expected output size is
known exactly and can be verified after export.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import codecs, tools
from .config import EditSettings, ExportSettings
from .errors import ConfigError, UnsupportedFeatureError
from .probe import MediaInfo

MIN_DIM = 16


def escape_filter_value(value: str) -> str:
    """Escape a string for use as a filter option value inside a filtergraph."""
    # Level 1: option value escaping
    v = value.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    # Level 2: filtergraph escaping
    for ch in ("\\", "'", "[", "]", ",", ";"):
        v = v.replace(ch, "\\" + ch)
    return v


def _num(x: float) -> str:
    return f"{x:.6g}"


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


@dataclass
class FilterPlan:
    video_filters: list[str] = field(default_factory=list)
    audio_filters: list[str] = field(default_factory=list)
    input_args: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0
    frame_rate: float | None = None
    duration: float | None = None
    has_audio: bool = False
    color_tags: codecs.ColorTags = field(default_factory=codecs.ColorTags)
    notes: list[str] = field(default_factory=list)
    alignment_preserving: bool = True   # True when output frames correspond 1:1 to source frames

    @property
    def vf(self) -> str:
        return ",".join(self.video_filters)

    @property
    def af(self) -> str:
        return ",".join(self.audio_filters)


def _require(name: str) -> None:
    if not tools.has_filter(name):
        raise UnsupportedFeatureError(f"FFmpeg filter '{name}' is not available in this build")


def _geometry(edit: EditSettings, export: ExportSettings, w: int, h: int,
              plan: FilterPlan) -> tuple[int, int]:
    g = edit.geometry
    vf = plan.video_filters
    if g.lens_correction and not g.lens_correction.is_neutral():
        _require("lenscorrection")
        vf.append(f"lenscorrection=k1={_num(g.lens_correction.k1)}:k2={_num(g.lens_correction.k2)}")
        plan.alignment_preserving = False
    if g.perspective and not g.perspective.is_neutral():
        _require("perspective")
        p = g.perspective
        vf.append("perspective=" + ":".join([
            _num(p.top_left_x), _num(p.top_left_y),
            f"W-{_num(p.top_right_x)}", _num(p.top_right_y),
            _num(p.bottom_left_x), f"H-{_num(p.bottom_left_y)}",
            f"W-{_num(p.bottom_right_x)}", f"H-{_num(p.bottom_right_y)}"]) + ":interpolation=cubic")
        plan.alignment_preserving = False
    if g.crop_left or g.crop_right or g.crop_top or g.crop_bottom:
        nw, nh = w - g.crop_left - g.crop_right, h - g.crop_top - g.crop_bottom
        if nw < MIN_DIM or nh < MIN_DIM:
            raise ConfigError(f"edit.geometry: crop leaves {nw}x{nh}, minimum is {MIN_DIM}x{MIN_DIM}")
        vf.append(f"crop={nw}:{nh}:{g.crop_left}:{g.crop_top}")
        w, h = nw, nh
        plan.alignment_preserving = False
    rot = g.rotation % 360
    if rot:
        plan.alignment_preserving = False
        if rot == 90:
            vf.append("transpose=clock")
            w, h = h, w
        elif rot == 270:
            vf.append("transpose=cclock")
            w, h = h, w
        elif rot == 180:
            vf += ["hflip", "vflip"]
        else:
            vf.append(f"rotate={_num(math.radians(g.rotation))}:ow=iw:oh=ih:fillcolor=black")
    if g.flip_horizontal:
        vf.append("hflip")
        plan.alignment_preserving = False
    if g.flip_vertical:
        vf.append("vflip")
        plan.alignment_preserving = False
    if g.translate_x or g.translate_y:
        dx, dy = g.translate_x, g.translate_y
        if abs(dx) >= w or abs(dy) >= h:
            raise ConfigError("edit.geometry: translation exceeds frame size")
        vf.append(f"pad={w + abs(dx)}:{h + abs(dy)}:{max(dx, 0)}:{max(dy, 0)}:color=black")
        vf.append(f"crop={w}:{h}:{max(-dx, 0)}:{max(-dy, 0)}")
        plan.alignment_preserving = False
    if g.scale_percent != 100:
        w, h = _even(w * g.scale_percent / 100), _even(h * g.scale_percent / 100)
        vf.append(f"scale={w}:{h}:flags=lanczos")
        plan.alignment_preserving = False
    if g.aspect_ratio != "original":
        a, b = (int(x) for x in g.aspect_ratio.split(":"))
        target = a / b
        cur = w / h
        if abs(cur - target) > 1e-3:
            def up(x): return int(math.ceil(x / 2.0)) * 2
            def down(x): return max(2, int(x) // 2 * 2)
            if g.aspect_mode == "pad":   # grow the short side, letterbox/pillarbox
                nw, nh = (up(h * target), h) if cur < target else (w, up(w / target))
                vf.append(f"pad={nw}:{nh}:(ow-iw)/2:(oh-ih)/2:color=black")
            else:                         # shrink the long side, centre crop
                nw, nh = (down(h * target), h) if cur > target else (w, down(w / target))
                vf.append(f"crop={nw}:{nh}:(iw-ow)/2:(ih-oh)/2")
            w, h = nw, nh
            plan.alignment_preserving = False
    target = codecs.parse_resolution(export.resolution)
    if target:
        tw, th = target
        f = min(tw / w, th / h)
        sw, sh = min(_even(w * f), tw), min(_even(h * f), th)
        vf.append(f"scale={sw}:{sh}:flags=lanczos")
        if (sw, sh) != (tw, th):
            vf.append(f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black")
            plan.notes.append(f"Letterboxed {sw}x{sh} into {tw}x{th} to keep the aspect ratio")
            plan.alignment_preserving = False
        w, h = tw, th
    if w % 2 or h % 2:  # 4:2:0 chroma subsampling needs even dimensions
        ew, eh = w - (w % 2), h - (h % 2)
        vf.append(f"crop={ew}:{eh}:0:0")
        plan.notes.append(f"Cropped {w}x{h} to {ew}x{eh} for 4:2:0 chroma subsampling")
        w, h = ew, eh
    return w, h


def _color(edit: EditSettings, plan: FilterPlan) -> None:
    c = edit.color
    vf = plan.video_filters
    if c.exposure:
        _require("exposure")
        vf.append(f"exposure=exposure={_num(c.exposure)}")
    eq = []
    if c.brightness:
        eq.append(f"brightness={_num(c.brightness)}")
    if c.contrast != 1:
        eq.append(f"contrast={_num(c.contrast)}")
    if c.saturation != 1:
        eq.append(f"saturation={_num(c.saturation)}")
    if c.gamma != 1:
        eq.append(f"gamma={_num(c.gamma)}")
    if eq:
        vf.append("eq=" + ":".join(eq))
    if c.hue:
        vf.append(f"hue=h={_num(c.hue)}")
    if c.temperature is not None:
        _require("colortemperature")
        vf.append(f"colortemperature=temperature={_num(c.temperature)}")
    if c.tint:
        g = _num(-0.3 * c.tint)
        vf.append(f"colorbalance=gs={g}:gm={g}:gh={g}")
    if (c.red_gain, c.green_gain, c.blue_gain) != (1, 1, 1):
        vf.append(f"colorchannelmixer=rr={_num(c.red_gain)}:gg={_num(c.green_gain)}:bb={_num(c.blue_gain)}")
    if c.highlights or c.shadows or c.blacks or c.whites:
        def clamp(v): return min(1.0, max(0.0, v))
        b = (0.0, clamp(0.2 * c.blacks)) if c.blacks >= 0 else (-0.2 * c.blacks, 0.0)
        s = (0.25, clamp(0.25 + 0.15 * c.shadows))
        hl = (0.75, clamp(0.75 + 0.15 * c.highlights))
        wt = (1.0, clamp(1 + 0.2 * c.whites)) if c.whites <= 0 else (1 - 0.2 * c.whites, 1.0)
        pts = " ".join(f"{_num(x)}/{_num(y)}" for x, y in (b, s, hl, wt))
        vf.append(f"curves=master='{pts}'")


def _texture_pre(edit: EditSettings, plan: FilterPlan) -> None:
    t = edit.texture
    if t.denoise:
        plan.video_filters.append(f"hqdn3d={_num(t.denoise)}")
    if t.deband:
        _require("deband")
        plan.video_filters.append("deband")


def _texture_post(edit: EditSettings, plan: FilterPlan) -> None:
    t = edit.texture
    vf = plan.video_filters
    if t.lut_file:
        _require("lut3d")
        vf.append(f"lut3d=file={escape_filter_value(str(t.lut_file))}")
    if t.blur:
        vf.append(f"gblur=sigma={_num(t.blur)}")
    if t.sharpen:
        vf.append(f"unsharp=5:5:{_num(t.sharpen)}:5:5:0")
    if t.grain:
        vf.append(f"noise=alls={int(round(t.grain))}:allf=t+u")
    if t.vignette:
        vf.append(f"vignette=angle={_num(t.vignette * math.pi / 2)}")


def _atempo_chain(speed: float) -> list[str]:
    chain = []
    while speed < 0.5:
        chain.append("atempo=0.5")
        speed /= 0.5
    while speed > 2.0:
        chain.append("atempo=2.0")
        speed /= 2.0
    if abs(speed - 1) > 1e-9:
        chain.append(f"atempo={_num(speed)}")
    return chain


def _audio(edit: EditSettings, export: ExportSettings, info: MediaInfo,
           duration: float, plan: FilterPlan) -> None:
    a = edit.audio
    af = plan.audio_filters
    speed = edit.temporal.speed
    if a.pitch_semitones:
        _require("rubberband")
        af.append(f"rubberband=tempo={_num(speed)}:pitch={_num(2 ** (a.pitch_semitones / 12))}")
    else:
        af += _atempo_chain(speed)
    if a.gain_db:
        af.append(f"volume={_num(a.gain_db)}dB")
    for b in a.eq:
        af.append(f"equalizer=f={_num(b.frequency)}:t=q:w={_num(b.q)}:g={_num(b.gain_db)}")
    if a.balance:
        src_ch = info.primary_audio.channels if info.primary_audio else None
        if export.channels not in ("stereo",) and src_ch != 2:
            raise UnsupportedFeatureError(
                "edit.audio.balance requires a stereo source or export.channels='stereo'")
        af.append("aformat=channel_layouts=stereo")
        af.append(f"stereotools=balance_out={_num(a.balance)}")
    if a.compress:
        thr = 10 ** (a.compress_threshold_db / 20)
        af.append(f"acompressor=threshold={_num(max(thr, 0.000976563))}:ratio={_num(a.compress_ratio)}")
    if a.normalize:
        af.append(f"loudnorm=I={_num(a.normalize_target_lufs)}:TP=-1.5:LRA=11")
    if a.fade_in:
        af.append(f"afade=t=in:st=0:d={_num(a.fade_in)}")
    if a.fade_out:
        af.append(f"afade=t=out:st={_num(max(0.0, duration - a.fade_out))}:d={_num(a.fade_out)}")


def build_plan(info: MediaInfo, edit: EditSettings, export: ExportSettings,
               for_preview: bool = False) -> FilterPlan:
    v = info.primary_video
    plan = FilterPlan()
    t = edit.temporal

    # ---- timing ---------------------------------------------------------- #
    src_dur = info.duration or v.duration
    if src_dur is None:
        raise ConfigError("Source duration is unknown; cannot apply trims/fades safely")
    kept = src_dur - t.trim_start - t.trim_end
    if kept <= 0.05:
        raise ConfigError(f"Trims remove the entire clip (source is {src_dur:.3f}s)")
    if not for_preview:
        if t.trim_start:
            plan.input_args += ["-ss", _num(t.trim_start)]
            plan.alignment_preserving = False
        if t.trim_end or t.trim_start:
            plan.input_args += ["-t", _num(kept)]
            plan.alignment_preserving = False
    out_dur = kept / t.speed
    plan.duration = out_dur
    if t.fade_in + t.fade_out > out_dur + 1e-6:
        raise ConfigError("edit.temporal: fade_in + fade_out exceed the output duration")
    if edit.audio.fade_in + edit.audio.fade_out > out_dur + 1e-6:
        raise ConfigError("edit.audio: fade_in + fade_out exceed the output duration")

    # ---- interlacing / HDR ---------------------------------------------- #
    vf = plan.video_filters
    if edit.texture.deinterlace:
        vf.append("bwdif=mode=send_frame:parity=auto:deint=all")
    elif v.field_order not in (None, "progressive", "unknown"):
        plan.notes.append(f"Source field order is '{v.field_order}'; consider enabling deinterlace")

    tags = codecs.ColorTags(v.color_primaries, v.color_transfer, v.color_space, v.color_range)
    if v.is_hdr:
        if export.hdr_policy == "preserve":
            if export.bit_depth != 10 or export.video_codec not in ("h265", "av1", "vp9"):
                raise ConfigError(
                    "Source is HDR (transfer=%s). Preserving HDR requires bit_depth=10 and "
                    "video_codec h265, av1 or vp9; or set export.hdr_policy='tonemap_sdr' "
                    "for an explicit SDR conversion." % v.color_transfer)
            plan.notes.append("HDR transfer/primaries tags preserved; static mastering-display "
                              "metadata (ST 2086 / MaxCLL) is not carried over")
        else:
            for f in ("zscale", "tonemap"):
                _require(f)
            vf += ["zscale=t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709",
                   "tonemap=tonemap=hable:desat=0", "zscale=t=bt709:m=bt709:r=tv"]
            tags = codecs.ColorTags("bt709", "bt709", "bt709", "tv")
            plan.notes.append("HDR source tone-mapped to SDR BT.709 (hable)")
            plan.alignment_preserving = False
    elif export.hdr_policy == "tonemap_sdr":
        plan.notes.append("hdr_policy=tonemap_sdr ignored: source is SDR")
    if tags.range in ("pc", "jpeg") or (v.pix_fmt or "").startswith("yuvj"):
        vf.append("scale=in_range=full:out_range=limited")
        tags.range = "tv"
        plan.notes.append("Converted full-range source to limited (TV) range for delivery")
    plan.color_tags = tags

    # ---- spatial ---------------------------------------------------------- #
    _texture_pre(edit, plan)
    w, h = v.width, v.height
    if v.rotation and round(abs(v.rotation)) % 180 == 90:
        w, h = h, w  # FFmpeg auto-rotates using the display matrix
    plan.width, plan.height = _geometry(edit, export, w, h, plan)
    # Colour and texture edits change pixel values but keep frames spatially and
    # temporally aligned with the source, so quality metrics remain meaningful.
    _color(edit, plan)
    _texture_post(edit, plan)

    # ---- temporal --------------------------------------------------------- #
    plan.frame_rate = v.frame_rate
    if not for_preview:
        if t.speed != 1:
            vf.append(f"setpts=(PTS-STARTPTS)/{_num(t.speed)}")
            plan.alignment_preserving = False
            if v.frame_rate and t.frame_rate is None:
                vf.append(f"fps={_num(v.frame_rate)}")
        if t.frame_rate is not None:
            if t.interpolation or t.blending:
                # Motion interpolation / blending need look-ahead frames and would
                # otherwise drop the clip's tail (breaking A/V sync). Clone-pad the
                # last frame, convert, then trim back to the exact duration.
                _require("tpad")
                vf.append("tpad=stop_mode=clone:stop=8")
                if t.interpolation:
                    _require("minterpolate")
                    vf.append(f"minterpolate=fps={_num(t.frame_rate)}:mi_mode=mci")
                else:
                    _require("framerate")
                    vf.append(f"framerate=fps={_num(t.frame_rate)}")
                vf.append(f"trim=duration={_num(out_dur)}")
            else:
                vf.append(f"fps={_num(t.frame_rate)}")
            plan.frame_rate = t.frame_rate
            plan.alignment_preserving = False
        if t.fade_in:
            vf.append(f"fade=t=in:st=0:d={_num(t.fade_in)}")
        if t.fade_out:
            vf.append(f"fade=t=out:st={_num(max(0.0, out_dur - t.fade_out))}:d={_num(t.fade_out)}")
    vf.append(f"format={codecs.pix_fmt_for(export.bit_depth)}")

    # ---- audio ------------------------------------------------------------ #
    plan.has_audio = bool(info.audio) and export.audio_codec != "none"
    if plan.has_audio and not for_preview:
        _audio(edit, export, info, out_dur, plan)
    elif not info.audio and _audio_edits_requested(edit):
        plan.notes.append("Audio edits requested but the source has no audio stream")
    return plan


def _audio_edits_requested(edit: EditSettings) -> bool:
    a = edit.audio
    return bool(a.gain_db or a.pitch_semitones or a.eq or a.balance or a.fade_in or a.fade_out
                or a.normalize or a.compress)
