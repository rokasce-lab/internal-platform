"""When a workflow runs by itself: a cron expression in a timezone, and the parameters that such a run gets.

A slot is one moment at which the expression is due. This module only says when the slots are; scheduler.py starts
the runs.

The expression has cron's five fields: minute, hour, day of the month, month, day of the week. It is read in the
schedule's timezone, so "0 6 * * *" in Europe/Vilnius is 06:00 there in winter and in summer. On the two nights a year
when that timezone's clocks change, the slots are those of Debian's cron, as cronsim works them out:

- Forward, when an hour doesn't exist: a schedule with a fixed time in that hour is due once, at the first minute after
  it. One that repeats through the hour ("*/15 * * * *") just has no slots in it.
- Back, when an hour comes twice: a schedule with a fixed time in that hour is due once, the first time. One that
  repeats through the hour is due in both.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from cronsim import CronSim, CronSimError


@dataclass(frozen=True)
class Schedule:
    cron: str  # five fields, such as "0 6 * * 1": Mondays at 06:00
    timezone: str = "UTC"  # a name from the tz database, such as Europe/Vilnius
    parameters: dict[str, Any] = field(default_factory=dict)  # of every run that the schedule starts

    def __post_init__(self) -> None:
        # Seconds, cronsim's sixth field, are refused: the scheduler looks less often than that.
        if len(self.cron.split()) != 5:
            raise ValueError(f"The schedule {self.cron!r} needs cron's five fields, such as 0 6 * * 1.")
        try:
            ZoneInfo(self.timezone)
        except LookupError, ValueError, OSError:  # not in the tz database, or not a name at all
            raise ValueError(
                f"The schedule {self.cron!r} names no timezone that is known here: {self.timezone!r}."
            ) from None
        try:
            next(self._slots(datetime.now(UTC)))
        except CronSimError as error:
            raise ValueError(f"The schedule {self.cron!r} is no cron expression: {error}.") from None
        except StopIteration:
            raise ValueError(f"The schedule {self.cron!r} is never due.") from None

    def _slots(self, after: datetime) -> Iterator[datetime]:
        """The slots after this moment, oldest first, in UTC. From inside an hour that comes twice, cronsim begins with
        a fixed time's slot in the first of the two, also when that is over."""
        after = after.astimezone(UTC)
        slots = (slot.astimezone(UTC) for slot in CronSim(self.cron, after.astimezone(ZoneInfo(self.timezone))))
        return (slot for slot in slots if slot > after)

    def next_after(self, moment: datetime) -> datetime:
        """The first slot after this moment, in UTC."""
        return next(self._slots(moment))

    def newest_due(self, after: datetime, until: datetime) -> datetime | None:
        """The last slot after the one moment and not after the other, in UTC. Found by halving the time between them,
        so that a long one with many slots takes no longer than a short one."""
        if self.next_after(after) > until:
            return None
        before, end = after, until  # the slot is after `before` and not after `end`
        while end - before > timedelta(minutes=1):  # slots are whole minutes, so then only one is left
            middle = before + (end - before) / 2
            if self.next_after(middle) > until:
                end = middle
            else:
                before = middle
        return self.next_after(before)

    def due(self, after: datetime, until: datetime, limit: int | None = None) -> list[datetime]:
        """The slots after the one moment and not after the other, oldest first, in UTC: at most `limit` of them."""
        slots: list[datetime] = []
        for slot in self._slots(after):
            if slot > until or len(slots) == limit:
                break
            slots.append(slot)
        return slots
