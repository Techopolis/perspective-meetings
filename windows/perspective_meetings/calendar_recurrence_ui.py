"""Accessible, read-only recurring series and bounded occurrence browser."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import wx

from .calendar_recurrence import MAX_RESULTS, local_rows, sort_rows, validate_range
from .context_help import bind_context_help


class RecurringEventsDialog(wx.Dialog):
    def __init__(self, parent, store, data_dir):
        super().__init__(parent, title="Recurring events",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.owner = parent
        self.store = store
        self.data_dir = data_dir
        self.date_format = parent.date_format
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="icloud-recurrence")
        self._closed = False
        self._generation = 0
        self._future = None
        self._refresh_focus_intact = False
        self.rows = []
        self.local = []

        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(self, label=(
            "Read-only. Occurrences are shown by start date in this computer's local time zone; "
            "all-day end dates are exclusive. Unsupported iCloud patterns or exceptions are "
            "reported, not expanded. Edit or delete events in their original calendar."
        ))
        note.Wrap(self.FromDIP(720))
        root.Add(note, 0, wx.ALL | wx.EXPAND, 10)
        choices = wx.BoxSizer(wx.HORIZONTAL)
        choices.Add(wx.StaticText(self, label="&Source:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.source = wx.Choice(self, choices=["Local", "iCloud", "Combined"])
        initial = parent.source_choice.GetStringSelection()
        self.source.SetStringSelection(initial if initial in ("Local", "iCloud", "Combined") else "Local")
        choices.Add(self.source, 0, wx.RIGHT, 12)
        choices.Add(wx.StaticText(self, label="&Show:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.mode = wx.Choice(self, choices=["Series", "Occurrences"])
        self.mode.SetSelection(0)
        choices.Add(self.mode)
        root.Add(choices, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        bounds = wx.BoxSizer(wx.HORIZONTAL)
        bounds.Add(wx.StaticText(self, label=f"&From ({self.date_format.label}):"),
                   0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        today = date.today()
        self.first = wx.TextCtrl(self, value=self.date_format.format(today))
        bounds.Add(self.first, 1, wx.RIGHT, 8)
        bounds.Add(wx.StaticText(self, label=f"&Through ({self.date_format.label}, inclusive):"),
                   0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.last = wx.TextCtrl(self, value=self.date_format.format(today + timedelta(days=29)))
        bounds.Add(self.last, 1)
        root.Add(bounds, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.first.Enable(False)
        self.last.Enable(False)
        self.refresh = wx.Button(self, label="&Refresh recurring events")
        root.Add(self.refresh, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Status (read only):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(self, value="Choose a source and view, then refresh.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 58)))
        root.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Recurring &events (read only):"),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.results = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN)
        for index, (label, width) in enumerate((
            ("Source", 90), ("Title", 200), ("Start or representative", 190),
            ("End of occurrence", 190), ("Recurrence or error", 350),
        )):
            self.results.InsertColumn(index, label, width=self.FromDIP(width))
        root.Add(self.results, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.details = wx.Button(self, label="&Details...")
        root.Add(self.details, 0, wx.ALL, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.EXPAND | wx.ALL, 10)
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((900, 600)))
        self.SetMinSize(self.FromDIP((650, 400)))
        self.details.Enable(False)
        self.Bind(wx.EVT_CHOICE, self.on_change, self.source)
        self.Bind(wx.EVT_CHOICE, self.on_change, self.mode)
        self.Bind(wx.EVT_TEXT, self.on_change, self.first)
        self.Bind(wx.EVT_TEXT, self.on_change, self.last)
        self.Bind(wx.EVT_BUTTON, self.on_refresh, self.refresh)
        self.refresh.Bind(wx.EVT_KILL_FOCUS, self._refresh_lost_focus)
        self.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_selection, self.results)
        self.Bind(wx.EVT_LIST_ITEM_DESELECTED, self.on_selection, self.results)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_details, self.results)
        self.Bind(wx.EVT_BUTTON, self.on_details, self.details)
        self.Bind(wx.EVT_BUTTON, self.on_close, id=wx.ID_CLOSE)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        bind_context_help(self, {
            self.source: "Choose local, iCloud, or both. Changing the choice does not sign in.",
            self.mode: "Choose one row per series or individual occurrences within the date range.",
            self.first: "Enter the inclusive start date. Large results may require a narrower range.",
            self.last: "Enter the inclusive end date. Occurrences are selected by their start date.",
            self.refresh: "Load recurring events. iCloud may request a session-only password.",
            self.status: "Read loading status and any unsupported or uninspected events.",
            self.results: "Read-only recurring event rows. Press Enter for details and any error.",
            self.details: "Show details of the selected recurring event or unsupported case.",
        }, "Browse recurring events without changing them.", title="Recurring events help")
        self.source.SetFocus()

    def _invalidate(self):
        self._generation += 1
        self._refresh_focus_intact = False
        if self._future is not None:
            self._future.cancel()
        self.local = []
        self.rows = []
        self.results.DeleteAllItems()
        self.details.Enable(False)

    def on_change(self, _event):
        self._invalidate()
        enabled = self.mode.GetStringSelection() == "Occurrences"
        self.first.Enable(enabled)
        self.last.Enable(enabled)
        self._set_status("Choose Refresh recurring events to load this selection.")

    def _set_status(self, message):
        self.status.ChangeValue(message)
        accessible = getattr(wx, "Accessible", None)
        notify = getattr(accessible, "NotifyEvent", None)
        event = getattr(wx, "ACC_EVENT_OBJECT_VALUECHANGE", None)
        client = getattr(wx, "OBJID_CLIENT", None)
        child = getattr(wx, "ACC_SELF", None)
        if callable(notify) and all(value is not None for value in (event, client, child)):
            try:
                notify(event, self.status, client, child)
            except Exception:
                # The accessibility API is not implemented on every wx port.
                pass

    def _refresh_lost_focus(self, event):
        self._refresh_focus_intact = False
        event.Skip()

    def _finish_refresh(self, *, show_results):
        move = self._refresh_focus_intact and wx.Window.FindFocus() == self.refresh
        self._refresh_focus_intact = False
        if move:
            if show_results and self.rows:
                self.results.SetFocus()
                self.results.Select(0)
                self.results.Focus(0)
            else:
                self.status.SetFocus()

    def on_refresh(self, _event):
        mode = self.mode.GetStringSelection()
        source = self.source.GetStringSelection()
        first = last = None
        self._invalidate()
        self._refresh_focus_intact = wx.Window.FindFocus() == self.refresh
        try:
            if mode == "Occurrences":
                first = self.date_format.parse(self.first.GetValue())
                last = self.date_format.parse(self.last.GetValue())
                validate_range(first, last)
            if source in ("Local", "Combined"):
                events = self.store.iter_recurring_events(
                    first.isoformat() if first else None, last.isoformat() if last else None
                )
                self.local = local_rows(events, mode, first, last)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._set_status(str(exc))
            self._finish_refresh(show_results=False)
            return
        self._render(self.local)
        if source == "Local":
            self._set_status(f"{len(self.local)} local rows. This view is read-only.")
            self._finish_refresh(show_results=True)
            return
        if self.data_dir is None:
            self._set_status("Configure an iCloud account before browsing recurring events.")
            self._finish_refresh(show_results=False)
            return
        self._set_status("Loading iCloud recurring events; please wait.")
        self._start_icloud(mode, first, last, self._generation)

    def _start_icloud(self, mode, first, last, generation):
        from .icloud_agenda import browse_recurrences

        session = self.owner._icloud_session
        self._future = self.executor.submit(
            browse_recurrences, self.data_dir, mode, first, last, session
        )
        self._future.add_done_callback(
            lambda future: wx.CallAfter(self._loaded, generation, mode, first, last, future)
        )

    def _loaded(self, generation, mode, first, last, future):
        if self._closed or generation != self._generation or future.cancelled():
            return
        try:
            remote, status = future.result()
        except Exception as exc:
            from .icloud_agenda import ICloudPasswordRequired
            from .icloud_calendar import ICloudError

            if isinstance(exc, ICloudPasswordRequired):
                if self.owner._prompt_icloud_password(exc.email, owner=self):
                    self._start_icloud(mode, first, last, generation)
                else:
                    self._set_status("iCloud sign-in cancelled. Refresh to try again.")
                    self._finish_refresh(show_results=False)
                return
            self.owner._icloud_session = None
            message = (str(exc) if isinstance(exc, ICloudError) else
                       "Could not load iCloud recurring events; check connection and account.")
            self._set_status(f"iCloud: {message}")
            self._finish_refresh(show_results=False)
            return
        combined = sort_rows(self.local + remote)
        if len(combined) > MAX_RESULTS:
            combined = combined[:MAX_RESULTS]
            status += "; combined results truncated, including possible errors; narrow the range"
        self._render(combined)
        self._set_status(f"{len(self.rows)} rows; iCloud: {status}. This view is read-only.")
        self._finish_refresh(show_results=status == "connected")

    def _moment(self, value, *, end=False):
        if value is None:
            return "Unavailable"
        if isinstance(value, datetime):
            return self.date_format.format_datetime(value)
        return self.date_format.format(value) + (" (exclusive end)" if end else " (all day)")

    def _render(self, rows):
        self.rows = rows
        self.results.DeleteAllItems()
        for index, row in enumerate(rows):
            values = (row.source, row.title, self._moment(row.start),
                      self._moment(row.end, end=True), row.recurrence)
            self.results.InsertItem(index, values[0])
            for column, value in enumerate(values[1:], 1):
                self.results.SetItem(index, column, value)
        self.details.Enable(False)

    def on_selection(self, _event):
        self.details.Enable(0 <= self.results.GetFirstSelected() < len(self.rows))

    def on_details(self, _event):
        index = self.results.GetFirstSelected()
        if not 0 <= index < len(self.rows):
            self._set_status("Select a recurring event first.")
            return
        from .calendar_ui import EventDetailsDialog

        row = self.rows[index]
        text = (f"Source: {row.source}\nTitle: {row.title}\n"
                f"Start: {self._moment(row.start)}\nEnd: {self._moment(row.end, end=True)}\n"
                f"Recurrence: {row.recurrence}\n\n{row.details}")
        with EventDetailsDialog(self, text) as dialog:
            dialog.ShowModal()

    def _shutdown(self):
        if not self._closed:
            self._closed = True
            self._generation += 1
            self.executor.shutdown(wait=False, cancel_futures=True)

    def on_close(self, event):
        self._shutdown()
        if self.IsModal():
            self.EndModal(wx.ID_CLOSE)
        elif isinstance(event, wx.CloseEvent):
            event.Skip()
        else:
            self.Destroy()

    def on_destroy(self, event):
        if event.GetEventObject() is self:
            self._shutdown()
        event.Skip()

    def Destroy(self):
        self._shutdown()
        return super().Destroy()
