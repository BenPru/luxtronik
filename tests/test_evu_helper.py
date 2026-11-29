"""Tests for custom_components.luxtronik2.evu_helper."""

from __future__ import annotations

from datetime import datetime, time
from unittest.mock import patch

from custom_components.luxtronik2.const import LuxOperationMode, SensorAttrKey as SA
from custom_components.luxtronik2.evu_helper import LuxtronikEVUTracker


class TestEVUTrackerInit:
    def test_initial_state(self):
        tracker = LuxtronikEVUTracker()
        assert tracker._last_state is None
        assert tracker._evu_first_start is None
        assert tracker._evu_first_end is None
        assert tracker._evu_second_start is None
        assert tracker._evu_second_end is None
        assert tracker._evu_days == []


class TestEVUTrackerUpdate:
    def test_first_update_sets_last_state(self):
        tracker = LuxtronikEVUTracker()
        tracker.update("heating")
        assert tracker._last_state == "heating"

    def test_none_value_sets_last_state(self):
        tracker = LuxtronikEVUTracker()
        tracker.update(None)
        assert tracker._last_state is None

    @patch("custom_components.luxtronik2.evu_helper.dt_util")
    def test_evu_start_recorded(self, mock_dt):
        from datetime import datetime

        mock_dt.now.return_value = datetime(2024, 1, 1, 10, 30)  # Monday

        tracker = LuxtronikEVUTracker()
        tracker._last_state = "heating"  # previous state was non-evu
        tracker.update(LuxOperationMode.evu)

        assert 0 in tracker._evu_days  # Monday
        assert tracker._evu_first_start == time(10, 30)

    @patch("custom_components.luxtronik2.evu_helper.dt_util")
    def test_evu_end_recorded(self, mock_dt):
        from datetime import datetime

        mock_dt.now.return_value = datetime(2024, 1, 1, 11, 0)

        tracker = LuxtronikEVUTracker()
        tracker.update("heating", datetime(2024, 1, 1, 9, 0))
        tracker.update(LuxOperationMode.evu, datetime(2024, 1, 1, 10, 0))
        tracker.update("heating")  # EVU ended

        assert tracker._evu_first_end == time(11, 0)


class TestEVUTrackerGetNextEventMinutes:
    def test_no_events_returns_none(self):
        tracker = LuxtronikEVUTracker()
        assert tracker.get_next_event_minutes() is None

    @patch("custom_components.luxtronik2.evu_helper.dt_util")
    def test_next_event_in_future(self, mock_dt):
        from datetime import datetime

        mock_dt.now.return_value = datetime(2024, 1, 1, 10, 0)  # Monday

        tracker = LuxtronikEVUTracker()
        tracker._evu_first_start = time(12, 0)
        tracker._evu_days = [0]  # Monday

        minutes = tracker.get_next_event_minutes()
        assert minutes is not None
        assert minutes == 120  # 2 hours ahead


class TestEVUTrackerGetAttributes:
    def test_get_attributes(self):
        tracker = LuxtronikEVUTracker()
        attrs = tracker.get_attributes()
        assert SA.EVU_FIRST_START_TIME in attrs
        assert SA.EVU_FIRST_END_TIME in attrs
        assert SA.EVU_SECOND_START_TIME in attrs
        assert SA.EVU_SECOND_END_TIME in attrs
        assert SA.EVU_DAYS in attrs
        assert SA.EVU_MINUTES_UNTIL_NEXT_EVENT in attrs

    def test_get_attributes_empty_defaults(self):
        tracker = LuxtronikEVUTracker()
        attrs = tracker.get_attributes()
        assert attrs[SA.EVU_FIRST_START_TIME] == ""
        assert attrs[SA.EVU_FIRST_END_TIME] == ""
        assert attrs[SA.EVU_DAYS] == ""

    def test_get_attributes_with_data(self):
        tracker = LuxtronikEVUTracker()
        tracker._evu_first_start = time(8, 30)
        tracker._evu_first_end = time(10, 0)
        tracker._evu_days = [0, 2, 4]  # Mon, Wed, Fri
        attrs = tracker.get_attributes()
        assert attrs[SA.EVU_FIRST_START_TIME] == "08:30"
        assert attrs[SA.EVU_FIRST_END_TIME] == "10:00"
        assert "Monday" in attrs[SA.EVU_DAYS]

    def test_evu_status_suffix_active(self):
        tracker = LuxtronikEVUTracker()
        with patch.object(tracker, "get_next_event_minutes", return_value=15):
            result = tracker.get_evu_status_suffix(LuxOperationMode.evu)
        assert "EVU until" in result
        assert "15" in result

    def test_evu_status_suffix_upcoming(self):
        tracker = LuxtronikEVUTracker()
        with patch.object(tracker, "get_next_event_minutes", return_value=20):
            result = tracker.get_evu_status_suffix("heating")
        assert "EVU in" in result
        assert "20" in result

    def test_evu_status_suffix_far_away(self):
        tracker = LuxtronikEVUTracker()
        with patch.object(tracker, "get_next_event_minutes", return_value=60):
            result = tracker.get_evu_status_suffix("heating")
        assert result == ""

    def test_evu_status_suffix_no_events(self):
        tracker = LuxtronikEVUTracker()
        result = tracker.get_evu_status_suffix("heating")
        assert result == ""

    def test_update_second_slot(self):
        """EVU transitions use second slot when first slot already used."""
        from datetime import datetime as dt_cls

        tracker = LuxtronikEVUTracker()

        tracker.update("heating", dt_cls(2024, 1, 2, 5))
        tracker.update("evu", dt_cls(2024, 1, 2, 6))
        tracker.update("heating", dt_cls(2024, 1, 2, 8))

        # Simulate EVU activation at 14:00 (after first slot)
        tracker._last_state = "heating"
        fake_pm = dt_cls(2024, 1, 2, 14, 0)
        with patch("custom_components.luxtronik2.evu_helper.dt_util") as mock_dt:
            mock_dt.now.return_value = fake_pm
            tracker.update(LuxOperationMode.evu)
        assert tracker._evu_second_start == time(14, 0)

        # Simulate EVU deactivation at 16:00
        fake_pm_end = dt_cls(2024, 1, 2, 16, 0)
        with patch("custom_components.luxtronik2.evu_helper.dt_util") as mock_dt:
            mock_dt.now.return_value = fake_pm_end
            tracker.update("heating")
        assert tracker._evu_second_end == time(16, 0)


# ===========================================================================
# evu_helper.py — multi-day gap (line 75) and else branch (lines 76-79)
# ===========================================================================


class TestEVUHelperMultiDayGap:
    @patch("custom_components.luxtronik2.evu_helper.dt_util")
    def test_multi_day_gap_adds_1440(self, mock_dt):
        from datetime import datetime

        # Current time: Wednesday 10:00
        mock_dt.now.return_value = datetime(2024, 1, 3, 10, 0)  # Wednesday=2

        tracker = LuxtronikEVUTracker()
        tracker._evu_first_start = time(8, 0)
        tracker._evu_days = [5]  # Only Friday has EVU events

        minutes = tracker.get_next_event_minutes()
        assert minutes is not None
        assert minutes > 1440  # At least one full day skipped

    @patch("custom_components.luxtronik2.evu_helper.dt_util")
    def test_weekday_in_evu_days_returns_minutes(self, mock_dt):
        from datetime import datetime

        # Current time: Monday 10:00
        mock_dt.now.return_value = datetime(2024, 1, 1, 10, 0)  # Monday=0

        tracker = LuxtronikEVUTracker()
        tracker._evu_first_start = time(12, 0)
        tracker._evu_days = [0]  # Monday is in evu_days

        minutes = tracker.get_next_event_minutes()
        assert minutes is not None
        assert minutes == 120  # 12:00 - 10:00 = 120 min


def test_pairs_two_daily_windows_despite_polling_jitter():
    """The first end must stay with its start; weekdays come from actual events."""
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    for day in range(16, 23):
        for value, hour, minute in (
            ("evu", 11, 54),
            ("no_request", 13, 55),
            ("evu", 17, 55),
            ("no_request", 19, 55),
        ):
            tracker.update(value, datetime(2026, 11, day, hour, minute))
    attrs = tracker.get_attributes()
    assert attrs[SA.EVU_FIRST_START_TIME] == "11:54"
    assert attrs[SA.EVU_FIRST_END_TIME] == "13:55"
    assert attrs[SA.EVU_SECOND_START_TIME] == "17:55"
    assert attrs[SA.EVU_SECOND_END_TIME] == "19:55"
    assert attrs[SA.EVU_DAYS] == (
        "Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday"
    )


def test_history_boundary_and_unavailable_do_not_invent_transitions():
    tracker = LuxtronikEVUTracker()
    tracker.update("evu", datetime(2026, 11, 16, 12))
    tracker.update("heating", datetime(2026, 11, 16, 14))
    assert tracker.get_attributes()[SA.EVU_FIRST_START_TIME] == ""
    assert tracker.get_attributes()[SA.EVU_FIRST_END_TIME] == ""
    tracker.update("evu", datetime(2026, 11, 16, 18))
    tracker.update("unavailable", datetime(2026, 11, 16, 19))
    tracker.update("heating", datetime(2026, 11, 16, 21))
    assert tracker.get_attributes()[SA.EVU_FIRST_END_TIME] == ""
    assert tracker.get_attributes()[SA.EVU_SECOND_END_TIME] == ""


def test_restore_preserves_active_interval_and_rebases_changed_startup_state():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    tracker.update("evu", datetime(2026, 11, 16, 12))
    restored = LuxtronikEVUTracker()
    restored.restore(tracker.as_dict())
    restored.update("evu", datetime(2026, 11, 16, 13))
    restored.update("heating", datetime(2026, 11, 16, 14))
    assert restored.get_attributes()[SA.EVU_FIRST_START_TIME] == "12:00"
    assert restored.get_attributes()[SA.EVU_FIRST_END_TIME] == "14:00"

    changed = LuxtronikEVUTracker()
    changed.restore(tracker.as_dict())
    changed.update("heating", datetime(2026, 11, 16, 15))
    assert changed.get_attributes()[SA.EVU_FIRST_END_TIME] == ""


def test_midnight_is_a_valid_start_and_end_is_paired_across_dates():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 23))
    tracker.update("evu", datetime(2026, 11, 17, 0))
    tracker.update("heating", datetime(2026, 11, 17, 2))
    assert tracker.get_attributes()[SA.EVU_FIRST_START_TIME] == "00:00"
    assert tracker.get_attributes()[SA.EVU_FIRST_END_TIME] == "02:00"


def test_countdown_skips_inactive_days_after_last_event():
    tracker = LuxtronikEVUTracker()
    tracker._evu_first_start = time(12)
    tracker._evu_first_end = time(14)
    tracker._evu_days = [4]  # Friday only
    with patch(
        "custom_components.luxtronik2.evu_helper.dt_util.now",
        return_value=datetime(2026, 11, 20, 15),
    ):
        assert tracker.get_next_event_minutes() == 6 * 1440 + 21 * 60


def test_overnight_end_is_on_the_day_after_the_evu_start():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 20, 20))
    tracker.update("evu", datetime(2026, 11, 20, 23))
    tracker.update("heating", datetime(2026, 11, 21, 1))
    with patch(
        "custom_components.luxtronik2.evu_helper.dt_util.now",
        return_value=datetime(2026, 11, 21, 0, 30),
    ):
        assert tracker.get_next_event_minutes() == 30


def test_daily_slot_assignment_does_not_depend_on_previous_days_times():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    for day, start, end in ((16, 10, 12), (17, 15, 17)):
        tracker.update("evu", datetime(2026, 11, day, start))
        tracker.update("heating", datetime(2026, 11, day, end))
    assert tracker.get_attributes()[SA.EVU_FIRST_START_TIME] == "15:00"
    assert tracker.get_attributes()[SA.EVU_FIRST_END_TIME] == "17:00"
    assert tracker.get_attributes()[SA.EVU_SECOND_START_TIME] == ""


def test_third_daily_window_is_not_learned_and_warns_only_once(caplog):
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 6))
    for day in (16, 17):
        for start in (8, 12, 18):
            tracker.update("evu", datetime(2026, 11, day, start))
            tracker.update("heating", datetime(2026, 11, day, start + 1))
    attrs = tracker.get_attributes()
    assert attrs[SA.EVU_FIRST_START_TIME] == "08:00"
    assert attrs[SA.EVU_SECOND_START_TIME] == "12:00"
    assert attrs[SA.EVU_SECOND_END_TIME] == "13:00"
    assert caplog.text.count("only two time windows per day") == 1


def test_restore_ignores_invalid_times_and_slot_day():
    tracker = LuxtronikEVUTracker()
    tracker.restore(
        {
            "attributes": {
                SA.EVU_FIRST_START_TIME: "25:99",
                SA.EVU_FIRST_END_TIME: "14:00",
            },
            "last_state": "heating",
            "slot_day": "not-a-date",
            "used_slots": [0, 1],
        }
    )
    assert tracker._evu_first_start is None
    assert tracker._evu_first_end == time(14)
    # The day's used slots go with the unreadable day: a new start is the first.
    tracker.update("heating", datetime(2026, 11, 16, 9))
    tracker.update("evu", datetime(2026, 11, 16, 10))
    assert tracker.get_attributes()[SA.EVU_FIRST_START_TIME] == "10:00"


def test_suffix_counts_down_to_an_end_during_evu_and_to_a_start_outside():
    tracker = LuxtronikEVUTracker()
    tracker._evu_first_start = time(12)
    with patch(
        "custom_components.luxtronik2.evu_helper.dt_util.now",
        return_value=datetime(2026, 11, 16, 11, 50),
    ):
        # No end learned yet: the next start is no answer to "until when".
        assert tracker.get_evu_status_suffix(LuxOperationMode.evu) == ""
        assert tracker.get_evu_status_suffix("heating") == "EVU in 10 min"
        tracker._evu_first_start, tracker._evu_first_end = time(8), time(12)
        assert tracker.get_evu_status_suffix(LuxOperationMode.evu) == (
            "EVU until 10 min"
        )
        # An end 10 minutes away does not announce an upcoming lockout.
        assert tracker.get_evu_status_suffix("heating") == ""


def _learn(tracker, day, *windows):
    for start, end in windows:
        tracker.update("evu", datetime(2026, 11, day, *start))
        tracker.update("heating", datetime(2026, 11, day, *end))


def _windows(tracker):
    attrs = tracker.get_attributes()
    return (
        attrs[SA.EVU_FIRST_START_TIME],
        attrs[SA.EVU_FIRST_END_TIME],
        attrs[SA.EVU_SECOND_START_TIME],
        attrs[SA.EVU_SECOND_END_TIME],
    )


def test_day_with_only_the_evening_window_keeps_the_morning_window():
    # Also what a recalculation replays when its last day is incomplete.
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    _learn(tracker, 16, ((11, 0), (13, 0)), ((17, 0), (19, 0)))
    _learn(tracker, 17, ((17, 5), (19, 5)))
    assert _windows(tracker) == ("11:00", "13:00", "17:05", "19:05")


def test_closest_learned_start_wraps_around_midnight():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    _learn(tracker, 16, ((12, 0), (14, 0)), ((23, 50), (23, 59)))
    # 00:10 is 20 minutes from 23:50 across midnight, but 11h50 from 12:00.
    _learn(tracker, 17, ((0, 10), (2, 0)))
    assert _windows(tracker) == ("12:00", "14:00", "00:10", "02:00")


def test_slot_already_used_today_is_skipped():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    _learn(tracker, 16, ((11, 0), (13, 0)), ((17, 0), (19, 0)))
    # Both of the day's starts are nearest to 17:00; the second takes slot 1,
    # then the day's two windows are put back in time order.
    _learn(tracker, 17, ((16, 0), (16, 30)), ((18, 0), (19, 0)))
    assert _windows(tracker) == ("16:00", "16:30", "18:00", "19:00")


def test_restore_keeps_the_slots_used_today():
    tracker = LuxtronikEVUTracker()
    tracker.update("heating", datetime(2026, 11, 16, 8))
    _learn(tracker, 16, ((11, 0), (13, 0)), ((17, 0), (19, 0)))
    _learn(tracker, 17, ((11, 5), (13, 5)))
    restored = LuxtronikEVUTracker()
    restored.restore(tracker.as_dict())
    restored.update("heating", datetime(2026, 11, 17, 14))
    # Nearest to the morning slot, already used today: the evening slot takes it.
    _learn(restored, 17, ((12, 0), (12, 30)))
    assert _windows(restored) == ("11:05", "13:05", "12:00", "12:30")
