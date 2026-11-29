"""Helper class with all EVU logic"""

import calendar
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .const import LOGGER, LuxOperationMode, SensorAttrKey as SA


class LuxtronikEVUTracker:
    """Luxtronik EVU tracker class"""

    def __init__(self):
        self._last_state = None
        self._evu_first_start: time | None = None
        self._evu_first_end: time | None = None
        self._evu_second_start: time | None = None
        self._evu_second_end: time | None = None
        self._evu_days: list[int] = []
        self._active_slot: int | None = None
        self._slot_day: date | None = None
        self._used_slots: list[int] = []
        self._resuming = False
        self._warned_extra_windows = False

    def update(self, current_value: str | None, now: datetime | None = None):
        """Learn paired EVU transitions, optionally replaying historical timestamps."""
        now = now if now is not None else dt_util.now()
        time_now = time(now.hour, now.minute)
        weekday = now.weekday()
        evu = LuxOperationMode.evu

        if current_value not in LuxOperationMode:
            self._last_state = None
            self._active_slot = None
            return

        if self._resuming:
            self.resume(current_value)
            return

        if self._last_state is None:
            self._last_state = current_value
            return

        if current_value == evu and self._last_state != evu:
            if weekday not in self._evu_days:
                self._evu_days.append(weekday)
            if self._slot_day != now.date():
                self._slot_day = now.date()
                self._used_slots = []
            slot = self._pick_slot(time_now)
            if slot is None:
                # A unit with three lockouts a day would otherwise warn daily.
                if not self._warned_extra_windows:
                    LOGGER.warning(
                        "EVU schedule supports only two time windows per day"
                    )
                    self._warned_extra_windows = True
                self._last_state = current_value
                self._active_slot = None
                return
            self._used_slots.append(slot)
            self._active_slot = slot
            if slot == 0:
                self._evu_first_start = time_now
            else:
                self._evu_second_start = time_now
            self._order_daily_windows()

        elif current_value != evu and self._last_state == evu:
            if self._active_slot == 0:
                self._evu_first_end = time_now
            elif self._active_slot == 1:
                self._evu_second_end = time_now
            self._active_slot = None

        self._last_state = current_value

    def _pick_slot(self, start: time) -> int | None:
        """Slot for a new start, or None once both were used today.

        While learning, the day's starts fill the slots in order. Once both
        starts are known, the closest one wins, so a day that misses a window
        does not overwrite the other slot with it.
        """
        free = [slot for slot in (0, 1) if slot not in self._used_slots]
        first, second = self._evu_first_start, self._evu_second_start
        if not free or first is None or second is None:
            return free[0] if free else None
        learned = (first, second)

        def distance(slot: int) -> int:
            gap = abs(
                start.hour * 60
                + start.minute
                - learned[slot].hour * 60
                - learned[slot].minute
            )
            return min(gap, 1440 - gap)

        return min(free, key=distance)

    def _order_daily_windows(self) -> None:
        """Keep the first window the earlier one once a day filled both slots.

        The closest-start rule can give a moved schedule's earlier window the
        second slot; without this, first and second would stay swapped.
        """
        first, second = self._evu_first_start, self._evu_second_start
        if len(self._used_slots) < 2 or first is None or second is None:
            return
        if first <= second:
            return
        self._evu_first_start, self._evu_second_start = second, first
        self._evu_first_end, self._evu_second_end = (
            self._evu_second_end,
            self._evu_first_end,
        )
        if self._active_slot is not None:
            self._active_slot = 1 - self._active_slot

    def resume(self, current_value: str | None) -> None:
        """Resume without inventing a transition during downtime or a history query."""
        if current_value != self._last_state:
            self._active_slot = None
        self._last_state = current_value
        self._resuming = False

    def get_next_event_minutes(
        self, *, starts: bool = True, ends: bool = True
    ) -> int | None:
        """Minutes until the next learned start and/or end, or None if unknown."""
        now = dt_util.now().replace(second=0, microsecond=0)
        events = []
        for start, end in (
            (self._evu_first_start, self._evu_first_end),
            (self._evu_second_start, self._evu_second_end),
        ):
            if starts and start is not None:
                events.append((start, 0))
            if ends and end is not None:
                events.append((end, int(start is not None and end < start)))
        candidates = []
        for offset in range(-1, 8):
            day = now.date() + timedelta(days=offset)
            if self._evu_days and day.weekday() not in self._evu_days:
                continue
            for event_time, day_shift in events:
                event = datetime.combine(
                    day + timedelta(days=day_shift), event_time, now.tzinfo
                )
                minutes = int((event.timestamp() - now.timestamp()) / 60)
                if minutes > 0:
                    candidates.append(minutes)
        return min(candidates) if candidates else None

    def restore_attributes(self, attributes: Mapping[str, Any]) -> None:
        """Restore the learned schedule, including stores from older releases."""
        for key, name in (
            (SA.EVU_FIRST_START_TIME, "_evu_first_start"),
            (SA.EVU_FIRST_END_TIME, "_evu_first_end"),
            (SA.EVU_SECOND_START_TIME, "_evu_second_start"),
            (SA.EVU_SECOND_END_TIME, "_evu_second_end"),
        ):
            value = attributes.get(key, "")
            try:
                parsed = time.fromisoformat(value) if value else None
            except (TypeError, ValueError):
                LOGGER.warning("Ignoring invalid restored EVU time %s: %r", key, value)
                parsed = None
            setattr(self, name, parsed)
        days = attributes.get(SA.EVU_DAYS, "")
        self._evu_days = [
            index
            for index, name in enumerate(calendar.day_name)
            if isinstance(days, str) and name in days.split(",")
        ]

    def as_dict(self) -> dict[str, Any]:
        """Serialize schedule and transition context for RestoreEntity."""
        return {
            "attributes": self.get_attributes(),
            "last_state": self._last_state,
            "active_slot": self._active_slot,
            "slot_day": self._slot_day.isoformat() if self._slot_day else None,
            "used_slots": list(self._used_slots),
        }

    def restore(self, data: Mapping[str, Any]) -> None:
        """Restore transition context without treating startup as an EVU event."""
        self.restore_attributes(data.get("attributes", {}))
        self._last_state = data.get("last_state")
        self._active_slot = data.get("active_slot")
        self._used_slots = [
            slot for slot in data.get("used_slots") or [] if slot in (0, 1)
        ]
        try:
            self._slot_day = (
                date.fromisoformat(data["slot_day"]) if data.get("slot_day") else None
            )
        except (TypeError, ValueError):
            # Without a valid day the day's used slots mean nothing; start afresh.
            LOGGER.warning("Ignoring invalid restored EVU day: %r", data["slot_day"])
            self._slot_day = None
            self._used_slots = []
        self._resuming = True

    def get_attributes(self) -> dict[str, str]:
        return {
            SA.EVU_FIRST_START_TIME: self._format_time(self._evu_first_start),
            SA.EVU_FIRST_END_TIME: self._format_time(self._evu_first_end),
            SA.EVU_SECOND_START_TIME: self._format_time(self._evu_second_start),
            SA.EVU_SECOND_END_TIME: self._format_time(self._evu_second_end),
            SA.EVU_DAYS: self._format_days(self._evu_days),
            SA.EVU_MINUTES_UNTIL_NEXT_EVENT: str(self.get_next_event_minutes() or ""),
        }

    def get_evu_status_suffix(self, current_value: str | None) -> str:
        """Return EVU status suffix for status text."""
        # During a lockout only an end can answer "until"; outside one, only a
        # start can answer "in". The next event of the other kind is no answer.
        if current_value == LuxOperationMode.evu:
            minutes = self.get_next_event_minutes(starts=False)
            return "" if minutes is None else f"EVU until {minutes} min"
        minutes = self.get_next_event_minutes(ends=False)
        if minutes is not None and minutes <= 30:
            return f"EVU in {minutes} min"
        return ""

    def _format_time(self, value: time | None) -> str:
        return "" if value is None else value.strftime("%H:%M")

    def _format_days(self, days: list[int]) -> str:
        return ",".join(calendar.day_name[d] for d in sorted(days))
