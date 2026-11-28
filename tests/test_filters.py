import pytest

from videngine.config import load_job
from videngine.errors import ConfigError, UnsupportedFeatureError
from videngine.filters import build_plan, escape_filter_value
from videngine.probe import probe


def plan_for(src, data):
    job = load_job(data)
    return build_plan(probe(src), job.edit, job.export)


def test_neutral_plan_is_plain_reencode(sample):
    p = plan_for(sample, {})
    assert p.video_filters == ["format=yuv420p"]
    assert p.audio_filters == [] and p.input_args == []
    assert (p.width, p.height) == (320, 240) and p.alignment_preserving


@pytest.mark.parametrize("geom,size", [
    ({"crop_left": 10, "crop_right": 10, "crop_top": 20}, (300, 220)),
    ({"rotation": 90}, (240, 320)),
    ({"rotation": -90}, (240, 320)),
    ({"rotation": 180}, (320, 240)),
    ({"rotation": 15}, (320, 240)),
    ({"scale_percent": 50}, (160, 120)),
    ({"translate_x": -30, "translate_y": 12}, (320, 240)),
    ({"aspect_ratio": "16:9"}, (428, 240)),
    ({"aspect_ratio": "16:9", "aspect_mode": "crop"}, (320, 180)),
    ({"aspect_ratio": "1:1", "aspect_mode": "crop"}, (240, 240)),
    ({"crop_left": 1}, (318, 240)),
])
def test_geometry_dimensions(sample, geom, size):
    p = plan_for(sample, {"edit": {"geometry": geom}})
    assert (p.width, p.height) == size
    assert not p.alignment_preserving


def test_output_resolution_letterbox(sample):
    p = plan_for(sample, {"export": {"resolution": "720p"}})
    assert (p.width, p.height) == (1280, 720)
    assert any(f.startswith("pad=1280:720") for f in p.video_filters)


def test_color_filters(sample):
    p = plan_for(sample, {"edit": {"color": {"brightness": 0.1, "hue": 30, "temperature": 4000,
                                             "tint": 0.5, "blue_gain": 1.2, "shadows": 0.5,
                                             "exposure": 1}}})
    vf = p.vf
    for frag in ("eq=brightness=0.1", "hue=h=30", "colortemperature=temperature=4000",
                 "colorbalance=", "colorchannelmixer=", "curves=master=", "exposure=exposure=1"):
        assert frag in vf
    assert p.alignment_preserving  # colour edits keep frames aligned


def test_temporal_plan(sample):
    p = plan_for(sample, {"edit": {"temporal": {"speed": 2, "trim_start": 0.5, "fade_out": 0.2}}})
    assert p.input_args == ["-ss", "0.5", "-t", "1.5"]
    assert p.duration == pytest.approx(0.75)
    assert "setpts=(PTS-STARTPTS)/2" in p.vf and "fade=t=out:st=0.55" in p.vf
    assert "atempo=2" in p.af


def test_atempo_chain_extremes(sample):
    assert plan_for(sample, {"edit": {"temporal": {"speed": 0.25}}}).af == "atempo=0.5,atempo=0.5"
    assert plan_for(sample, {"edit": {"temporal": {"speed": 4}}}).af == "atempo=2.0,atempo=2"


def test_trim_and_fade_bounds(sample):
    with pytest.raises(ConfigError, match="entire clip"):
        plan_for(sample, {"edit": {"temporal": {"trim_start": 1.5, "trim_end": 1.0}}})
    with pytest.raises(ConfigError, match="fade"):
        plan_for(sample, {"edit": {"temporal": {"fade_in": 1.5, "fade_out": 1.0}}})
    with pytest.raises(ConfigError, match="crop leaves"):
        plan_for(sample, {"edit": {"geometry": {"crop_left": 310}}})


def test_audio_plan(sample, sample_mono, sample_noaudio):
    p = plan_for(sample, {"edit": {"audio": {"gain_db": -6, "pitch_semitones": 12, "balance": -0.5,
                                             "eq": [{"frequency": 100, "gain_db": 4}],
                                             "normalize": True, "compress": True}}})
    for frag in ("volume=-6dB", "rubberband=tempo=1:pitch=2", "stereotools=balance_out=-0.5",
                 "equalizer=f=100", "loudnorm=I=-16", "acompressor="):
        assert frag in p.af
    with pytest.raises(UnsupportedFeatureError, match="stereo"):
        plan_for(sample_mono, {"edit": {"audio": {"balance": 0.5}}})
    plan_for(sample_mono, {"edit": {"audio": {"balance": 0.5}}, "export": {"channels": "stereo"}})
    p = plan_for(sample_noaudio, {"edit": {"audio": {"gain_db": 3}}})
    assert not p.has_audio and any("no audio" in n for n in p.notes)


def test_hdr_policy(sample_hdr):
    with pytest.raises(ConfigError, match="HDR"):
        plan_for(sample_hdr, {})
    p = plan_for(sample_hdr, {"export": {"container": "mkv", "video_codec": "h265", "bit_depth": 10}})
    assert p.color_tags.transfer == "smpte2084"
    p = plan_for(sample_hdr, {"export": {"hdr_policy": "tonemap_sdr"}})
    assert "tonemap" in p.vf and p.color_tags.transfer == "bt709"


def test_escape_filter_value():
    assert escape_filter_value("/a b/c:d,e'f.cube") == "/a b/c\\\\:d\\,e\\\\\\'f.cube"
