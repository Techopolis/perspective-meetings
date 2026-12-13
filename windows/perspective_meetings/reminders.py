"""Local reminder reconciliation independent of the GUI."""

import time
from datetime import datetime, timedelta


def due_reminders(store, now=None):
    """Reconcile pending reminders against the current system-local time zone.

    Event times are system-local wall times. Overnight events end on the
    following local date. Clock and time-zone changes take effect on the next
    poll. Missed reminders remain eligible until the event ends, then expire.
    """
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).date()
    due = []
    for reminder in store.list_reminders():
        if reminder["state"] != "pending":
            continue
        event_day = datetime.fromisoformat(reminder["date"]).date()
        end_day = event_day + (timedelta(days=1) if reminder.get("overnight") else timedelta())
        if end_day < today:
            store.set_reminder_state(reminder["id"], "expired")
            continue
        # A lead time is at most 365 days. Avoid platform timestamp overflow
        # for distant dates, unless a snooze explicitly brings one closer.
        if event_day.toordinal() - today.toordinal() > 366:
            if reminder["snooze_until"] is not None and now >= reminder["snooze_until"]:
                due.append(reminder)
            continue
        start = datetime.fromisoformat(
            f"{reminder['date']}T{reminder['start']}"
        ).timestamp()
        end = datetime.fromisoformat(
            f"{end_day.isoformat()}T{reminder['end']}"
        ).timestamp()
        if now >= end:
            store.set_reminder_state(reminder["id"], "expired")
            continue
        trigger = start - reminder["lead_minutes"] * 60
        if reminder["snooze_until"] is not None:
            trigger = reminder["snooze_until"]
        if now >= trigger:
            due.append(reminder)
    return due


def snooze_reminder(store, reminder_id, minutes, now=None):
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 1440:
        raise ValueError("Snooze must be between 1 and 1440 minutes.")
    now = time.time() if now is None else now
    store.set_reminder_state(reminder_id, "pending", now + minutes * 60)


def dismiss_reminder(store, reminder_id):
    store.set_reminder_state(reminder_id, "dismissed")
