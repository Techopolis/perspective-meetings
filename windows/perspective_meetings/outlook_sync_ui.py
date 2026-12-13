"""Review-driven synchronization of explicitly paired local and Outlook events."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import wx
from wx.lib.scrolledpanel import ScrolledPanel

from .calendar_store import CalendarStore
from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .outlook import OutlookClient
from .outlook_details import OutlookDetailsReader
from .outlook_sync import OutlookSync, SyncError


class OutlookSyncDialog(wx.Dialog):
    def __init__(self, parent, data_dir, meeting_database, local_events, outlook_items):
        super().__init__(parent, title="Outlook event synchronization",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.data_dir = Path(data_dir)
        self.meeting_database = Path(meeting_database)
        self.local_events = list(local_events)
        self.outlook_items = list(outlook_items)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="outlook-sync")
        self.timer = wx.Timer(self)
        self.client = None
        self.future = None
        self.callback = None

        panel = ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            panel, label="Pair existing events, then review supported title and time changes in "
            "either direction. Enable Outlook-to-local changes while the pair is still unchanged. "
            "Both events must initially have matching titles and times. Only ordinary "
            "single events without attendees or online-meeting metadata are supported. "
            "Synchronization is not automatic. A local journal records "
            "the pairing and write state. The lists show the current calendar view.",
        )
        notice.Wrap(self.FromDIP(650))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="&Local event:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.local_choice = wx.Choice(panel, choices=[
            f"{self.date_format.display_iso(event['date'])} {event['start']}–{event['end']}  {event['title']}  ID: {event['id']}"
            for event in self.local_events
        ])
        root.Add(self.local_choice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="&Outlook event:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.outlook_choice = wx.Choice(panel, choices=[
            f"{self.date_format.display_iso(str(item.start))} to {self.date_format.display_iso(str(item.end))}  {item.title}  ID: {item.event_id}"
            for item in self.outlook_items
        ])
        root.Add(self.outlook_choice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="Local event IANA time &zone (for example America/Denver):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.zone = wx.TextCtrl(panel)
        self.zone.SetMaxLength(128)
        root.Add(self.zone, 0, wx.ALL | wx.EXPAND, 10)
        self.pair_button = wx.Button(panel, label="&Pair selected events...")
        self.review_button = wx.Button(panel, label="&Review local changes...")
        self.enable_pull_button = wx.Button(panel, label="Enable Outlook-to-local &review...")
        self.pull_button = wx.Button(panel, label="Review &Outlook changes...")
        self.recover_button = wx.Button(panel, label="Review &pending operation...")
        for button in (self.pair_button, self.review_button, self.enable_pull_button,
                       self.pull_button, self.recover_button):
            root.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.status = wx.StaticText(panel, label="Choose both events and their local time zone.")
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        self.close_button = wx.Button(panel, wx.ID_CANCEL, label="&Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 10)
        panel.SetSizer(root)
        panel.SetupScrolling()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetSize(self.FromDIP((700, 600)))
        self.SetMinSize(self.FromDIP((500, 300)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self.timer)
        self.Bind(wx.EVT_BUTTON, self.on_pair, self.pair_button)
        self.Bind(wx.EVT_BUTTON, self.on_review, self.review_button)
        self.Bind(wx.EVT_BUTTON, self.on_enable_pull, self.enable_pull_button)
        self.Bind(wx.EVT_BUTTON, self.on_pull, self.pull_button)
        self.Bind(wx.EVT_BUTTON, self.on_recover, self.recover_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.local_choice: "Choose an existing local event in this calendar view.",
            self.outlook_choice: "Choose its corresponding existing Outlook event.",
            self.zone: "Enter the IANA time zone of the local event, such as America/Denver. "
                       "Ambiguous and nonexistent local times are rejected.",
            self.pair_button: "Read and preview both matching events, then explicitly confirm pairing.",
            self.review_button: "Preview supported local changes before confirming an Outlook update.",
            self.enable_pull_button: "After pairing, enable review of Outlook changes while both "
                                     "events still match. No event is changed.",
            self.pull_button: "Preview supported Outlook title and time changes before applying "
                              "them to the local event.",
            self.recover_button: "Review a pending operation; never retry an uncertain write automatically.",
            self.close_button: "Close when no background operation is running.",
        }, "Pair matching events and review changes in either direction. F1 never changes an event.",
            title="Outlook synchronization help")
        self.local_choice.SetFocus()

    def _selection(self):
        local_index = self.local_choice.GetSelection()
        remote_index = self.outlook_choice.GetSelection()
        zone = self.zone.GetValue().strip()
        if (not 0 <= local_index < len(self.local_events)
                or not 0 <= remote_index < len(self.outlook_items) or not zone):
            self.status.SetLabel("Choose both events and enter the local event's IANA time zone.")
            return None
        return self.local_events[local_index], self.outlook_items[remote_index], zone

    def _start(self, operation, callback):
        if self.future is not None:
            return
        if self.client is None and wx.MessageBox(
            "This tool needs Outlook calendar write permission. A browser sign-in may open; "
            "use the connected account. Continue?",
            "Outlook write access", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        for control in (self.local_choice, self.outlook_choice, self.zone, self.pair_button,
                        self.review_button, self.enable_pull_button, self.pull_button,
                        self.recover_button, self.close_button):
            control.Enable(False)
        self.status.SetLabel("Working with Outlook; please wait.")

        def run():
            if self.client is None:
                client = OutlookClient(self.data_dir)
                if client.restore() is None:
                    raise ValueError("Outlook is not connected.")
                client.authorize_write()
                self.client = client
            store = CalendarStore(self.meeting_database)
            sync = None
            try:
                sync = OutlookSync(store, self.client, self.data_dir / "outlook-sync.sqlite3",
                                   details_reader=OutlookDetailsReader(self.client))
                return operation(sync), self.client.account.get("username") or "Microsoft account"
            finally:
                if sync is not None:
                    sync.close()
                store.close()

        self.callback = callback
        log_event("outlook_sync", status="started")
        self.future = self.executor.submit(run)
        self.timer.Start(100)

    def _on_timer(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        for control in (self.local_choice, self.outlook_choice, self.zone, self.pair_button,
                        self.review_button, self.enable_pull_button, self.pull_button,
                        self.recover_button, self.close_button):
            control.Enable(True)
        try:
            result, account = future.result()
        except Exception as exc:
            log_event("outlook_sync", status="failed", reason="unexpected")
            message = str(exc) if isinstance(exc, SyncError) else (
                "Outlook operation failed. A write might have succeeded; check Outlook and "
                "guest messages before reviewing the pending operation. No automatic retry was made."
            )
            self.status.SetLabel(message)
            return
        log_event("outlook_sync", status="success")
        callback(result, account)

    def on_pair(self, _event):
        selected = self._selection()
        if selected is None:
            return
        local, remote, zone = selected
        self._start(
            lambda sync: sync.preview_bind(local["id"], remote.event_id, zone=zone),
            lambda preview, account: self._pair_preview(preview, account),
        )

    def _pair_preview(self, preview, account):
        local, remote = preview.local, preview.remote
        if wx.MessageBox(
            f"Account: {account}\nPrimary calendar\nLocal: {local['title']} "
            f"{self.date_format.display_iso(local['date'])} {local['start']}–{local['end']} ({preview.zone})\n"
            f"Local ID: {preview.local_id}\n"
            f"Outlook: {remote.subject} {self.date_format.display_iso(remote.start)} to {self.date_format.display_iso(remote.end)} UTC\n"
            f"Outlook ID: {preview.remote_id}\n\nPair these events without changing them?",
            "Confirm Outlook pairing", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        self._start(
            lambda sync: sync.bind(preview, confirmed=True),
            lambda _, account: self.status.SetLabel("Events paired; neither event was changed."),
        )

    def on_review(self, _event):
        selected = self._selection()
        if selected is None:
            return
        local, remote, zone = selected
        self._start(
            lambda sync: sync.preview_update(local["id"], remote.event_id, zone=zone),
            lambda preview, account: self._update_preview(preview, account, zone),
        )

    def _update_preview(self, preview, account, zone):
        confirmed = wx.MessageBox(
            f"Account: {account}\nPrimary calendar\n"
            f"Outlook title: {preview.old_subject}\nLocal title: {preview.new_subject}\n\n"
            f"Outlook time: {self.date_format.display_iso(str(preview.old_start))} to {self.date_format.display_iso(str(preview.old_end))}\n"
            f"Proposed time: {self.date_format.display_iso(str(preview.new_start))} to {self.date_format.display_iso(str(preview.new_end))}\n"
            f"Local event zone: {preview.zone}\n\n"
            "Apply this reviewed change to Outlook? Outlook may send updates or notifications.",
            "Confirm Outlook update", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES
        if confirmed:
            confirmed = wx.MessageBox(
                "Outlook may propagate this change or send notifications. Continue?",
                "Outlook notification consequences",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) == wx.YES
        if confirmed:
            self._start(
                lambda sync: sync.apply(preview, zone=zone, confirmed=True),
                lambda _, account: self.status.SetLabel("Reviewed Outlook update applied."),
            )
        else:
            self._start(
                lambda sync: sync.cancel(preview),
                lambda _, account: self.status.SetLabel("Update preview discarded; no event changed."),
            )

    def on_enable_pull(self, _event):
        selected = self._selection()
        if selected is None:
            return
        local, remote, zone = selected
        self._start(
            lambda sync: sync.preview_pull_setup(local["id"], remote.event_id, zone=zone),
            self._pull_setup_preview,
        )

    def _pull_setup_preview(self, preview, account):
        local, remote = preview.local, preview.remote
        if wx.MessageBox(
            f"Account: {account}\nPrimary calendar\nLocal: {local['title']} "
            f"{self.date_format.display_iso(local['date'])} {local['start']}–{local['end']} ({preview.zone})\n"
            f"Local ID: {preview.local_id}\n"
            f"Outlook: {remote.subject} {self.date_format.display_iso(remote.start)} to {self.date_format.display_iso(remote.end)} UTC\n"
            f"Outlook ID: {preview.remote_id}\n\n"
            "Confirm this is the intended local time zone and these are the same events. "
            "Enable review of future Outlook title and time changes? No event will change. "
            "Other Outlook changes will block a pull.",
            "Enable Outlook-to-local review",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) == wx.YES:
            self._start(
                lambda sync: sync.enable_pull(preview, confirmed=True),
                lambda _, account: self.status.SetLabel("Outlook-to-local review enabled; no event changed."),
            )

    def on_pull(self, _event):
        selected = self._selection()
        if selected is None:
            return
        local, remote, zone = selected
        self._start(
            lambda sync: sync.preview_pull(local["id"], remote.event_id, zone=zone),
            self._pull_preview,
        )

    def _pull_preview(self, preview, account):
        if wx.MessageBox(
            f"Account: {account}\nLocal ID: {preview.local_id}\n"
            f"Outlook ID: {preview.remote_id}\nLocal title: {preview.old_subject}\n"
            f"Outlook title: {preview.new_subject}\n\n"
            f"Local time: {self.date_format.display_iso(str(preview.old_start))} to {self.date_format.display_iso(str(preview.old_end))}\n"
            f"Outlook time: {self.date_format.display_iso(str(preview.new_start))} to {self.date_format.display_iso(str(preview.new_end))}\n"
            f"Local event zone: {preview.zone}\n\n"
            "Apply these changes to the local event? Changing its date or start time "
            "resets its reminders and clears snoozes. The meeting link is preserved.",
            "Confirm local calendar update",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            self._start(
                lambda sync: sync.apply_pull(preview, confirmed=True),
                lambda _, account: self.status.SetLabel("Reviewed changes applied to the local event."),
            )
        else:
            self._start(
                lambda sync: sync.discard_pull_ready(
                    preview.local_id, preview.remote_id, zone=preview.zone, confirmed=True),
                lambda _, account: self.status.SetLabel("Pull preview discarded; no event changed."),
            )

    def on_recover(self, _event):
        selected = self._selection()
        if selected is None:
            return
        local, remote, zone = selected
        self._start(
            lambda sync: sync.status(local["id"], remote.event_id, zone=zone),
            lambda status, account: self._recovery_status(local["id"], remote.event_id,
                                                          zone, status, account),
        )

    def _recovery_status(self, local_id, remote_id, zone, status, account):
        if status == "idle":
            self.status.SetLabel("There is no pending Outlook operation for this pair.")
        elif status in ("ready", "pull_ready"):
            if wx.MessageBox(
                f"Account: {account}\nDiscard the unexecuted preview? No event will be changed.",
                "Discard Outlook preview", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
            ) == wx.YES:
                def discard(sync):
                    if status == "pull_ready":
                        return sync.discard_pull_ready(local_id, remote_id, zone=zone, confirmed=True)
                    return sync.discard_ready(local_id, remote_id, zone=zone, confirmed=True)
                self._start(discard,
                            lambda _, account: self.status.SetLabel("Unexecuted preview discarded."))
        elif status == "inflight":
            self._start(
                lambda sync: sync.preview_resolution(local_id, remote_id, zone=zone),
                lambda preview, current_account: self._resolution_preview(preview, current_account),
            )
        else:
            self.status.SetLabel("Unknown operation state; no action was taken.")

    def _resolution_preview(self, preview, account):
        remote = preview.remote
        if wx.MessageBox(
            f"Account: {account}\nOutlook event: {remote.subject}\n"
            f"Outlook time: {self.date_format.display_iso(remote.start)} to {self.date_format.display_iso(remote.end)} UTC\n"
            f"Attempted local title: {preview.local_subject}\n"
            f"Attempted time: {self.date_format.display_iso(str(preview.local_start))} to {self.date_format.display_iso(str(preview.local_end))}\n"
            f"Matched outcome: {preview.outcome}\n\n"
            "First inspect the event in Outlook, including fields not shown here, and check "
            "sent messages. Have you checked and confirmed this outcome? Recording the "
            "review does not retry or change an event.",
            "Resolve uncertain Outlook update",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            self._start(
                lambda sync: sync.resolve(preview, checked_outlook=True, confirmed=True),
                lambda _, account: self.status.SetLabel("Outcome reviewed; no update was retried."),
            )

    def on_close(self, event):
        if self.future is not None:
            self.status.SetLabel("Wait for the Outlook operation to finish before closing.")
            if event is not None and hasattr(event, "Veto") and event.CanVeto():
                event.Veto()
            return
        self.timer.Stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_outlook_sync(parent, data_dir, meeting_database, local_events, outlook_items):
    with OutlookSyncDialog(parent, data_dir, meeting_database, local_events, outlook_items) as dialog:
        dialog.ShowModal()
