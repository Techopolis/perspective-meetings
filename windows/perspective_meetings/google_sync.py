"""Account-bound Google-to-cache synchronization; this does not sync local events.

All methods perform blocking work and belong on a worker thread. The UI must
show the affected account/calendar and explicitly obtain write confirmations.
This layer intentionally does not convert or edit the local calendar.
"""

from .google_calendar import GoogleConflict, GoogleSyncExpired
from .google_sync_store import GoogleSyncStateError


class GoogleSync:
    """Orchestrate one verified account and calendar with durable write state."""

    def __init__(self, calendar, store):
        self.calendar = calendar
        self.store = store
        self.account = calendar.account_subject
        self.calendar_id = calendar.calendar_id
        self._check_account()

    def _check_account(self):
        if self.calendar.authorization.account_subject() != self.account:
            raise GoogleSyncStateError("The Google account changed. Select the intended account again.")

    def sync(self, *, cancel_event=None):
        """Commit a complete snapshot/delta; an expired cursor requests a fresh sync."""
        self._check_account()
        plan = self.store.plan(self.account, self.calendar_id)
        try:
            batch = self.calendar.sync(plan.cursor)
        except GoogleSyncExpired:
            self.store.mark_sync_expired(plan)
            raise
        if cancel_event and cancel_event.is_set():
            raise GoogleSyncStateError("The Google operation was cancelled.")
        self._check_account()
        self.store.apply(plan, batch)
        return batch

    def queue(self, operation, *, event_id=None, changes=None):
        """Stage a remote action. This never changes the separate local calendar."""
        if self.calendar.read_only:
            raise GoogleSyncStateError("This Google connection is read-only.")
        self._check_account()
        return self.store.queue(self.account, self.calendar_id, operation,
                                event_id=event_id, changes=changes)

    def send(self, event_id, *, confirmed, notifications_confirmed, send_updates,
             delete_confirmed=False):
        """Send one staged action after explicit confirmation; never auto-retry it."""
        self._check_account()
        pending = [row for row in self.store.pending(self.account, self.calendar_id)
                   if row["event_id"] == event_id]
        if len(pending) != 1 or pending[0]["state"] != "queued":
            raise GoogleSyncStateError("This change needs sync or review before sending.")
        item = pending[0]
        self.calendar._write_options(
            confirmed=confirmed, notifications_confirmed=notifications_confirmed,
            send_updates=send_updates,
        )
        if item["operation"] == "delete" and delete_confirmed is not True:
            raise ValueError("Confirm deletion separately before deleting this Google event.")
        self.store.begin_write(self.account, self.calendar_id, event_id)
        try:
            options = {"confirmed": confirmed, "notifications_confirmed": notifications_confirmed,
                       "send_updates": send_updates}
            if item["operation"] == "create":
                result = self.calendar.create_event(item["changes"], event_id=event_id, **options)
            elif item["operation"] == "update":
                result = self.calendar.update_event(event_id, item["base_etag"], item["changes"], **options)
            else:
                result = self.calendar.delete_event(
                    event_id, item["base_etag"], delete_confirmed=delete_confirmed, **options)
        except GoogleConflict:
            self.store.mark_conflict(self.account, self.calendar_id, event_id)
            raise
        self.store.complete_write(self.account, self.calendar_id, event_id, result)
        return result
