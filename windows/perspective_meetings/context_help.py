"""Small, offline, focus-sensitive help dialogs for the wx application."""

from __future__ import annotations

import wx


class ContextHelpDialog(wx.Dialog):
    """Accessible, non-destructive viewer for one short help topic."""

    def __init__(self, parent: wx.Window, title: str, message: str):
        super().__init__(
            parent,
            title=title,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        root = wx.BoxSizer(wx.VERTICAL)
        self.help_text = wx.TextCtrl(
            self, value=message, name="Help text",
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
            size=self.FromDIP((560, 220)),
        )
        root.Add(self.help_text, 1, wx.EXPAND | wx.ALL, 12)
        buttons = wx.StdDialogButtonSizer()
        close = wx.Button(self, wx.ID_OK, label="Close")
        close.SetDefault()
        buttons.AddButton(close)
        buttons.Realize()
        root.Add(buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((360, 220)))
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.Bind(wx.EVT_SHOW, self.on_show)

    def on_show(self, event: wx.ShowEvent) -> None:
        if event.IsShown():
            self.help_text.SetFocus()
        event.Skip()

    def on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F1:
            return
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_OK)
        else:
            event.Skip()


def set_context_help(
    window: wx.Window,
    topics: dict[wx.Window, str],
    fallback: str,
    *,
    title: str = "Help",
) -> None:
    """Associate concise help with controls; unmapped controls use dialog help."""
    window._context_help_topics = topics
    window._context_help_fallback = fallback
    window._context_help_title = title


def context_help_for(window: wx.Window, focused: wx.Window | None = None) -> str:
    """Return help for the focused control, or the window's sensible fallback."""
    if focused is None:
        focused = wx.Window.FindFocus()
    topics = getattr(window, "_context_help_topics", {})
    return topics.get(focused, getattr(window, "_context_help_fallback", ""))


def show_context_help(window: wx.Window, focused: wx.Window | None = None) -> None:
    """Show help without closing the parent or reading/modifying its control data."""
    target_focus = focused if focused is not None else wx.Window.FindFocus()
    message = context_help_for(window, target_focus)
    if not message:
        return
    fallback = getattr(window, "_context_help_fallback", "")
    if fallback and message != fallback:
        message = f"About this window\n\n{fallback}\n\nAbout this control\n\n{message}"
    title = getattr(window, "_context_help_title", "Help")
    with ContextHelpDialog(window, title, message) as dialog:
        dialog.ShowModal()
    if target_focus and not target_focus.IsBeingDeleted() and target_focus.IsEnabled():
        target_focus.SetFocus()


def handle_context_help_key(window: wx.Window, event: wx.KeyEvent) -> bool:
    """Handle unmodified F1; return True when consumed."""
    if event.GetKeyCode() != wx.WXK_F1 or event.GetModifiers() != wx.MOD_NONE:
        return False
    show_context_help(window)
    return True


def bind_context_help(
    window: wx.Window,
    topics: dict[wx.Window, str],
    fallback: str,
    *,
    title: str = "Help",
) -> None:
    """Install control topics and a top-level F1 handler."""
    set_context_help(window, topics, fallback, title=title)
    window.Bind(wx.EVT_CHAR_HOOK, lambda event: _on_context_help_key(window, event))


def _on_context_help_key(window: wx.Window, event: wx.KeyEvent) -> None:
    if not handle_context_help_key(window, event):
        event.Skip()
