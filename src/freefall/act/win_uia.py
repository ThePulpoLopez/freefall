"""Windows UI Automation: the element under a point, and pressing it.

The Windows twin of the AX calls in `ax.py`. Roles are mapped to the AX role
names the rest of Freefall already understands (Button -> AXButton, Edit ->
AXTextField, ...). Everything fails soft: on any error the agent keeps
working from pixels. Needs comtypes; no permission is required on Windows.
"""
from __future__ import annotations

import threading

# UIA_*ControlTypeId -> AX role
CONTROL_ROLES = {
    50000: "AXButton", 50001: "AXCalendar", 50002: "AXCheckBox", 50003: "AXComboBox", 50004: "AXTextField",
    50005: "AXLink", 50006: "AXImage", 50007: "AXCell", 50008: "AXList", 50009: "AXMenu",
    50010: "AXMenuBar", 50011: "AXMenuItem", 50012: "AXProgressIndicator", 50013: "AXRadioButton",
    50014: "AXScrollBar", 50015: "AXSlider", 50016: "AXIncrementor", 50017: "AXStatusBar", 50018: "AXTabGroup",
    50019: "AXTab", 50020: "AXStaticText", 50021: "AXToolbar", 50022: "AXHelpTag", 50023: "AXOutline",
    50024: "AXRow", 50025: "AXGroup", 50026: "AXGroup", 50027: "AXGroup", 50028: "AXTable",
    50029: "AXCell", 50030: "AXTextArea", 50031: "AXMenuButton", 50032: "AXWindow", 50033: "AXGroup",
    50034: "AXRow", 50035: "AXGroup", 50036: "AXTable", 50037: "AXWindow", 50038: "AXSplitter",
}
UIA_InvokePatternId = 10000
UIA_TogglePatternId = 10015
UIA_SelectionItemPatternId = 10010
UIA_ExpandCollapsePatternId = 10005

_local = threading.local()


def _uia():
    """The IUIAutomation object for this thread (COM is per thread)."""
    uia = getattr(_local, "uia", None)
    if uia is None:
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # already initialised on this thread
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        _local.mod = UIA
        uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        _local.uia = uia
    return uia, _local.mod


def describe(elem, AXElement):
    out = AXElement(ref=elem)
    try:
        out.role = CONTROL_ROLES.get(int(elem.CurrentControlType), "AXUnknown")
        out.title = elem.CurrentName or ""
        out.description = elem.CurrentHelpText or ""
        r = elem.CurrentBoundingRectangle
        out.x, out.y = float(r.left), float(r.top)
        out.w, out.h = float(r.right - r.left), float(r.bottom - r.top)
    except Exception:
        pass
    try:
        _, UIA = _uia()
        vp = elem.GetCurrentPattern(10002)  # ValuePattern
        if vp:
            out.value = vp.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue or ""
    except Exception:
        pass
    return out


def element_chain(gx: float, gy: float, depth: int, AXElement) -> list:
    try:
        from ctypes import wintypes

        uia, _ = _uia()
        elem = uia.ElementFromPoint(wintypes.POINT(int(gx), int(gy)))
    except Exception:
        return []
    if not elem:
        return []
    chain = [describe(elem, AXElement)]
    try:
        walker = uia.ControlViewWalker
        root = uia.GetRootElement()
        cur = elem
        for _ in range(depth):
            cur = walker.GetParentElement(cur)
            if not cur or uia.CompareElements(cur, root):
                break  # the desktop, like AXApplication on macOS
            chain.append(describe(cur, AXElement))
    except Exception:
        pass
    return chain


def press(elem) -> bool:
    """Invoke, toggle, select or expand: the first pattern the element offers."""
    try:
        _, UIA = _uia()
        for pid, iface, call in (
            (UIA_InvokePatternId, UIA.IUIAutomationInvokePattern, "Invoke"),
            (UIA_TogglePatternId, UIA.IUIAutomationTogglePattern, "Toggle"),
            (UIA_SelectionItemPatternId, UIA.IUIAutomationSelectionItemPattern, "Select"),
            (UIA_ExpandCollapsePatternId, UIA.IUIAutomationExpandCollapsePattern, "Expand"),
        ):
            pat = elem.GetCurrentPattern(pid)
            if pat:
                getattr(pat.QueryInterface(iface), call)()
                return True
        elem.SetFocus()
        return True
    except Exception:
        return False


def available() -> bool:
    try:
        _uia()
        return True
    except Exception:
        return False
