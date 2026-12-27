#!/usr/bin/env python3
"""Calibrate iSilo link hotspots with measured GUI clicks (sample pages 1 and 2).

The script connects to a running iSilo window with pywinauto (win32 backend),
navigates with View > Go To..., clicks target points inside the document pane
with win32api mouse events, reads the current page from the toolbar button
("Page N of 1137"), detects view changes by screenshot diff, and navigates back
with Alt+Left after each click that changes the page or scroll position.

Targets:
  * page 1: every text run of pages_structured/page_0001.json plus a grid of
    points on the blue banner block and the image block (hotspot overlay probe)
  * page 2: known links (control) and plain reference-like runs that corpus
    currently treats as plain_text

Output: click_probe_sample.json at the project root.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import time
import win32api
import win32con
import win32gui
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageChops, ImageGrab, ImageStat
from pywinauto import Application, Desktop

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_OUT = BASE_DIR / "click_probe_sample.json"


def find_isilo_window() -> int:
    found = []

    def cb(hwnd, _res):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title.startswith("iSilo - [") or title == "iSilo":
                found.append(hwnd)

    win32gui.EnumWindows(cb, None)
    if not found:
        raise RuntimeError("Jendela iSilo tidak ditemukan; buka dokumen di iSilo dulu.")
    return found[0]


class IsiloProbe:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self.app = Application(backend="win32").connect(handle=hwnd)
        self.win = self.app.window(handle=hwnd)
        self.pane = self._find_pane()
        self.page_count = 0

    def _children(self):
        return self.win.children()

    def _find_pane(self):
        for child in self._children():
            if child.class_name() == "AfxFrameOrView90su":
                r = child.rectangle()
                return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom}
        r = win32gui.GetClientRect(self.hwnd)
        return {"left": r[0], "top": r[1], "right": r[2], "bottom": r[3]}

    def focus(self):
        try:
            win32gui.SetForegroundWindow(self.hwnd)
        except Exception:
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOW)
            win32gui.SetForegroundWindow(self.hwnd)
        time.sleep(0.25)

    def close_stray_dialogs(self):
        for wi in Desktop(backend="win32").windows():
            if wi.window_text() == "Go To":
                dh = wi.handle
                dlg = Application(backend="win32").connect(handle=dh).window(handle=dh)
                for b in dlg.children():
                    if b.window_text() == "Cancel":
                        b.click_input()
                        time.sleep(0.2)
                        return

    def page_num(self):
        for child in self._children():
            if child.class_name() == "Button" and child.window_text().startswith("Page "):
                m = re.search(r"Page (\d+) of (\d+)", child.window_text())
                if m:
                    self.page_count = int(m.group(2))
                    return int(m.group(1))
        return None

    def goto_page(self, number: int) -> int | None:
        self.focus()
        self.close_stray_dialogs()
        self.win.menu_select("View->Go To...")
        time.sleep(0.4)
        dh = None
        for wi in Desktop(backend="win32").windows():
            if wi.window_text() == "Go To":
                dh = wi.handle
                break
        if dh is None:
            raise RuntimeError("Dialog Go To tidak muncul")
        dlg = Application(backend="win32").connect(handle=dh).window(handle=dh)
        dlg.Edit.set_edit_text(str(number))
        time.sleep(0.15)
        for b in dlg.children():
            if b.class_name() == "Button" and b.window_text() == "&Go To":
                b.click_input()
                break
        time.sleep(0.75)
        return self.page_num()

    def grab_pane(self) -> Image.Image:
        box = (self.pane["left"], self.pane["top"], self.pane["right"], self.pane["bottom"])
        return ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")

    def click(self, sx: int, sy: int, wait: float = 0.7):
        self.focus()
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.08)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
        time.sleep(0.05)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        time.sleep(wait)

    def press_back(self) -> int | None:
        self.focus()
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_LEFT, 0, 0, 0)
        time.sleep(0.05)
        win32api.keybd_event(win32con.VK_LEFT, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.7)
        return self.page_num()

    def image_changed(self, before: Image.Image, after: Image.Image) -> bool:
        if before.size != after.size:
            return True
        diff = ImageChops.difference(before, after).convert("L")
        hist = diff.histogram()
        return sum(hist[16:]) > 80


def load_page(page_index: int) -> dict:
    path = BASE_DIR / "pages_structured" / f"page_{page_index:04d}.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def page_targets_page1(page: dict) -> list[dict]:
    targets = []
    for block in page["blocks"]:
        btype = block.get("type")
        if btype == "image":
            rect = block.get("rect") or [0, 0, 0, 0]
            targets.append({
                "label": f"image:block{block.get('block_index')}",
                "kind": "image",
                "source_rect": rect,
                "page_point": [rect[0] + rect[2] // 2, rect[1] + rect[3] // 2],
            })
            continue
        for run in block.get("runs", []):
            rect = run.get("rect") or [0, 0, 0, 0]
            text = (run.get("text") or "").strip()
            if rect[2] <= 0 or rect[3] <= 0:
                continue
            targets.append({
                "label": f"text:{text[:48]}",
                "kind": "text",
                "block_type": btype,
                "source_rect": rect,
                "page_point": [rect[0] + rect[2] // 2, rect[1] + rect[3] // 2],
            })
    # Grid sample on the blue banner block [6,83,1395,272]
    banner = None
    for block in page["blocks"]:
        if block.get("type") == "banner" and (block.get("rect") or [0, 0, 0, 0])[3] > 100:
            banner = block["rect"]
            break
    if banner:
        x0, y0, w, h = banner
        for gx in (0.08, 0.25, 0.5, 0.75, 0.92):
            for gy in (0.12, 0.5, 0.88):
                targets.append({
                    "label": f"grid:{gx:.2f},{gy:.2f}",
                    "kind": "grid",
                    "source_rect": banner,
                    "page_point": [int(x0 + w * gx), int(y0 + h * gy)],
                })
    return targets


def page_targets_page2(page: dict) -> list[dict]:
    targets = []
    # Known link controls (is_link=True, pixel space).
    controls = {"Ul. 31:9", "Luk. 24:27", "Yoh. 1:45"}
    for block in page["blocks"]:
        for run in block.get("runs", []):
            text = (run.get("text") or "").strip()
            if run.get("is_link") and text in controls and run.get("rect_space") == "pixel":
                r = run["rect"]
                targets.append({
                    "label": f"control_link:{text}",
                    "kind": "control_link",
                    "source_rect": r,
                    "page_point": [r[0] + r[2] // 2, r[1] + r[3] // 2],
                })
    # Suspected plain references / chapter numbers on the visible top area.
    def add(label, kind, rect, point=None):
        point = point or [rect[0] + rect[2] // 2, rect[1] + rect[3] // 2]
        targets.append({"label": label, "kind": kind, "source_rect": rect, "page_point": point})

    for block in page["blocks"]:
        for run in block.get("runs", []):
            if run.get("rect_space") != "pixel" or run.get("is_link"):
                continue
            text = (run.get("text") or "").strip()
            r = run.get("rect") or [0, 0, 0, 0]
            if text.startswith("01 02 03"):
                add("plain:number_01", "plain_number", r, [r[0] + 12, r[1] + r[3] // 2])
            elif text.startswith("40 41 42") and "50" in text:
                add("plain:number_50", "plain_number", r, [r[0] + r[2] - 11, r[1] + r[3] // 2])
            elif text == "5~10~15~20~25~30":
                add("plain:ayat_jump_5_30", "plain_reference", r)
            elif text in (", 24;", ", 44;", "; 5:46;"):
                add(f"plain:continuation:{text.strip()}", "plain_continuation", r)
            elif text == "PASAL 1":
                add("plain:PASAL 1", "plain_text", r)
            elif text == "Ayat :":
                add("plain:Ayat :", "plain_text", r)
            elif text == "Penulis:":
                add("plain:Penulis:", "plain_text", r)
            elif text == "Waktu Penulisan:":
                add("plain:Waktu Penulisan:", "plain_text", r)
            elif text == "Tempat Penulisan:":
                add("plain:Tempat Penulisan:", "plain_text", r)
            elif text == "Rentang Waktu yang Tercakup :":
                add("plain:Rentang Waktu", "plain_text", r)
            elif "Dari awal penciptaan (1:1)" in text:
                add("plain:inline_(1:1)", "plain_reference", r, [r[0] + r[2] - 16, r[1] + r[3] // 2])
            elif "kematian Yusuf (50:26)" in text:
                add("plain:inline_(50:26)", "plain_reference", r, [r[0] + r[2] - 16, r[1] + r[3] // 2])
    return targets


def probe_target(probe: IsiloProbe, page: int, target: dict) -> dict:
    before_num = probe.goto_page(page)
    before_img = probe.grab_pane()
    page_point = target["page_point"]
    sx = probe.pane["left"] + int(page_point[0])
    sy = probe.pane["top"] + int(page_point[1])
    in_pane = (
        probe.pane["left"] < sx < probe.pane["right"]
        and probe.pane["top"] < sy < probe.pane["bottom"]
    )
    record = {
        "page": page,
        "label": target["label"],
        "kind": target["kind"],
        "source_rect": target["source_rect"],
        "page_point": [int(page_point[0]), int(page_point[1])],
        "screen_point": [int(sx), int(sy)],
        "before_page": before_num,
    }
    if not in_pane:
        record.update({"clicked": False, "error": "point_outside_pane"})
        return record
    probe.click(sx, sy)
    after_num = probe.page_num()
    after_img = probe.grab_pane()
    changed_img = probe.image_changed(before_img, after_img)
    record["after_page"] = after_num
    record["page_changed"] = after_num != before_num
    record["view_changed"] = bool(changed_img)
    record["clickable"] = bool(record["page_changed"] or changed_img)
    if record["clickable"]:
        back_num = probe.press_back()
        if back_num != before_num:
            back_num = probe.goto_page(page)
        record["back_page"] = back_num
        record["back_ok"] = back_num == before_num
    else:
        record["back_page"] = before_num
        record["back_ok"] = True
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    hwnd = find_isilo_window()
    probe = IsiloProbe(hwnd)
    start_page = probe.page_num()
    results = []

    p1 = load_page(1)
    for target in page_targets_page1(p1):
        results.append(probe_target(probe, 1, target))

    p2 = load_page(2)
    for target in page_targets_page2(p2):
        results.append(probe_target(probe, 2, target))

    probe.goto_page(start_page if start_page else 1)

    p1_hits = {}
    for r in results:
        if r["page"] == 1 and r.get("page_changed") and r.get("after_page"):
            p1_hits.setdefault(r["after_page"], []).append(r["label"])
    p2_hits = [
        {"label": r["label"], "after_page": r.get("after_page"), "clickable": r.get("clickable")}
        for r in results if r["page"] == 2 and r.get("clickable")
    ]
    payload = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tool": "pipeline/probe_clicks_sample.py",
        "isilo": {
            "window_title": win32gui.GetWindowText(hwnd),
            "hwnd": hwnd,
            "pane": probe.pane,
            "page_count": probe.page_count,
        },
        "pages_probed": [1, 2],
        "results": results,
        "summary": {
            "page1_points": sum(1 for r in results if r["page"] == 1),
            "page1_clickable_points": sum(1 for r in results if r["page"] == 1 and r.get("clickable")),
            "page1_page_changes": sum(1 for r in results if r["page"] == 1 and r.get("page_changed")),
            "page1_targets": {str(k): v for k, v in sorted(p1_hits.items())},
            "page2_points": sum(1 for r in results if r["page"] == 2),
            "page2_clickable_points": len(p2_hits),
            "page2_clickable": p2_hits,
            "all_back_ok": all(r.get("back_ok") for r in results),
        },
    }
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload["summary"], ensure_ascii=False))
    print("saved:", out)


if __name__ == "__main__":
    main()
