"""Home Front Command alerts: settings, levels and drawing (assistance only)."""

from __future__ import annotations

import pytest

from emberos import alerts as A


def test_settings_and_levels() -> None:
    s = A.AlertSettings()
    assert not s.enabled and s.mute and s.tv_on and s.language == "he"
    s2 = A.parse_alert_settings({"enabled": True, "language": "en"}, s)
    assert s2.enabled and s2.language == "en" and s2.mute
    for bad in ({"enabled": "yes"}, {"language": "fr"}, {"volume": 3}, []):
        with pytest.raises(A.AlertError):
            A.parse_alert_settings(bad, s)
    assert A.parse_alert("pre_alert") == "pre_alert"
    assert A.parse_alert({"level": "end"}) == "end"
    for bad in ("siren", {"level": "alert", "areas": "x"}, None, 3):
        with pytest.raises(A.AlertError):
            A.parse_alert(bad)


def test_drawing() -> None:
    full = A.alert_ass("alert", "he", 1280)
    events = full.split("\n")
    assert len(events) == 3
    assert "m 0 0 l 1280 0 1280 720 0 720" in events[0] and A.COLOURS["alert"] in events[0]  # whole screen
    assert "היכנסו למרחב המוגן" in events[1] and "מערכת עזר בלבד" in events[2]
    band = A.alert_ass("pre_alert", "en", 1280)
    assert "1280 150" in band and "Early warning" in band and "Assistance only" in band
    assert "The event has ended" in A.alert_ass("end", "en", 1707)
    assert A.alert_ass("alert", "en", 1280, test=True).split("\n")[1].endswith("Test: Alert! Go to the protected space")
