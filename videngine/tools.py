"""Discovery of FFmpeg/FFprobe binaries and their capabilities."""

from __future__ import annotations

import functools
import os
import platform
import re
import shutil
import subprocess
import sys

from .errors import EngineError


def ffmpeg_bin() -> str:
    path = os.environ.get("VIDENGINE_FFMPEG") or shutil.which("ffmpeg")
    if not path:
        raise EngineError("ffmpeg not found on PATH (set VIDENGINE_FFMPEG to override)")
    return path


def ffprobe_bin() -> str:
    path = os.environ.get("VIDENGINE_FFPROBE") or shutil.which("ffprobe")
    if not path:
        raise EngineError("ffprobe not found on PATH (set VIDENGINE_FFPROBE to override)")
    return path


def _run(args: list[str]) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=False).stdout


@functools.lru_cache(maxsize=None)
def ffmpeg_version() -> str:
    first = _run([ffmpeg_bin(), "-hide_banner", "-version"]).splitlines()
    return first[0] if first else "unknown"


@functools.lru_cache(maxsize=None)
def ffprobe_version() -> str:
    first = _run([ffprobe_bin(), "-hide_banner", "-version"]).splitlines()
    return first[0] if first else "unknown"


@functools.lru_cache(maxsize=None)
def encoders() -> frozenset[str]:
    out = _run([ffmpeg_bin(), "-hide_banner", "-encoders"])
    names = set()
    for line in out.splitlines():
        m = re.match(r"^\s[VAS][\w.]{5}\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


@functools.lru_cache(maxsize=None)
def filters() -> frozenset[str]:
    out = _run([ffmpeg_bin(), "-hide_banner", "-filters"])
    names = set()
    for line in out.splitlines():
        m = re.match(r"^\s[T.][S.][C.]\s+(\S+)\s+\S+->\S+", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


@functools.lru_cache(maxsize=None)
def encoder_pix_fmts(encoder: str) -> frozenset[str]:
    out = _run([ffmpeg_bin(), "-hide_banner", "-h", f"encoder={encoder}"])
    m = re.search(r"Supported pixel formats:\s*(.+)", out)
    return frozenset(m.group(1).split()) if m else frozenset()


def has_filter(name: str) -> bool:
    return name in filters()


def tool_versions() -> dict:
    vers = {
        "videngine": __import__("videngine").__version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "ffmpeg": ffmpeg_version(),
        "ffprobe": ffprobe_version(),
    }
    for mod in ("numpy", "cv2"):
        try:
            vers["opencv" if mod == "cv2" else mod] = __import__(mod).__version__
        except Exception:  # pragma: no cover - optional
            vers["opencv" if mod == "cv2" else mod] = "not installed"
    return vers
