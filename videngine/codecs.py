"""Codec / container compatibility rules and encoder argument construction."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import tools
from .config import STANDARD_SIZES, ExportSettings
from .errors import ConfigError, UnsupportedFeatureError

# Video codec -> candidate FFmpeg encoders (first available is used)
VIDEO_ENCODERS = {
    "h264": ["libx264"],
    "h265": ["libx265"],
    "av1": ["libsvtav1", "libaom-av1"],
    "vp9": ["libvpx-vp9"],
}
AUDIO_ENCODERS = {"aac": ["aac"], "opus": ["libopus"], "pcm": ["pcm_s16le"]}

CONTAINER_VIDEO = {
    "mp4": {"h264", "h265", "av1", "vp9"},
    "mov": {"h264", "h265"},
    "mkv": {"h264", "h265", "av1", "vp9"},
    "webm": {"vp9", "av1"},
}
CONTAINER_AUDIO = {
    "mp4": {"aac", "opus", "none"},
    "mov": {"aac", "pcm", "none"},
    "mkv": {"aac", "opus", "pcm", "none"},
    "webm": {"opus", "none"},
}
CONTAINER_EXT = {"mp4": ".mp4", "mov": ".mov", "mkv": ".mkv", "webm": ".webm"}

RATE_CONTROL = {
    "libx264": {"crf", "cbr", "vbr"},
    "libx265": {"crf", "cbr", "vbr"},
    "libsvtav1": {"crf", "vbr"},
    "libaom-av1": {"crf", "vbr", "cbr"},
    "libvpx-vp9": {"crf", "cbr", "vbr"},
}
CRF_RANGE = {"libx264": (0, 51), "libx265": (0, 51), "libsvtav1": (0, 63),
             "libaom-av1": (0, 63), "libvpx-vp9": (0, 63)}

X26X_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium",
                "slow", "slower", "veryslow", "placebo"]
# Map the generic x264-style preset names to other encoders' speed scales.
SVT_PRESET = {"ultrafast": 12, "superfast": 11, "veryfast": 10, "faster": 9, "fast": 8,
              "medium": 6, "slow": 5, "slower": 4, "veryslow": 2, "placebo": 0}
AOM_CPU_USED = {"ultrafast": 8, "superfast": 8, "veryfast": 7, "faster": 6, "fast": 5,
                "medium": 4, "slow": 3, "slower": 2, "veryslow": 1, "placebo": 0}
VPX_CPU_USED = {"ultrafast": 8, "superfast": 7, "veryfast": 6, "faster": 5, "fast": 4,
                "medium": 3, "slow": 2, "slower": 1, "veryslow": 0, "placebo": 0}


def pick_video_encoder(codec: str) -> str:
    if codec not in VIDEO_ENCODERS:
        raise ConfigError(f"export.video_codec: unknown codec {codec!r}; choose {sorted(VIDEO_ENCODERS)}")
    avail = tools.encoders()
    for enc in VIDEO_ENCODERS[codec]:
        if enc in avail:
            return enc
    raise UnsupportedFeatureError(
        f"No encoder available for {codec} (tried {VIDEO_ENCODERS[codec]}) in this FFmpeg build")


def pick_audio_encoder(codec: str) -> str:
    avail = tools.encoders()
    for enc in AUDIO_ENCODERS[codec]:
        if enc in avail:
            return enc
    raise UnsupportedFeatureError(f"No encoder available for audio codec {codec}")


def pix_fmt_for(bit_depth: int) -> str:
    return "yuv420p" if bit_depth == 8 else "yuv420p10le"


def parse_resolution(res: str) -> tuple[int, int] | None:
    if res == "original":
        return None
    if res in STANDARD_SIZES:
        return STANDARD_SIZES[res]
    m = re.fullmatch(r"(\d+)x(\d+)", res)
    if not m:
        raise ConfigError(
            f"export.resolution must be 'original', one of {list(STANDARD_SIZES)} or 'WxH', got {res!r}")
    w, h = int(m.group(1)), int(m.group(2))
    if not (16 <= w <= 8192 and 16 <= h <= 8192) or w % 2 or h % 2:
        raise ConfigError("export.resolution WxH must be even and within 16..8192")
    return w, h


def validate_export(e: ExportSettings, p: str = "export") -> None:
    if e.container not in CONTAINER_VIDEO:
        raise ConfigError(f"{p}.container: unknown {e.container!r}; choose {sorted(CONTAINER_VIDEO)}")
    if e.video_codec not in CONTAINER_VIDEO[e.container]:
        raise ConfigError(
            f"{p}: video codec {e.video_codec} is not supported in {e.container} "
            f"(allowed: {sorted(CONTAINER_VIDEO[e.container])})")
    if e.audio_codec not in ("aac", "opus", "pcm", "none"):
        raise ConfigError(f"{p}.audio_codec: unknown {e.audio_codec!r}")
    if e.audio_codec not in CONTAINER_AUDIO[e.container]:
        raise ConfigError(
            f"{p}: audio codec {e.audio_codec} is not supported in {e.container} "
            f"(allowed: {sorted(CONTAINER_AUDIO[e.container])})")
    if e.rate_control not in ("crf", "cbr", "vbr"):
        raise ConfigError(f"{p}.rate_control must be crf, cbr or vbr")
    if e.bit_depth not in (8, 10):
        raise ConfigError(f"{p}.bit_depth must be 8 or 10")
    if e.preset not in X26X_PRESETS:
        raise ConfigError(f"{p}.preset must be one of {X26X_PRESETS}")
    if e.hdr_policy not in ("preserve", "tonemap_sdr"):
        raise ConfigError(f"{p}.hdr_policy must be 'preserve' or 'tonemap_sdr'")
    if e.channels not in ("original", "mono", "stereo", "5.1"):
        raise ConfigError(f"{p}.channels must be original, mono, stereo or 5.1")
    if e.sample_rate is not None and e.sample_rate not in (44100, 48000):
        raise ConfigError(f"{p}.sample_rate must be 44100 or 48000")
    if e.audio_codec == "opus" and e.sample_rate == 44100:
        raise ConfigError(f"{p}: Opus only supports 48000 Hz output in this engine")
    if not (32 <= e.audio_bitrate_kbps <= 1536):
        raise ConfigError(f"{p}.audio_bitrate_kbps must be within 32..1536")
    parse_resolution(e.resolution)

    enc = pick_video_encoder(e.video_codec)
    if e.rate_control not in RATE_CONTROL[enc]:
        raise UnsupportedFeatureError(
            f"{p}: rate control {e.rate_control} is not supported with {enc} "
            f"(supported: {sorted(RATE_CONTROL[enc])})")
    lo, hi = CRF_RANGE[enc]
    if e.rate_control == "crf" and not (lo <= e.crf <= hi):
        raise ConfigError(f"{p}.crf={e.crf} out of range [{lo}, {hi}] for {enc}")
    if e.rate_control in ("cbr", "vbr"):
        if not e.bitrate_kbps or e.bitrate_kbps <= 0:
            raise ConfigError(f"{p}.bitrate_kbps is required for {e.rate_control}")
        if e.max_bitrate_kbps is not None and e.max_bitrate_kbps < e.bitrate_kbps:
            raise ConfigError(f"{p}.max_bitrate_kbps must be >= bitrate_kbps")
    pf = pix_fmt_for(e.bit_depth)
    if pf not in tools.encoder_pix_fmts(enc):
        raise UnsupportedFeatureError(f"{p}: {enc} in this build does not support {pf} ({e.bit_depth}-bit)")
    if e.audio_codec != "none":
        pick_audio_encoder(e.audio_codec)


@dataclass
class ColorTags:
    primaries: str | None = None
    transfer: str | None = None
    space: str | None = None
    range: str | None = None


def video_encoder_args(e: ExportSettings, threads: int | None = None) -> list[str]:
    enc = pick_video_encoder(e.video_codec)
    args = ["-c:v", enc, "-pix_fmt", pix_fmt_for(e.bit_depth)]
    br = f"{e.bitrate_kbps}k" if e.bitrate_kbps else None
    if enc in ("libx264", "libx265"):
        args += ["-preset", e.preset]
        if e.rate_control == "crf":
            args += ["-crf", str(e.crf)]
        elif e.rate_control == "cbr":
            args += ["-b:v", br, "-minrate", br, "-maxrate", br, "-bufsize", f"{e.bitrate_kbps * 2}k"]
            if enc == "libx264":
                args += ["-x264-params", "nal-hrd=cbr"]
        else:
            mx = e.max_bitrate_kbps or int(e.bitrate_kbps * 1.5)
            args += ["-b:v", br, "-maxrate", f"{mx}k", "-bufsize", f"{mx * 2}k"]
        if enc == "libx265":
            x265p = ["log-level=error"]
            if threads:
                x265p.append(f"pools={threads}")
            args += ["-x265-params", ":".join(x265p)]
            args += ["-tag:v", "hvc1"] if e.container in ("mp4", "mov") else []
    elif enc == "libsvtav1":
        args += ["-preset", str(SVT_PRESET[e.preset])]
        if e.rate_control == "crf":
            args += ["-crf", str(e.crf)]
        else:
            args += ["-b:v", br]
            if e.max_bitrate_kbps:
                args += ["-maxrate", f"{e.max_bitrate_kbps}k"]
    elif enc == "libaom-av1":
        args += ["-cpu-used", str(AOM_CPU_USED[e.preset]), "-row-mt", "1"]
        if e.rate_control == "crf":
            args += ["-crf", str(e.crf), "-b:v", "0"]
        elif e.rate_control == "cbr":
            args += ["-b:v", br, "-minrate", br, "-maxrate", br]
        else:
            args += ["-b:v", br]
    elif enc == "libvpx-vp9":
        args += ["-deadline", "good", "-cpu-used", str(VPX_CPU_USED[e.preset]), "-row-mt", "1"]
        if e.rate_control == "crf":
            args += ["-crf", str(e.crf), "-b:v", "0"]
        elif e.rate_control == "cbr":
            args += ["-b:v", br, "-minrate", br, "-maxrate", br]
        else:
            args += ["-b:v", br]
            if e.max_bitrate_kbps:
                args += ["-maxrate", f"{e.max_bitrate_kbps}k"]
    if threads:
        args += ["-threads", str(threads)]
    return args


def color_tag_args(tags: ColorTags) -> list[str]:
    args = []
    if tags.primaries:
        args += ["-color_primaries", tags.primaries]
    if tags.transfer:
        args += ["-color_trc", tags.transfer]
    if tags.space:
        args += ["-colorspace", tags.space]
    if tags.range:
        args += ["-color_range", tags.range]
    return args


def audio_encoder_args(e: ExportSettings, source_rate: int | None, source_channels: int | None) -> list[str]:
    if e.audio_codec == "none":
        return ["-an"]
    enc = pick_audio_encoder(e.audio_codec)
    args = ["-c:a", enc]
    if e.audio_codec != "pcm":
        args += ["-b:a", f"{e.audio_bitrate_kbps}k"]
    args += ["-ar", str(output_rate_for(e, source_rate))]
    ch = {"mono": 1, "stereo": 2, "5.1": 6}.get(e.channels)
    if ch:
        args += ["-ac", str(ch)]
    return args


def output_rate_for(e: ExportSettings, source_rate: int | None) -> int:
    if e.sample_rate:
        return e.sample_rate
    if e.audio_codec == "opus":
        return 48000
    return source_rate if source_rate in (44100, 48000) else 48000
