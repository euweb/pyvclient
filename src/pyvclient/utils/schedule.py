"""Conversion between vcontrold cycletime output/input and a compact text form.

vcontrold returns 4 lines like ``1:An:06:30  Aus:07:30`` (``--`` = unused slot)
and expects ``06:30 07:30 19:00 22:00`` for ``setTimer...`` commands.
"""
import re

EMPTY = '-'
MAX_SLOTS = 4

_SLOT = re.compile(r'\d+:An:(?P<on>--|\d{1,2}:\d{2})\s+Aus:(?P<off>--|\d{1,2}:\d{2})')
_RANGE = re.compile(r'^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$')


def format_schedule(raw):
    """vcontrold output -> '06:30-07:30, 19:00-22:00' (or '-' if no slot is set)."""
    matches = list(_SLOT.finditer(raw))
    if not matches:
        raise ValueError("not a vcontrold cycletime value: %r" % raw)
    slots = []
    for m in matches:
        if m.group('on') == '--' or m.group('off') == '--':
            continue
        slots.append('%s-%s' % (_pad(m.group('on')), _pad(m.group('off'))))
    return ', '.join(slots) or EMPTY


def to_set_args(text):
    """'06:30-07:30, 19:00-22:00' -> '06:30 07:30 19:00 22:00'; raises ValueError if invalid."""
    text = text.strip()
    if text in ('', EMPTY):
        return '-- --'  # vcontrold clears all remaining slots itself

    parts = [p.strip() for p in text.split(',') if p.strip()]
    if len(parts) > MAX_SLOTS:
        raise ValueError("at most %d time slots are supported" % MAX_SLOTS)

    minutes = []
    for part in parts:
        m = _RANGE.match(part)
        if not m:
            raise ValueError("expected HH:MM-HH:MM, got %r" % part)
        start = _to_minutes(m.group(1), m.group(2))
        end = _to_minutes(m.group(3), m.group(4))
        if start >= end:
            raise ValueError("slot %r must end after it starts" % part)
        if minutes and start < minutes[-1][1]:
            raise ValueError("slot %r overlaps or precedes the previous slot" % part)
        minutes.append((start, end))

    return ' '.join('%02d:%02d' % divmod(v, 60) for slot in minutes for v in slot)


def _to_minutes(hour, minute):
    h, m = int(hour), int(minute)
    if h > 23 or m > 59 or m % 10:
        raise ValueError("%s:%s is invalid (hours 0-23, minutes in steps of 10)" % (hour, minute))
    return h * 60 + m


def _pad(value):
    h, m = value.split(':')
    return '%02d:%s' % (int(h), m)
