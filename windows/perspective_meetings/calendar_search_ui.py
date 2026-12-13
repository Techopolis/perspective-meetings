"""Standalone, read-only calendar search dialog."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import wx

from . import calendar_search
from .calendar_sources import sort_items
from .context_help import bind_context_help
from .date_format import for_window
from .icloud_agenda import ICloudPasswordRequired


def _summary(reports, count, cloud_failed=False):
    parts = [f"{count} matching events."]
    if any(report.local_unsupported_fields for report in reports):
        parts.append("Local descriptions and participants are not stored and cannot be searched.")
    for attribute, message in (
        ("recurring_events", "recurring resources could not be expanded"),
        ("unsupported_events", "events could not be searched"),
        ("failed_calendars", "iCloud calendars could not be loaded"),
        ("omitted_calendars", "calendars omitted by the search limit"),
        ("omitted_events", "events omitted by the search limit"),
        ("partially_searchable_events", "events had partially searchable participants"),
        ("truncated_recurrences", "recurring resources were truncated by search limits"),
    ):
        total = sum(getattr(report, attribute) for report in reports)
        if total:
            parts.append(f"{total} {message}.")
    if any(report.close_failed for report in reports):
        parts.append("The iCloud session could not be cleanly closed.")
    if any(report.truncated_local for report in reports):
        parts.append("Local search was truncated at 10000 events.")
    if cloud_failed:
        parts.append("iCloud could not be searched; results may be incomplete.")
    hits = [hit for report in reports for hit in report.hits]
    for field in ("description", "participants"):
        missing = sum(field in hit.missing_fields for hit in hits)
        if missing:
            parts.append(f"{missing} matches have no {field} field.")
    parts.append("iCloud recurring search supports all-day, UTC and supported IANA time-zone "
                 "daily, weekly, monthly and yearly series. Unsupported rules, time zones or "
                 "exceptions are omitted and reported. "
                 "Recurring results are read-only; open Apple Calendar to make changes.")
    return " ".join(parts)


class CalendarSearchDialog(wx.Dialog):
    """Search on the UI thread locally and in a worker for iCloud."""

    def __init__(self, parent, store, data_dir, current_source, current_date,
                 date_formatter=None, session=None):
        if current_source not in ("Local", "iCloud", "Combined", "All", "Google", "Outlook"):
            raise ValueError("Choose a supported calendar view.")
        if type(current_date) is not date:
            raise ValueError("Choose a valid calendar date.")
        super().__init__(parent, title="Search calendar", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.data_dir = data_dir
        self.current_source = current_source
        self.date_format = date_formatter or for_window(parent)
        self._calendar_parent = parent
        self._session = session if not hasattr(parent, "_icloud_session") else None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="calendar-search")
        self._closed = False
        self._generation = 0
        self._hits = []
        self.selected_result = None

        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Search titles, descriptions, and participants. "
                               "Dates use this computer's local time."), 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="Search &text:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.query = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        root.Add(self.query, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Search &source:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        current_label = (f"Current source ({current_source})"
                         if current_source in ("Local", "iCloud", "Combined")
                         else f"Current source ({current_source}; search not supported)")
        self.source = wx.Choice(self, choices=[current_label,
                                               "Local and iCloud"])
        self.source.SetSelection(0)
        root.Add(self.source, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label=f"&From date ({self.date_format.label}):"),
                 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.start = wx.TextCtrl(self, value=self.date_format.format(current_date))
        root.Add(self.start, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label=f"&Through date ({self.date_format.label}):"),
                 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        end = current_date + timedelta(days=min(30, date.max.toordinal() - current_date.toordinal()))
        self.end = wx.TextCtrl(self, value=self.date_format.format(end))
        root.Add(self.end, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.search_button = wx.Button(self, label="&Search")
        root.Add(self.search_button, 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="Search &results:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.results = wx.ListBox(self, style=wx.LB_SINGLE | wx.WANTS_CHARS)
        root.Add(self.results, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Search status and limitations:"), 0,
                 wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.status = wx.TextCtrl(self, value="Enter search text and choose Search.",
                                  style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 80))
        root.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.open_button = wx.Button(self, label="&Go to selected result")
        self.open_button.Disable()
        buttons.Add(self.open_button, 0, wx.RIGHT, 8)
        self.cancel_button = wx.Button(self, wx.ID_CANCEL, "Cancel")
        buttons.Add(self.cancel_button, 0)
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((480, 520)))
        self.SetSize(self.FromDIP((620, 680)))
        self.SetEscapeId(wx.ID_CANCEL)
        self.search_button.SetDefault()
        self.query.SetFocus()
        self.Bind(wx.EVT_BUTTON, self.on_search, self.search_button)
        self.Bind(wx.EVT_TEXT_ENTER, self.on_search, self.query)
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.results)
        self.Bind(wx.EVT_LISTBOX_DCLICK, self.on_open, self.results)
        self.results.Bind(wx.EVT_KEY_DOWN, self.on_result_key)
        self.Bind(wx.EVT_BUTTON, self.on_open, self.open_button)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        bind_context_help(self, {
            self.query: "Enter text to match without regard to case in titles, descriptions, "
                        "or participants. Local events do not store descriptions or participants.",
            self.source: "Choose the current supported source or Local and iCloud. "
                         "Google, Outlook, and All cannot be searched here.",
            self.start: "Enter the inclusive first event start date using the displayed date format.",
            self.end: "Enter the inclusive last event start date. Long searches can be truncated.",
            self.search_button: "Search the selected sources without changing any events. "
                                "iCloud runs in the background and may request a session password.",
            self.results: "Use the arrow keys to select a result. Press Enter to go to it. "
                          "iCloud recurring occurrences are read-only.",
            self.status: "Read search progress, failures, truncation and unsupported event notices.",
            self.open_button: "Return the selected result to the calendar for navigation. "
                              "This does not edit an event or open a meeting link.",
            self.cancel_button: "Close search without selecting a result or changing events.",
        }, "Search event start dates and text. Local descriptions and participants are not stored. "
           "Some iCloud recurring events and exceptions are unsupported and are reported in status. "
           "Recurring results are read-only.",
            title="Calendar Search Help")

    def _set_status(self, message):
        self.status.SetValue(message)
        wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, self.status, wx.OBJID_CLIENT, wx.ACC_SELF)

    def _enable_search(self, enabled):
        for control in (self.query, self.source, self.start, self.end, self.search_button):
            control.Enable(enabled)

    def on_search(self, _event):
        invalid_control = self.query
        try:
            text = self.query.GetValue()
            if not text.strip():
                raise ValueError("Enter search text.")
            invalid_control = self.start
            first = self.date_format.parse(self.start.GetValue())
            invalid_control = self.end
            last = self.date_format.parse(self.end.GetValue())
            if last < first:
                raise ValueError("The end date must not precede the start date.")
        except ValueError as exc:
            self._set_status(str(exc))
            invalid_control.SetFocus()
            return
        self._generation += 1
        generation = self._generation
        self.selected_result = None
        self._hits = []
        self.results.Clear()
        self.open_button.Disable()
        scope = self.current_source if self.source.GetSelection() == 0 else "Combined"
        if scope not in ("Local", "iCloud", "Combined"):
            self._set_status("This source cannot be searched here. Choose Local and iCloud.")
            self.source.SetFocus()
            return
        reports = []
        if scope in ("Local", "Combined"):
            try:
                reports.append(calendar_search.search_events(
                    self.store, text, source="Local", start_date=first, end_date=last
                ))
            except Exception:  # noqa: BLE001 - storage errors may contain private data
                self._set_status("The local calendar could not be searched.")
                self.status.SetFocus()
                return
        if scope == "Local":
            self._show_reports(reports)
            return
        self._set_status("Searching iCloud. Please wait.")
        self.status.SetFocus()
        self._enable_search(False)
        self._start_cloud(text, first, last, reports, generation, allow_prompt=True)

    def _start_cloud(self, text, first, last, reports, generation, *, allow_prompt):
        session = getattr(self._calendar_parent, "_icloud_session", self._session)
        future = self._executor.submit(calendar_search.search_events, None, text, source="iCloud",
                                       start_date=first, end_date=last, data_dir=self.data_dir,
                                       session=session)
        future.add_done_callback(lambda done: wx.CallAfter(
            self._cloud_done, done, text, first, last, reports, generation, allow_prompt
        ))

    def _cloud_done(self, future, text, first, last, reports, generation, allow_prompt):
        if self._closed or generation != self._generation:
            return
        try:
            reports.append(future.result())
        except ICloudPasswordRequired as exc:
            self._session = None
            prompt = getattr(self._calendar_parent, "_prompt_icloud_password", None)
            if allow_prompt and callable(prompt):
                try:
                    accepted = prompt(exc.email, owner=self)
                except Exception:  # noqa: BLE001 - do not expose sign-in details
                    accepted = False
                if self._closed or generation != self._generation:
                    return
                self.status.SetFocus()
                if accepted and getattr(self._calendar_parent, "_icloud_session", None):
                    self._start_cloud(text, first, last, reports, generation, allow_prompt=False)
                    return
            self._enable_search(True)
            self._show_reports(reports, cloud_failed=True, restore_focus=True,
                               detail="iCloud sign-in was not completed.")
            return
        except Exception:  # noqa: BLE001 - never display provider data
            self._enable_search(True)
            self._show_reports(reports, cloud_failed=True, restore_focus=True)
            return
        self._enable_search(True)
        self._show_reports(reports, restore_focus=True)

    def _show_reports(self, reports, cloud_failed=False, *, restore_focus=False, detail=""):
        hits = [hit for report in reports for hit in report.hits]
        order = {id(item): index for index, item in enumerate(sort_items([hit.item for hit in hits]))}
        self._hits = sorted(hits, key=lambda hit: order[id(hit.item)])
        self.results.Clear()
        for hit in self._hits:
            item = hit.item
            when = (self.date_format.format_datetime(item.start) if isinstance(item.start, datetime)
                    else self.date_format.format(item.start))
            readonly = " (recurring, read-only)" if item.raw.get("read_only") else ""
            fields = ", ".join(sorted(hit.matched_fields))
            self.results.Append(f"{item.source}: {when} — {item.title}{readonly} (matched: {fields})")
        self._set_status(_summary(reports, len(self._hits), cloud_failed)
                         + (" " + detail if detail else ""))
        if self._hits:
            self.results.SetSelection(0)
            self.open_button.Enable()
        else:
            self.open_button.Disable()
        if restore_focus and self.status.HasFocus():
            target = self.results if self._hits else self.status if cloud_failed else self.query
            target.SetFocus()

    def on_select(self, _event):
        self.open_button.Enable(self.results.GetSelection() != wx.NOT_FOUND)

    def on_result_key(self, event):
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.on_open(event)
        else:
            event.Skip()

    def on_open(self, _event):
        index = self.results.GetSelection()
        if 0 <= index < len(self._hits):
            self.selected_result = self._hits[index]
            self.EndModal(wx.ID_OK)

    def _close(self):
        if not self._closed:
            self._closed = True
            self._generation += 1
            self._session = None
            self._executor.shutdown(wait=False, cancel_futures=True)

    def on_destroy(self, event):
        if event.GetEventObject() is self:
            self._close()
        event.Skip()

    def Destroy(self):
        self._close()
        return super().Destroy()


def open_search(parent, store, data_dir, current_source, current_date, date_formatter=None, session=None):
    """Return a selected SearchHit for navigation, or None on cancel.

    ``store`` belongs to the calling UI thread. ``date_formatter`` is a
    DateFormat-compatible object. The CalendarDialog parent's in-memory
    ``_icloud_session`` is used and its sign-in prompt owns any new password.
    ``session`` is a fallback only for callers without that parent attribute.
    No credentials are returned or saved. Recurring hits are read-only.
    """
    dialog = CalendarSearchDialog(parent, store, data_dir, current_source, current_date,
                                  date_formatter, session)
    try:
        return dialog.selected_result if dialog.ShowModal() == wx.ID_OK else None
    finally:
        dialog.Destroy()
