"""Manual update dialog; ``open_update_check(parent, **build_configuration)``.

The optional keyword arguments are feed_url, pinned_key (raw Ed25519 public
key), edition and channel. No production trust configuration is supplied here.
Opening the dialog performs no network request. This UI only checks metadata;
it does not download, verify Authenticode, compare versions, or install.
"""

from concurrent.futures import ThreadPoolExecutor

import wx

from .context_help import bind_context_help
from .updater import UpdateChecker, UpdateError


class UpdateCheckDialog(wx.Dialog):
    def __init__(self, parent, checker):
        super().__init__(parent, title="Check for Updates",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.checker = checker
        self._closed = False
        self._busy = False
        self._executor = None
        self._future = None
        self._timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Checking contacts the configured update service only when you choose "
            "Check now. No download or installation occurs. Closing this dialog discards "
            "the result; a request already in progress may finish."
        )
        notice.Wrap(self.FromDIP(560))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Update &information:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.check_button = wx.Button(self, label="&Check now")
        close_button = wx.Button(self, wx.ID_CLOSE, label="&Close")
        row.Add(self.check_button, 0, wx.RIGHT, 8)
        row.Add(close_button)
        root.Add(row, 0, wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((540, 340)))
        self.SetSize(self.FromDIP((620, 420)))
        self.Bind(wx.EVT_BUTTON, self.on_check, self.check_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.SetEscapeId(wx.ID_CLOSE)
        bind_context_help(
            self,
            {
                self.details: "Read the update check status or signed release information. "
                              "Use the arrow keys to review the text.",
                self.check_button: "Choose Check now to contact the configured update service "
                                   "and verify its signed metadata. This does not download a file.",
                close_button: "Close this dialog. A check already in progress may finish in "
                              "the background, but its result will be discarded.",
            },
            "Check signed release information manually. No update is downloaded or installed. "
            "A release owner must configure trusted update settings. Press Escape or Close to exit.",
            title="Update Check Help",
        )
        try:
            self.checker.check_configuration()
        except UpdateError as exc:
            self.details.SetValue(str(exc))
            self.check_button.Disable()
            self.details.SetFocus()
        else:
            self.details.SetValue("Choose Check now to request signed release information.")
            self.check_button.SetFocus()

    def on_check(self, _event):
        if self._closed or self._busy:
            return
        self._busy = True
        self.check_button.Disable()
        self.details.SetValue("Checking for signed release information...")
        try:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="update-check")
            self._future = self._executor.submit(self.checker.check)
            if not self._timer.Start(100):
                self._stop_check()
                self._finish(None, "Could not monitor the update check.")
        except RuntimeError:
            self._stop_check()
            self._finish(None, "Could not start the update check.")

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        future = self._future
        if future.cancelled():
            release, error = None, "Update check was cancelled."
        else:
            failure = future.exception()
            if isinstance(failure, UpdateError):
                release, error = None, str(failure)
            elif failure is not None:
                release, error = None, "Update check failed unexpectedly; try again later."
            else:
                release, error = future.result(), None
        self._stop_check()
        self._finish(release, error)

    def _stop_check(self):
        self._timer.Stop()
        if self._future is not None:
            self._future.cancel()
            self._future = None
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    def _finish(self, release, error):
        self._busy = False
        self.check_button.Enable()
        if error is not None:
            self.details.SetValue(error)
        else:
            self.details.SetValue(
                f"Signed release information (not a version comparison):\n"
                f"Edition: {release.edition}\nChannel: {release.channel}\n"
                f"Version: {release.version}\nBuild: {release.build}\n"
                f"Download size: {release.artifact_size} bytes\n\n"
                f"Release notes:\n{release.notes}\n\n"
                "No download or installation was performed. Artifact integrity checks "
                "do not verify Authenticode."
            )
        self.details.SetFocus()

    def on_close(self, _event):
        self._closed = True
        self._stop_check()
        if self.IsModal():
            self.EndModal(wx.ID_CLOSE)
        else:
            self.Destroy()

    def on_destroy(self, event):
        if event.GetEventObject() is self:
            self._closed = True
            self._stop_check()
        event.Skip()


def open_update_check(parent, *, feed_url=None, pinned_key=None, edition=None, channel=None):
    """Open the manual checker; build configuration is explicit and optional."""
    checker = UpdateChecker(feed_url=feed_url, pinned_key=pinned_key,
                            edition=edition, channel=channel)
    with UpdateCheckDialog(parent, checker) as dialog:
        dialog.ShowModal()
