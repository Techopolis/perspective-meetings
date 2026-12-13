"""In-app reminders; no operating-system notification registration is used."""

import sqlite3
import time
from datetime import date

import wx

from .calendar_store import CalendarStore
from .context_help import bind_context_help
from .date_format import for_window
from .reminders import dismiss_reminder, due_reminders, snooze_reminder


class ReminderScheduler:
    """Own on the wx UI thread for the lifetime of the main frame."""

    def __init__(self, parent, database_path, interval_ms=30000, on_due=None):
        self.parent = parent
        self.store = CalendarStore(database_path)
        self.interval_ms = interval_ms
        self.on_due = on_due
        self.timer = wx.Timer(parent)
        self._running = False
        self._checking = False
        parent.Bind(wx.EVT_TIMER, self._on_timer, self.timer)

    def start(self):
        if not self._running:
            self._running = True
            self.timer.Start(self.interval_ms)
            self.check_now()

    def stop(self):
        if self.store is not None:
            self._running = False
            self.timer.Stop()
            self.parent.Unbind(wx.EVT_TIMER, handler=self._on_timer, source=self.timer)
            self.store.close()
            self.store = None

    def _on_timer(self, _event):
        self.check_now()

    def check_now(self):
        if not self._running or self._checking:
            return
        self._checking = True
        try:
            # Re-read after each modal dialog: edits/deletions can happen in nested loops.
            while self._running:
                due = due_reminders(self.store)
                if not due:
                    break
                reminder = due[0]
                if self.on_due is not None:
                    try:
                        # The callback receives no event data, links, or passcodes.
                        self.on_due()
                    except (OSError, RuntimeError):
                        wx.MessageBox(
                            "The optional system notification could not be shown. "
                            "The in-app reminder is still available.",
                            "Local reminders", wx.OK | wx.ICON_WARNING, self.parent,
                        )
                dialog = wx.MessageDialog(
                    self.parent,
                    f"Reminder: {reminder['title']}\n"
                    f"Date: {for_window(self.parent).format(date.fromisoformat(reminder['date']))}\n"
                    f"Time: {reminder['start']}–{reminder['end']}"
                    f"{' (ends next day)' if reminder.get('overnight') else ''}\n\n"
                    "Snooze for 5 minutes?\n\n"
                    "Choose No to dismiss. Alerts appear only while the app is running "
                    "and the device is awake.",
                    "Local reminder",
                    wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION,
                )
                dialog.SetYesNoCancelLabels("Snooze 5 minutes", "Dismiss", "Later")
                try:
                    result = dialog.ShowModal()
                finally:
                    dialog.Destroy()
                if not self._running:
                    break
                if result == wx.ID_NO:
                    dismiss_reminder(self.store, reminder["id"])
                else:
                    snooze_reminder(self.store, reminder["id"], 5)
        except (ValueError, sqlite3.Error, OSError, OverflowError) as exc:
            self.timer.Stop()
            self._running = False
            wx.MessageBox(
                f"Reminder checking stopped: {exc}",
                "Local reminders", wx.OK | wx.ICON_ERROR, self.parent,
            )
        finally:
            self._checking = False


class RemindersDialog(wx.Dialog):
    def __init__(self, parent, store):
        super().__init__(parent, title="Local reminders",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.date_format = for_window(parent)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Event times use this computer's current local time zone. In-app alerts "
                        "require the app to be running and the device awake. Overdue reminders "
                        "expire when their event ends."
        )
        notice.Wrap(self.FromDIP(550))
        root.Add(notice, 0, wx.ALL, 10)
        root.Add(wx.StaticText(self, label="&Reminders:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.reminders = wx.ListBox(self)
        root.Add(self.reminders, 1, wx.EXPAND | wx.ALL, 10)
        lead_row = wx.BoxSizer(wx.HORIZONTAL)
        lead_row.Add(wx.StaticText(self, label="Lead time in &minutes:"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.lead = wx.TextCtrl(self, value="15")
        lead_row.Add(self.lead)
        root.Add(lead_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        edit_row = wx.BoxSizer(wx.HORIZONTAL)
        self.add = wx.Button(self, label="&Add another for selected event")
        self.edit = wx.Button(self, label="&Update lead time")
        self.delete = wx.Button(self, label="De&lete reminder")
        for button in (self.add, self.edit, self.delete):
            edit_row.Add(button, 0, wx.RIGHT, 8)
        root.Add(edit_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.snooze = wx.Button(self, label="&Snooze 5 minutes")
        self.dismiss = wx.Button(self, label="&Dismiss")
        close = wx.Button(self, wx.ID_CLOSE, label="&Close")
        row.Add(self.snooze, 0, wx.RIGHT, 8)
        row.Add(self.dismiss, 0, wx.RIGHT, 8)
        row.Add(close)
        root.Add(row, 0, wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((540, 300)))
        self.Bind(wx.EVT_BUTTON, self.on_snooze, self.snooze)
        self.Bind(wx.EVT_BUTTON, self.on_dismiss, self.dismiss)
        self.Bind(wx.EVT_BUTTON, self.on_add, self.add)
        self.Bind(wx.EVT_BUTTON, self.on_edit, self.edit)
        self.Bind(wx.EVT_BUTTON, self.on_delete, self.delete)
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.reminders)
        self.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CLOSE), close)
        self.refresh()
        bind_context_help(
            self,
            {
                self.reminders: "Use the arrow keys to select a local reminder. The list shows "
                                "the event, lead time, and reminder state.",
                self.lead: "Enter a whole number of minutes before the event, from 0 to 525600. "
                           "Use Add another or Update lead time to apply it.",
                self.add: "Add another reminder for the event of the selected reminder, using "
                          "the lead time entered above.",
                self.edit: "Update the selected reminder's lead time and make it pending again.",
                self.delete: "Delete the selected reminder after confirmation; the event remains.",
                self.snooze: "Snooze the selected reminder for five minutes.",
                self.dismiss: "Dismiss the selected reminder without deleting the event.",
                close: "Close the reminders list and return to the application.",
            },
            "Manage local event reminders here. In-app alerts require the application to be "
            "running and the device awake; delivery is not guaranteed. Reminders expire when "
            "their event ends. Press Escape or choose Close to return.",
            title="Local Reminders Help",
        )

    def refresh(self):
        self.items = self.store.list_reminders()
        self.reminders.Set([
            f"{self.date_format.format(date.fromisoformat(r['date']))} {r['start']} — "
            f"{r['title']} — {r['lead_minutes']} minutes before "
            f"{'(ends next day) ' if r.get('overnight') else ''}"
            f"— {r['state']}" + (" (snoozed)" if r["snooze_until"] else "")
            for r in self.items
        ])

    def _change(self, snooze):
        index = self.reminders.GetSelection()
        if index == wx.NOT_FOUND:
            wx.MessageBox("Select a reminder.", "Local reminders", wx.OK, self)
            return
        try:
            reminder_id = self.items[index]["id"]
            if snooze:
                snooze_reminder(self.store, reminder_id, 5, time.time())
            else:
                dismiss_reminder(self.store, reminder_id)
            self.refresh()
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not update reminder", wx.OK | wx.ICON_ERROR, self)

    def on_snooze(self, _event):
        self._change(True)

    def on_dismiss(self, _event):
        self._change(False)

    def on_select(self, _event):
        index = self.reminders.GetSelection()
        if index != wx.NOT_FOUND:
            self.lead.SetValue(str(self.items[index]["lead_minutes"]))

    def _edit_reminder(self, action):
        index = self.reminders.GetSelection()
        if index == wx.NOT_FOUND:
            wx.MessageBox("Select a reminder.", "Local reminders", wx.OK, self)
            return
        reminder = self.items[index]
        try:
            if action == "delete":
                if wx.MessageBox(
                    "Delete the selected reminder?", "Delete reminder",
                    wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
                ) != wx.YES:
                    return
                self.store.delete_reminder(reminder["id"])
            else:
                text = self.lead.GetValue()
                if not text.isdigit():
                    raise ValueError("Enter a reminder lead time in whole minutes.")
                if action == "add":
                    self.store.add_reminder(reminder["event_id"], int(text))
                else:
                    self.store.edit_reminder(reminder["id"], int(text))
            self.refresh()
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not update reminder", wx.OK | wx.ICON_ERROR, self)

    def on_add(self, _event):
        self._edit_reminder("add")

    def on_edit(self, _event):
        self._edit_reminder("edit")

    def on_delete(self, _event):
        self._edit_reminder("delete")


def open_reminders(parent, database_path):
    try:
        store = CalendarStore(database_path)
        try:
            with RemindersDialog(parent, store) as dialog:
                return dialog.ShowModal()
        finally:
            store.close()
    except (ValueError, sqlite3.Error, OSError) as exc:
        wx.MessageBox(str(exc), "Could not open reminders", wx.OK | wx.ICON_ERROR, parent)
        return wx.ID_CANCEL
