"""Pure-stdlib Qt/Chromium environment helpers safe to call before importing PySide6."""
from __future__ import annotations

import os
import re


def ensure_overlay_scrollbars_flag(env: dict[str, str] | None = None) -> str:
    """Enable Chromium native 0px auto-hiding OverlayScrollbar in QtWebEngine."""
    target = os.environ if env is None else env
    flags = target.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    if re.search(r"(?:^|[=,\s])OverlayScrollbar(?=$|[,\s])", flags):
        return flags
    match = re.search(r"(--enable-features=)(\S+)", flags)
    if match:
        updated = flags[: match.end()] + ",OverlayScrollbar" + flags[match.end() :]
    else:
        updated = (flags + " --enable-features=OverlayScrollbar").strip()
    target["QTWEBENGINE_CHROMIUM_FLAGS"] = updated
    return updated
