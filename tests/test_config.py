import pytest

from videngine import presets
from videngine.config import JobConfig, load_job
from videngine.errors import ConfigError, UnsupportedFeatureError


def test_defaults_are_neutral_and_valid():
    job = JobConfig()
    job.validate()
    e = job.edit
    assert (e.color.brightness, e.color.contrast, e.color.saturation, e.color.gamma) == (0, 1, 1, 1)
    assert e.color.temperature is None and e.color.hue == 0
    assert e.geometry.scale_percent == 100 and e.geometry.rotation == 0
    assert e.temporal.speed == 1 and e.temporal.frame_rate is None
    assert not any([e.texture.blur, e.texture.sharpen, e.texture.grain, e.texture.deband,
                    e.texture.deinterlace, e.texture.lut_file])
    assert e.audio.gain_db == 0 and e.audio.eq == [] and not e.audio.normalize
    ex = job.export
    assert (ex.container, ex.video_codec, ex.rate_control, ex.preset, ex.bit_depth) == \
        ("mp4", "h264", "crf", "medium", 8)
    assert 18 <= ex.crf <= 23


def test_unknown_keys_rejected():
    with pytest.raises(ConfigError, match="unknown setting"):
        load_job({"edit": {"color": {"brightnes": 0.1}}})
    with pytest.raises(ConfigError, match="unknown setting"):
        load_job({"bogus": 1})


@pytest.mark.parametrize("data,match", [
    ({"edit": {"color": {"contrast": 9}}}, "contrast"),
    ({"edit": {"color": {"brightness": "x"}}}, "expected a number"),
    ({"edit": {"geometry": {"aspect_ratio": "wide"}}}, "aspect_ratio"),
    ({"edit": {"geometry": {"crop_left": -1}}}, "crop_left"),
    ({"edit": {"temporal": {"speed": 10}}}, "speed"),
    ({"edit": {"temporal": {"interpolation": True}}}, "frame_rate"),
    ({"edit": {"texture": {"blur": 1, "sharpen": 1}}}, "mutually exclusive"),
    ({"edit": {"texture": {"lut_file": "/nope.cube"}}}, "not found"),
    ({"edit": {"texture": {"lut_file": "/nope.png"}}}, "LUT extension"),
    ({"edit": {"audio": {"eq": [{"frequency": 5, "gain_db": 1}]}}}, "frequency"),
    ({"edit": {"metadata": {"preserve": False}}}, "preserve"),
    ({"edit": {"metadata": {"set": {"copyright": "x"}}}}, "attribution"),
    ({"edit": {"metadata": {"set": {"foo": "x"}}}}, "editable"),
    ({"name": "bad name!"}, "job name"),
])
def test_range_and_type_validation(data, match):
    with pytest.raises(ConfigError, match=match):
        load_job(data)


def test_unsupported_features_reported():
    with pytest.raises(UnsupportedFeatureError, match="anti_aliasing"):
        load_job({"edit": {"texture": {"anti_aliasing": True}}})
    with pytest.raises(UnsupportedFeatureError, match="synchronization"):
        load_job({"edit": {"audio": {"speed": 1.5}}})


@pytest.mark.parametrize("export,match", [
    ({"container": "webm", "video_codec": "h264"}, "not supported in webm"),
    ({"container": "mov", "video_codec": "vp9"}, "not supported in mov"),
    ({"container": "mp4", "audio_codec": "pcm"}, "audio codec pcm"),
    ({"container": "webm", "video_codec": "vp9", "audio_codec": "aac"}, "audio codec aac"),
    ({"rate_control": "cbr"}, "bitrate_kbps is required"),
    ({"video_codec": "av1", "container": "mkv", "rate_control": "cbr", "bitrate_kbps": 1000}, "not supported with"),
    ({"crf": 70}, "out of range"),
    ({"bit_depth": 12}, "bit_depth"),
    ({"resolution": "999x7"}, "resolution"),
    ({"preset": "turbo"}, "preset"),
    ({"audio_codec": "opus", "container": "mkv", "sample_rate": 44100}, "Opus"),
])
def test_codec_container_matrix(export, match):
    with pytest.raises((ConfigError, UnsupportedFeatureError), match=match):
        load_job({"export": export})


@pytest.mark.parametrize("export", [
    {"container": "mp4", "video_codec": "h264"},
    {"container": "mov", "video_codec": "h265", "audio_codec": "pcm"},
    {"container": "mkv", "video_codec": "av1", "audio_codec": "opus", "bit_depth": 10},
    {"container": "webm", "video_codec": "vp9", "audio_codec": "opus"},
    {"container": "mp4", "rate_control": "vbr", "bitrate_kbps": 2000, "max_bitrate_kbps": 3000},
])
def test_valid_combinations(export):
    load_job({"export": export})


def test_presets_resolve_and_merge():
    for name in presets.BUILTIN:
        job = presets.build_job("x", name)
        job.validate()
    job = presets.build_job("x", "webm-vp9", {"export": {"crf": 20}, "edit": {"color": {"saturation": 1.2}}})
    assert job.export.container == "webm" and job.export.crf == 20 and job.edit.color.saturation == 1.2
    with pytest.raises(ConfigError, match="Unknown preset"):
        presets.build_job("x", "nope")


def test_user_preset_dir(tmp_path):
    (tmp_path / "mine.json").write_text('{"description": "d", "export": {"crf": 19}}')
    job = presets.build_job("x", "mine", preset_dirs=[tmp_path])
    assert job.export.crf == 19
