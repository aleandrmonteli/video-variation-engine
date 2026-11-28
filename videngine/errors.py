"""Exception types used throughout the engine."""


class EngineError(Exception):
    """Base class for all engine errors."""


class ConfigError(EngineError):
    """Invalid or inconsistent configuration."""


class UnsupportedFeatureError(EngineError):
    """A requested feature is not supported by this build / FFmpeg installation."""


class ProbeError(EngineError):
    """FFprobe could not read a file."""


class ProcessingError(EngineError):
    """FFmpeg failed while processing."""


class CancelledError(EngineError):
    """Processing was cancelled by the user."""


class SourceProtectionError(EngineError):
    """An operation would overwrite or modify a source file."""
