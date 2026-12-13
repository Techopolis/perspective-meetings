"""Official application artwork shared by the window and notification area."""

from pathlib import Path

import wx

ICON_PATH = Path(__file__).parent / "assets" / "perspective-meetings.ico"


def icon_bundle() -> wx.IconBundle:
    if not ICON_PATH.is_file():
        raise OSError("The Perspective Meetings icon is missing. Reinstall the application.")
    bundle = wx.IconBundle(str(ICON_PATH), wx.BITMAP_TYPE_ICO)
    if not bundle.GetIconCount():
        raise OSError("The Perspective Meetings icon could not be loaded.")
    return bundle
