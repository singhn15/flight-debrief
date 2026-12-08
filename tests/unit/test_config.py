"""Config defaults and TOML overrides.

The defaults are the numbers the golden files were frozen against, so a
silent change to one of them would move every metric. These tests pin the
ones that drive event detection.
"""
from __future__ import annotations

import dataclasses

import pytest

from flightdebrief.config import Config


def test_event_detection_defaults():
    """Carried forward from the Brief side of the prototypes."""
    config = Config()
    assert config.turn_rate_threshold_deg_s == 4.0
    assert config.turn_min_total_deg == 150.0
    assert config.turn_big_circle_deg == 300.0
    assert config.lift_segment_vario_threshold_ms == 0.3
    assert config.lift_segment_min_duration_s == 8.0


def test_signal_quality_defaults():
    """Carried forward from the Spec side of the prototypes."""
    config = Config()
    assert config.launch_speed_threshold_ms == 2.0
    assert config.landing_speed_threshold_ms == 1.5
    assert config.vario_smoothing_window_1 == 3
    assert config.vario_smoothing_window_2 == 2
    assert config.thermal_min_gain_m == 15.0
    assert config.thermal_min_duration_s == 20.0


def test_the_two_turn_rate_thresholds_are_deliberately_different():
    """These look like duplicates but are not.

    turn_rate_threshold_deg_s (4) decides what counts as a turn *event*.
    baseline_straight_turn_rate_deg_s (8) is a looser 'definitely not
    turning' gate, used only to pick samples for the empirical
    baseline-sink median. Collapsing them would change the baseline sink
    and every number derived from it.
    """
    config = Config()
    assert config.turn_rate_threshold_deg_s == 4.0
    assert config.baseline_straight_turn_rate_deg_s == 8.0
    assert config.baseline_straight_turn_rate_deg_s > config.turn_rate_threshold_deg_s


def test_nepal_time_offset():
    assert Config().local_utc_offset_hours == 5.75


def test_config_is_immutable():
    """Thresholds shouldn't be mutated mid-analysis -- a changed threshold
    partway through would make the report internally inconsistent."""
    config = Config()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.turn_rate_threshold_deg_s = 10.0  # type: ignore[misc]


def test_toml_override_changes_only_named_fields(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "turn_rate_threshold_deg_s = 6.0\n"
        "lift_segment_min_duration_s = 12.0\n"
    )
    config = Config.from_toml(path)
    assert config.turn_rate_threshold_deg_s == 6.0
    assert config.lift_segment_min_duration_s == 12.0
    # Untouched fields keep their defaults.
    assert config.turn_min_total_deg == Config().turn_min_total_deg
    assert config.launch_speed_threshold_ms == Config().launch_speed_threshold_ms


def test_toml_with_an_unknown_field_is_an_error(tmp_path):
    """A typo'd threshold name must fail loudly rather than being silently
    ignored, which would leave the pilot thinking a sweep took effect."""
    path = tmp_path / "config.toml"
    path.write_text("turn_rate_theshold_deg_s = 6.0\n")
    with pytest.raises(ValueError, match="Unknown config field"):
        Config.from_toml(path)


def test_empty_toml_is_all_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("")
    assert Config.from_toml(path) == Config()
