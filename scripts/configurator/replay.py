"""The renderer's bounded UTC sampling grid for the timeline controls."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re


FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MAX_FRAMES = 10_000
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def timeline_time(value):
    if UTC.fullmatch(value):
        try:
            result = datetime.strptime(value, FORMAT).replace(tzinfo=timezone.utc)
            if result.year >= 1900:
                return result
        except ValueError:
            pass
    raise ValueError("Use YYYY-MM-DDTHH:MM:SSZ with a valid UTC time in 1900–9999.")


def whole_number(value, maximum, message):
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise ValueError(message)
    result = int(value)
    if not 1 <= result <= maximum:
        raise ValueError(message)
    return result


@dataclass(frozen=True)
class ReplayRange:
    start: datetime
    end: datetime
    step: int
    count: int

    @classmethod
    def parse(cls, start, end, step):
        first = timeline_time(start)
        last = timeline_time(end)
        step = whole_number(step, 2**32 - 1, "Use a positive interval in whole seconds.")
        if last < first:
            raise ValueError("The end must not precede the start.")
        count = (last - first) // timedelta(seconds=step) + 1
        if count > MAX_FRAMES:
            raise ValueError(
                "A replay supports up to 10,000 frames. Shorten the range or increase the interval."
            )
        return cls(first, last, step, count)

    def frame(self, number):
        if not 1 <= number <= self.count:
            raise ValueError(f"Choose a frame from 1 to {self.count:,}.")
        return (self.start + timedelta(seconds=(number - 1) * self.step)).strftime(FORMAT)
