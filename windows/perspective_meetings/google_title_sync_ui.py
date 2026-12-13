"""Explicit, review-driven pairing and title synchronization for Google events."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import wx
from wx.lib.scrolledpanel import ScrolledPanel

from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .google_agenda import GoogleAgenda
from .google_local_sync import open_title_sync
from .google_time_sync import GoogleTimeSync


class GoogleTitleSyncDialog(wx.Dialog):
    def __init__(self, parent, data_dir, meeting_database, local_events, google_items):
        super().__init__(parent, title="Google event sync and copy",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.data_dir = Path(data_dir)
        self.meeting_database = Path(meeting_database)
        self.local_events = list(local_events)
        self.google_items = list(google_items)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-title-sync")
        self.timer = wx.Timer(self)
        self.future = None
        self.callback = None
        self.calendar_name = ""
        panel = ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            panel, label="Pair existing events, then review and apply title changes in either "
            "direction. Matching event times can be paired and reviewed separately. You can "
            "also explicitly copy one local event to Google. Links, recurrence and deletions "
            "are not synchronized. Google event details, "
            "including private links and passcodes, are "
            "cached unencrypted on this device. The Google account name is not shown; verify "
            "the account in your sign-in browser. The lists show events in the current calendar view.",
        )
        notice.Wrap(self.FromDIP(650))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="&Local event:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.local_choice = wx.Choice(panel, choices=[
            f"{self.date_format.display_iso(event['date'])} {event['start']}–{event['end']}  {event['title']}  ID: {event['id']}"
            for event in self.local_events
        ])
        root.Add(self.local_choice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="&Google event to pair:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.google_choice = wx.Choice(panel, choices=[
            f"{self.date_format.display_iso(str(item.start))} to {self.date_format.display_iso(str(item.end))}  {item.title}  ID: {item.event_id}" for item in self.google_items
        ])
        root.Add(self.google_choice, 0, wx.ALL | wx.EXPAND, 10)
        self.pair_button = wx.Button(panel, label="&Pair selected events...")
        self.review_button = wx.Button(panel, label="&Refresh and review title...")
        self.pending_review_button = wx.Button(panel, label="Review pending title &write...")
        root.Add(self.pair_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.review_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.pending_review_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(panel, label="Start UTC &offset (+HH:MM or -HH:MM):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.start_offset = wx.TextCtrl(panel)
        self.start_offset.SetMaxLength(6)
        root.Add(self.start_offset, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(panel, label="End UTC o&ffset (+HH:MM or -HH:MM):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.end_offset = wx.TextCtrl(panel)
        self.end_offset.SetMaxLength(6)
        root.Add(self.end_offset, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(panel, label="Computer's current IANA time &zone (for example America/Denver):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.zone = wx.TextCtrl(panel)
        self.zone.SetMaxLength(128)
        root.Add(self.zone, 0, wx.ALL | wx.EXPAND, 8)
        self.time_pair_button = wx.Button(panel, label="Pair event &times...")
        self.time_review_button = wx.Button(panel, label="Review paired time &changes...")
        root.Add(self.time_pair_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.time_review_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.create_button = wx.Button(panel, label="&Copy local event to Google...")
        self.creation_review_button = wx.Button(panel, label="Review Google &creation...")
        root.Add(self.create_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.creation_review_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.status = wx.StaticText(panel, label="Choose a local event.")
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
        self.Bind(wx.EVT_BUTTON, self.on_pending_review, self.pending_review_button)
        self.Bind(wx.EVT_BUTTON, self.on_create, self.create_button)
        self.Bind(wx.EVT_BUTTON, self.on_creation_review, self.creation_review_button)
        self.Bind(wx.EVT_BUTTON, self.on_time_pair, self.time_pair_button)
        self.Bind(wx.EVT_BUTTON, self.on_time_review, self.time_review_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.local_choice: "Choose an existing local event in the current calendar view.",
            self.google_choice: "Choose an existing Google event from the current calendar view for pairing.",
            self.pair_button: "Confirm the two matching events before pairing. No event is changed.",
            self.review_button: "Refresh Google and review a paired event's title before applying any change.",
            self.pending_review_button: "Inspect and clear a reviewed pending title attempt, including "
                                        "when the event is missing or unsupported. This never retries.",
            self.start_offset: "Enter the UTC offset in effect when the event starts, such as -07:00. "
                               "Daylight saving is not inferred.",
            self.end_offset: "Enter the UTC offset in effect when the event ends. It may differ at "
                             "a daylight-saving transition.",
            self.zone: "Enter the IANA name for the computer's current local time zone, such as "
                       "America/Denver. Verify the computer's time zone before each time operation.",
            self.time_pair_button: "After pairing titles, preview and pair matching event times. "
                                   "No event is changed.",
            self.time_review_button: "Compare paired local and Google times and confirm before "
                                     "applying either direction.",
            self.create_button: "Preview and explicitly copy the selected local event and its complete "
                                "link to Google after notification confirmation.",
            self.creation_review_button: "Check a previously staged or uncertain Google creation "
                                         "without retrying it.",
            self.close_button: "Close when no background operation is running.",
        }, "This tool can copy a local event after confirmation, or sync titles of explicitly "
           "paired events after review. Time pairing requires the computer's current local zone. "
           "It does not automatically sync event fields.",
            title="Google event sync and copy help")
        self.local_choice.SetFocus()

    def _selected_local(self):
        index = self.local_choice.GetSelection()
        if not 0 <= index < len(self.local_events):
            self.status.SetLabel("Choose a local event first.")
            return None
        return self.local_events[index]

    def _start(self, operation, callback):
        if self.future is not None:
            return
        self.pair_button.Enable(False)
        self.review_button.Enable(False)
        self.pending_review_button.Enable(False)
        self.local_choice.Enable(False)
        self.google_choice.Enable(False)
        self.start_offset.Enable(False)
        self.end_offset.Enable(False)
        self.zone.Enable(False)
        self.time_pair_button.Enable(False)
        self.time_review_button.Enable(False)
        self.create_button.Enable(False)
        self.creation_review_button.Enable(False)
        self.close_button.Enable(False)
        self.status.SetLabel("Working with Google; please wait.")

        def run():
            agenda = GoogleAgenda.restore(self.data_dir / "google-agenda-account.dat")
            with open_title_sync(
                agenda, self.meeting_database, self.data_dir / "google-title-sync.sqlite3",
                enabled=True, calendar_confirmed=True,
            ) as sync:
                return operation(sync), agenda.calendar_name

        self.callback = callback
        log_event("google_sync", status="started")
        self.future = self.executor.submit(run)
        self.timer.Start(100)

    def _on_timer(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        self.pair_button.Enable(True)
        self.review_button.Enable(True)
        self.pending_review_button.Enable(True)
        self.local_choice.Enable(True)
        self.google_choice.Enable(True)
        self.start_offset.Enable(True)
        self.end_offset.Enable(True)
        self.zone.Enable(True)
        self.time_pair_button.Enable(True)
        self.time_review_button.Enable(True)
        self.create_button.Enable(True)
        self.creation_review_button.Enable(True)
        self.close_button.Enable(True)
        try:
            result, self.calendar_name = future.result()
        except Exception:
            log_event("google_sync", status="failed", reason="unexpected")
            self.status.SetLabel(
                "Could not synchronize. Check the UTC offsets, connection, event support, permissions "
                "and pending changes. A write might have succeeded; check Google and guest "
                "messages, then refresh and review. No automatic retry was made."
            )
            return
        if isinstance(result, dict) and result.get("outcome") == "needs_review":
            log_event("google_sync", status="failed", reason="uncertain")
        else:
            log_event("google_sync", status="success")
        callback(result)

    def on_pair(self, _event):
        local = self._selected_local()
        index = self.google_choice.GetSelection()
        if local is None:
            return
        if not 0 <= index < len(self.google_items):
            self.status.SetLabel("Choose a Google event to pair.")
            return
        item = self.google_items[index]
        etag = item.raw.get("etag")
        if not isinstance(etag, str):
            self.status.SetLabel("The Google event has no version. Refresh the calendar first.")
            return
        if wx.MessageBox(
            f"Pair these existing events for title synchronization?\n\n"
            f"Local: {self.date_format.display_iso(local['date'])} {local['start']}–{local['end']}  {local['title']}\n"
            f"Local ID: {local['id']}\n"
            f"Google: {self.date_format.display_iso(str(item.start))} to {self.date_format.display_iso(str(item.end))}  {item.title}\nGoogle ID: {item.event_id}\n\n"
            "The titles must match. Pairing never creates or changes an event.",
            "Confirm event pairing", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return

        def pair(sync):
            sync.refresh()
            sync.pair(local["id"], item.event_id, confirmed=True,
                      local_title=local["title"], remote_etag=etag)

        self._start(pair, lambda _: self.status.SetLabel("Events paired; no titles changed."))

    def on_review(self, _event):
        local = self._selected_local()
        if local is None:
            return

        def preview(sync):
            sync.refresh()
            return sync.preview(local["id"])

        self._start(preview, lambda result: self._reviewed(local["id"], result))

    def on_pending_review(self, _event):
        local = self._selected_local()
        if local is None:
            return

        def status(sync):
            sync.refresh()
            return sync.pending_status(local["id"])

        self._start(status, lambda result: self._pending_status(local["id"], result))

    def _time_inputs(self):
        local = self._selected_local()
        zone = self.zone.GetValue().strip()
        start = self.start_offset.GetValue().strip()
        end = self.end_offset.GetValue().strip()
        if local is None:
            return None
        if not zone or not start or not end:
            self.status.SetLabel("Enter the computer's current IANA time zone and both UTC offsets.")
            return None
        return local["id"], zone, start, end

    def _time_text(self, value):
        suffix = " (ends next day)" if value["overnight"] else ""
        return (f"{self.date_format.display_iso(value['date'])} {value['start']} {value['start_offset']} to "
                f"{value['end']} {value['end_offset']}{suffix}")

    def on_time_pair(self, _event):
        inputs = self._time_inputs()
        if inputs is None:
            return
        local_id, zone, start, end = inputs

        def preview(sync):
            sync.refresh()
            return GoogleTimeSync(sync).preview_pair(local_id, zone=zone, start_offset=start,
                                                      end_offset=end)

        self._start(preview, lambda result: self._time_pair_preview(local_id, result))

    def _time_pair_preview(self, local_id, preview):
        if wx.MessageBox(
            f"Google calendar: {self.calendar_name or '(Unnamed calendar)'}\n"
            "Google account: the account confirmed in your browser.\n"
            f"Local time: {self._time_text(preview['local'])}\n"
            f"Google time in that zone: {self._time_text(preview['remote_times'])}\n"
            f"Time zone: {preview['zone']}\n\n"
            "Is this the computer's current local time zone, and do you want to pair these "
            "matching times? Neither event will be changed.",
            "Confirm time pairing", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) == wx.YES:
            self._start(
                lambda sync: GoogleTimeSync(sync).pair(
                    local_id, preview=preview, confirmed=True, local_zone_confirmed=True
                ),
                lambda _: self.status.SetLabel("Event times paired; neither event was changed."),
            )

    def on_time_review(self, _event):
        inputs = self._time_inputs()
        if inputs is None:
            return
        local_id, zone, start, end = inputs

        def preview(sync):
            sync.refresh()
            return GoogleTimeSync(sync).preview(local_id, start_offset=start, end_offset=end)

        self._start(preview, lambda result: self._time_reviewed(local_id, zone, result))

    def _time_reviewed(self, local_id, zone, preview):
        if preview["zone"] != zone:
            self.status.SetLabel("The selected time zone differs from the paired time zone. Review it.")
            return
        state = preview["state"]
        if state == "unchanged":
            self.status.SetLabel("The paired times have not changed.")
            return
        if state == "pending":
            self.status.SetLabel("Review the pending title or time write before continuing.")
            return
        equal = preview["local"] == preview["remote_times"]
        if state == "conflict" and not equal:
            self.status.SetLabel("Both event versions changed; compare and resolve them before syncing.")
            return
        if equal:
            if wx.MessageBox(
                f"Both times match: {self._time_text(preview['local'])}\n"
                f"Time zone: {zone}\n\nIs this the computer's current local time zone? "
                "Accept these reviewed times as the new baseline without changing an event?",
                "Accept matching times", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
            ) == wx.YES:
                self._start(lambda sync: GoogleTimeSync(sync).accept_matching(
                    local_id, preview=preview, confirmed=True, local_zone_confirmed=True
                ), lambda _: self.status.SetLabel("Matching times accepted; no event was changed."))
            return
        target = "Google" if state == "push" else "the local calendar"
        reminder_notice = (" Local reminders will be reset when the start date or time changes."
                           if state == "pull" else "")
        if wx.MessageBox(
            f"Local time: {self._time_text(preview['local'])}\n"
            f"Google time: {self._time_text(preview['remote_times'])}\n"
            f"Time zone: {zone}\n\nIs this the computer's current local time zone? "
            f"Apply the changed times to {target}?{reminder_notice}",
            "Confirm time synchronization", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        options = {}
        if state == "push":
            answer = wx.MessageBox(
                "Notify all guests? Yes requests notifications; No requests none; Cancel stops. "
                "Google may still send messages even when none are requested.",
                "Google guest notifications",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            )
            if answer == wx.CANCEL:
                return
            options = {"notifications_confirmed": True,
                       "send_updates": "all" if answer == wx.YES else "none"}

        def apply(sync):
            time_sync = GoogleTimeSync(sync)
            method = time_sync.push if state == "push" else time_sync.pull
            return method(local_id, preview=preview, confirmed=True,
                          local_zone_confirmed=True, **options)

        self._start(apply, lambda _: self.status.SetLabel("Reviewed time change applied."))

    def _pending_status(self, local_id, result):
        pending, remote = result["pending"], result["remote"]
        if pending is None:
            self.status.SetLabel("There is no pending title write for this pair.")
            return
        is_current = remote and remote.get("status") != "cancelled"
        etag = remote.get("etag") if is_current else None
        google_title = remote.get("summary", "(No title)") if is_current else "(Missing or cancelled)"
        local = result["local"]
        local_title = local["title"] if local else "(Missing)"
        if wx.MessageBox(
            "First inspect Google Calendar and any guest messages. No change has been retried.\n\n"
            f"Pending state: {pending['state']}\nLocal title: {local_title}\n"
            f"Google title: {google_title}\n\n"
            "I have checked the outcome and want to clear this pending attempt.",
            "Review pending Google title write",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            self._start(
                lambda sync: sync.review_pending(local_id, remote_etag=etag, reviewed=True),
                lambda _: self.status.SetLabel("Pending attempt reviewed; nothing was retried."),
            )

    def on_create(self, _event):
        local = self._selected_local()
        if local is None:
            return
        start = self.start_offset.GetValue().strip()
        end = self.end_offset.GetValue().strip()
        if not start or not end:
            self.status.SetLabel("Enter the UTC offsets in effect at the start and end.")
            return

        def preview(sync):
            sync.refresh()
            return sync.preview_create(local["id"], start_offset=start, end_offset=end)

        self._start(preview, lambda result: self._creation_preview(local["id"], result))

    def _creation_preview(self, local_id, preview):
        local, changes = preview["local"], preview["changes"]
        link = local["meeting_link"] or "(No meeting link)"
        if wx.MessageBox(
            f"Google calendar: {self.calendar_name or '(Unnamed calendar)'}\n"
            "Google account: the account confirmed in your browser; its name is not displayed.\n"
            f"Title: {local['title']}\nStart: {self.date_format.display_iso(changes['start']['dateTime'])}\n"
            f"End: {self.date_format.display_iso(changes['end']['dateTime'])}\nMeeting link: {link}\n\n"
            "Copy this event and its complete link, including any passcode, to Google? "
            "The event and link are also stored unencrypted in the local sync database. "
            "No attendees are added; Google calendar reminder defaults apply.",
            "Confirm Google event copy", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        answer = wx.MessageBox(
            "Notify guests? Yes requests notifications; No requests none; Cancel stops. "
            "Google may still send messages even when none are requested.",
            "Google guest notifications",
            wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        )
        if answer == wx.CANCEL:
            return
        send_updates = "all" if answer == wx.YES else "none"

        def create(sync):
            remote_id = sync.stage_create(local_id, preview=preview, confirmed=True,
                                          plaintext_confirmed=True)
            sync.send_create(local_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates=send_updates)
            return sync.creation_status(local_id)

        self._start(create, self._creation_finished)

    def _creation_finished(self, result):
        if result["outcome"] == "sent":
            self.status.SetLabel("Google event created. Refresh the calendar to see it.")
        else:
            self.status.SetLabel(
                "Google responded, but the result needs review. Do not retry the creation."
            )

    def on_creation_review(self, _event):
        local = self._selected_local()
        if local is None:
            return

        def status(sync):
            sync.refresh()
            return sync.creation_status(local["id"])

        self._start(status, lambda result: self._creation_status(local["id"], result))

    def _creation_status(self, local_id, result):
        if result["outcome"] not in {"staged", "needs_review"}:
            self.status.SetLabel(f"Creation status: {result['outcome']}. Nothing was retried.")
            return
        pending, remote = result["pending"], result["remote"]
        if remote and remote.get("status") != "cancelled":
            outcome, etag = "applied", remote.get("etag")
            description = "Google currently has an event with the recorded ID."
        elif pending and pending["state"] == "queued":
            outcome, etag = "not_sent", None
            description = "The journal indicates this creation was not sent."
        else:
            outcome, etag = "not_applied", None
            description = ("Google did not return this event in the latest refresh. "
                           "Absence alone does not prove the creation failed.")
        if wx.MessageBox(
            f"Google event ID: {result['remote_id']}\n{description}\n\n"
            "First inspect Google Calendar and any sent messages. Have you checked and "
            f"confirmed the outcome '{outcome}'? This records your review, does not retry "
            "the creation, and permanently blocks creating another copy through this tool.",
            "Review Google creation",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            self._start(
                lambda sync: sync.review_creation(local_id, remote_etag=etag,
                                                  outcome=outcome, reviewed=True),
                lambda _: self.status.SetLabel("Creation reviewed; nothing was retried."),
            )

    def _reviewed(self, local_id, result):
        state = result["state"]
        remote = result["remote"]
        if state == "unchanged":
            self.status.SetLabel("The paired titles have not changed.")
            return
        if state == "missing":
            self.status.SetLabel("A paired event is missing. No deletion was applied.")
            return
        if state == "pending":
            if wx.MessageBox(
                "A previous Google write needs review. First check the Google event and "
                "any guest messages. The write will not be retried automatically.\n\n"
                f"Local title: {result['local_title']}\n"
                f"Google title: {remote['summary'] if remote else '(event missing)'}\n\n"
                "I have checked the outcome and want to clear the pending attempt.",
                "Review pending title change",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) == wx.YES:
                etag = remote["etag"] if remote else None
                self._start(
                    lambda sync: sync.review_pending(local_id, remote_etag=etag, reviewed=True),
                    lambda _: self.status.SetLabel("Pending attempt reviewed; nothing was retried."),
                )
            return
        if state == "conflict":
            if remote and result["local_title"] == remote["summary"]:
                if wx.MessageBox(
                    f"Both current titles match: {result['local_title']}\n\n"
                    "Accept these reviewed titles as the new synchronization baseline? "
                    "No event will be changed.",
                    "Accept matching titles", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
                ) == wx.YES:
                    self._start(lambda sync: sync.accept_matching(
                        local_id, local_title=result["local_title"], remote_etag=remote["etag"],
                        confirmed=True,
                    ), lambda _: self.status.SetLabel("Matching titles accepted; no event was changed."))
                return
            self.status.SetLabel(
                "Both versions changed. Edit and compare them before synchronizing; "
                "neither version was overwritten."
            )
            return
        local_title = result["local_title"]
        remote_title = remote["summary"]
        if state == "pull" and local_title == remote_title:
            if wx.MessageBox(
                f"Both current titles match: {local_title}\n\n"
                "Accept them as the new synchronization baseline? No event will be changed.",
                "Accept matching titles", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
            ) == wx.YES:
                self._start(lambda sync: sync.accept_matching(
                    local_id, local_title=local_title, remote_etag=remote["etag"], confirmed=True,
                ), lambda _: self.status.SetLabel("Matching titles accepted; no event was changed."))
            return
        target = "Google" if state == "push" else "the local calendar"
        if wx.MessageBox(
            f"Local title: {local_title}\nGoogle title: {remote_title}\n\n"
            f"Apply the changed title to {target}?",
            "Confirm title synchronization", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        options = {}
        if state == "push":
            answer = wx.MessageBox(
                "Notify all guests? Yes requests notifications; No requests none; Cancel stops. "
                "Google may still send messages even when none are requested.",
                "Google guest notifications",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            )
            if answer == wx.CANCEL:
                return
            options = {"notifications_confirmed": True,
                       "send_updates": "all" if answer == wx.YES else "none"}

        def apply(sync):
            method = sync.push if state == "push" else sync.pull
            return method(local_id, local_title=local_title, remote_etag=remote["etag"],
                          confirmed=True, **options)

        self._start(apply, lambda _: self.status.SetLabel("Reviewed title change applied."))

    def on_close(self, event):
        if self.future is not None:
            self.status.SetLabel("Wait for the Google operation to finish before closing.")
            if event is not None and hasattr(event, "Veto") and event.CanVeto():
                event.Veto()
            return
        self.timer.Stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_title_sync(parent, data_dir, meeting_database, local_events, google_items):
    if wx.MessageBox(
        "This tool downloads and caches Google event details, including private links and "
        "passcodes, unencrypted on this device. Paired events can synchronize titles and "
        "supported times only after review. "
        "Copying an event to Google requires separate confirmation. Continue?",
        "Google title synchronization privacy",
        wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, parent,
    ) != wx.YES:
        return
    with GoogleTitleSyncDialog(parent, data_dir, meeting_database, local_events, google_items) as dialog:
        dialog.ShowModal()
