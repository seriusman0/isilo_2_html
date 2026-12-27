#!/usr/bin/env python3
"""Scan iSilo hyperlinks page by page with the Tab key (highlight/spolight).

Method (no mouse click):
  * navigate to a page with View > Go To...;
  * press Tab to move the link highlight;
  * detect the highlighted box from screenshot differences;
  * read the highlighted link text with Windows OCR (via PowerShell WinRT);
  * stop when the highlight wraps to the first link (or no link exists);
  * save per-page results and a resume state, then continue to the next page.

Outputs:
  tab_scan/page_XXXX.json      per-page tab count + highlighted link texts
  tab_scan_state.json          resume state (atomic writes)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import msvcrt
import os
import re
import subprocess
import sys
import tempfile
import time
import win32api
import win32con
import win32gui
import win32process
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageChops, ImageGrab, ImageStat
from pywinauto import Application, Desktop

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = BASE_DIR / "tab_scan"
DEFAULT_STATE = BASE_DIR / "tab_scan_state.json"
DEFAULT_CLAIM_DIR = BASE_DIR / "tab_scan_claims"
ISILO_EXE = r"C:\Program Files (x86)\iSilo\iSilo\iSilo.exe"
ISILO_PDB = BASE_DIR / "RHv2019-FV-Seriusman.pdb"
GOTO_MENU_ID = 32795

_USER32 = ctypes.windll.user32
_GDI32 = ctypes.windll.gdi32


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]

OCR_PS1 = r"""
param([string]$Dir)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and `
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
}
$files = Get-ChildItem -Path $Dir -Filter '*.png' | Sort-Object Name
foreach ($f in $files) {
    $text = ''
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $text = $result.Text
        $stream.Dispose()
    } catch { $text = '' }
    $base = [System.IO.Path]::GetFileNameWithoutExtension($f.Name)
    $text = ($text -replace "`r?`n", ' ').Trim()
    Write-Output ("{0}`t{1}" -f $base, $text)
}
"""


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


def top_windows(pid: int):
    res = []

    def cb(hwnd, _res):
        if win32gui.IsWindowVisible(hwnd):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
                res.append((hwnd, win32gui.GetClassName(hwnd), win32gui.GetWindowText(hwnd)))

    win32gui.EnumWindows(cb, None)
    return res


def child_controls(hwnd: int):
    res = []

    def cb(h, _res):
        res.append((h, win32gui.GetClassName(h), win32gui.GetWindowText(h)))
        return True

    win32gui.EnumChildWindows(hwnd, cb, None)
    return res


def launch_isilo_window(pdb: str = str(ISILO_PDB), timeout: float = 90.0) -> int:
    """Start a new iSilo instance and return its main window handle."""
    proc = subprocess.Popen([ISILO_EXE, pdb], cwd=str(Path(pdb).parent))
    pid = proc.pid
    deadline = time.time() + timeout
    hwnd = None
    while time.time() < deadline:
        wins = top_windows(pid)
        for h, cls, title in wins:
            if "Trial" in title:
                for ch, ccls, ctitle in child_controls(h):
                    if ccls == "Button" and ctitle.strip() == "Done":
                        _USER32.PostMessageW(ch, win32con.BM_CLICK, 0, 0)
                        time.sleep(0.4)
                        break
        for h, cls, title in wins:
            if title.startswith("iSilo - ["):
                hwnd = h
                break
        if hwnd:
            break
        time.sleep(0.4)
    if not hwnd:
        raise RuntimeError(f"Jendela iSilo baru tidak muncul (pid {pid})")
    try:
        win32gui.MoveWindow(hwnd, 156, 156, 1440, 748, True)
    except Exception:
        pass
    time.sleep(0.4)
    return hwnd


class TabScanner:
    def __init__(self, hwnd: int, page_count: int | None = None, background: bool = False):
        self.hwnd = hwnd
        self.background = background
        self.pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if not background:
            self.app = Application(backend="win32").connect(handle=hwnd)
            self.win = self.app.window(handle=hwnd)
        self.pane_hwnd, self.pane = self._find_pane()
        self.page_count = page_count or 0
        self.tab_wait = 0.03 if background else 0.09
        self.esc_wait = 0.06 if background else 0.12
        self.ocr_script = Path(tempfile.gettempdir()) / "isilo_tab_ocr.ps1"
        if not self.ocr_script.is_file():
            self.ocr_script.write_text(OCR_PS1, encoding="utf-8")

    def _children(self):
        return self.win.children()

    def _find_pane(self):
        for h, cls, _title in child_controls(self.hwnd):
            if cls == "AfxFrameOrView90su":
                try:
                    l, t, r, b = win32gui.GetWindowRect(h)
                except Exception:
                    l, t, r, b = win32gui.GetClientRect(h)
                return h, {"left": l, "top": t, "right": r, "bottom": b}
        l, t, r, b = win32gui.GetClientRect(self.hwnd)
        return self.hwnd, {"left": l, "top": t, "right": r, "bottom": b}

    def focus(self):
        if self.background:
            return
        try:
            win32gui.SetForegroundWindow(self.hwnd)
        except Exception:
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOW)
            win32gui.SetForegroundWindow(self.hwnd)
        time.sleep(0.2)

    def close_dialogs(self):
        for h, cls, title in top_windows(self.pid):
            if title == "Go To":
                for ch, ccls, ctitle in child_controls(h):
                    if ccls == "Button" and ctitle == "Cancel":
                        if self.background:
                            _USER32.PostMessageW(ch, win32con.BM_CLICK, 0, 0)
                        else:
                            win32gui.PostMessage(ch, win32con.BM_CLICK, 0, 0)
                        time.sleep(0.2)
                        return

    def page_num(self):
        for h, cls, title in child_controls(self.hwnd):
            if cls == "Button" and title.startswith("Page "):
                m = re.search(r"Page (\d+) of (\d+)", title)
                if m:
                    self.page_count = int(m.group(2))
                    return int(m.group(1))
        return None

    def goto_page(self, number: int):
        self.close_dialogs()
        if self.background:
            win32gui.PostMessage(self.hwnd, win32con.WM_COMMAND, GOTO_MENU_ID, 0)
            dh = None
            deadline = time.time() + 3.0
            while time.time() < deadline:
                for h, cls, title in top_windows(self.pid):
                    if title == "Go To":
                        dh = h
                        break
                if dh:
                    break
                time.sleep(0.05)
            if dh is None:
                raise RuntimeError("Dialog Go To tidak muncul")
            edit_hwnd = None
            go_hwnd = None
            for ch, ccls, ctitle in child_controls(dh):
                if ccls == "Edit" and edit_hwnd is None:
                    edit_hwnd = ch
                elif ccls == "Button" and "Go To" in ctitle and go_hwnd is None:
                    go_hwnd = ch
            if edit_hwnd is None or go_hwnd is None:
                raise RuntimeError("Kontrol dialog Go To tidak ditemukan")
            win32gui.SendMessage(edit_hwnd, win32con.WM_SETTEXT, 0, str(number))
            time.sleep(0.05)
            _USER32.PostMessageW(go_hwnd, win32con.BM_CLICK, 0, 0)
            deadline = time.time() + 4.0
            actual = None
            while time.time() < deadline:
                actual = self.page_num()
                if actual == number:
                    # Go To the same page keeps the old scroll; Home resets to
                    # the top of this page so every scan starts at the top.
                    self.key(win32con.VK_HOME, 0.25)
                    return self.page_num()
                time.sleep(0.1)
            return actual
        self.focus()
        self.win.menu_select("View->Go To...")
        time.sleep(0.35)
        dh = None
        for wi in Desktop(backend="win32").windows():
            if wi.window_text() == "Go To":
                dh = wi.handle
                break
        if dh is None:
            raise RuntimeError("Dialog Go To tidak muncul")
        dlg = Application(backend="win32").connect(handle=dh).window(handle=dh)
        dlg.Edit.set_edit_text(str(number))
        time.sleep(0.12)
        for b in dlg.children():
            if b.class_name() == "Button" and b.window_text() == "&Go To":
                b.click_input()
                break
        time.sleep(0.6)
        self.key(win32con.VK_HOME, 0.25)
        return self.page_num()

    def _printwindow(self) -> Image.Image:
        hwnd = self.pane_hwnd
        l, t, r, b = win32gui.GetClientRect(hwnd)
        w, h = r - l, b - t
        hdc = _USER32.GetDC(hwnd)
        memdc = _GDI32.CreateCompatibleDC(hdc)
        bmp = _GDI32.CreateCompatibleBitmap(hdc, w, h)
        old = _GDI32.SelectObject(memdc, bmp)
        _USER32.PrintWindow(hwnd, memdc, 2)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        _GDI32.GetDIBits(memdc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        _GDI32.SelectObject(memdc, old)
        _GDI32.DeleteObject(bmp)
        _GDI32.DeleteDC(memdc)
        _USER32.ReleaseDC(hwnd, hdc)
        return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")

    def grab(self) -> Image.Image:
        if self.background:
            return self._printwindow()
        box = (self.pane["left"], self.pane["top"], self.pane["right"], self.pane["bottom"])
        return ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")

    def key(self, vk: int, wait: float = 0.07):
        if self.background:
            _USER32.PostMessageW(self.pane_hwnd, win32con.WM_KEYDOWN, vk, 0)
            _USER32.PostMessageW(self.pane_hwnd, win32con.WM_KEYUP, vk, 0)
        else:
            win32api.keybd_event(vk, 0, 0, 0)
            win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(wait)

    # 14 Down presses move ~250-400 px, always less than the pane height
    # (638 px), so consecutive viewports overlap and estimate_scroll can
    # measure a vertical shift reliably.
    SCROLL_PRESSES = 14

    def press_scroll(self, presses: int = SCROLL_PRESSES, wait: float | None = None):
        if wait is None:
            wait = 0.03 if self.background else 0.05
        for _ in range(presses):
            self.key(win32con.VK_DOWN, wait)

    def settle(self, base: Image.Image, timeout: float = 5.0):
        """Wait until iSilo stops scrolling after press_scroll().

        PostMessage queues the key presses, so iSilo may still be scrolling
        when the next screenshot is taken. Poll until two consecutive grabs
        are identical; also wait a little if no movement has started yet.
        """
        t0 = time.time()
        cur = self.grab()
        moved = ImageChops.difference(base, cur).getbbox() is not None
        deadline = t0 + timeout
        while time.time() < deadline:
            time.sleep(0.06)
            nxt = self.grab()
            if ImageChops.difference(cur, nxt).getbbox() is None:
                if moved or (time.time() - t0) > 1.0:
                    return nxt
            else:
                if ImageChops.difference(base, nxt).getbbox() is not None:
                    moved = True
            cur = nxt
        return cur

    def estimate_scroll(self, before: Image.Image, after: Image.Image) -> int:
        """Return how many pixels the content moved down (0 = no movement).

        Both screenshots must overlap. The vertical shift with the smallest
        pixel difference is used; a high difference means no reliable shift.
        """
        W, H = before.size
        x0 = min(8, W)
        x1 = max(x0 + 1, W - 40)
        w2 = max(1, (x1 - x0) // 6)
        a = before.crop((x0, 0, x1, H)).convert("L").resize((w2, H), Image.BOX)
        b = after.crop((x0, 0, x1, H)).convert("L").resize((w2, H), Image.BOX)
        if ImageChops.difference(a, b).getbbox() is None:
            return 0

        def score_at(dy: int) -> float:
            d = ImageChops.difference(a.crop((0, dy, w2, H)), b.crop((0, 0, w2, H - dy)))
            return ImageStat.Stat(d).mean[0]

        # Test every shift in pixels. A step of 2 misses even offsets and,
        # on dense periodic text lines, all odd shifts can tie with a high
        # score so the real even shift is never tried.
        best_score, best_dy = None, 0
        for dy in range(1, H - 20):
            sc = score_at(dy)
            if best_score is None or sc < best_score:
                best_score, best_dy = sc, dy
        if best_score is not None and best_score < 4.0:
            return best_dy
        return 0

    @staticmethod
    def _rect_overlap(a, b) -> float:
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        x0 = max(ax, bx)
        y0 = max(ay, by)
        x1 = min(ax + aw, bx + bw)
        y1 = min(ay + ah, by + bh)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        inter = (x1 - x0) * (y1 - y0)
        min_area = min(aw * ah, bw * bh)
        return inter / min_area if min_area > 0 else 0.0

    def diff_bbox(self, a: Image.Image, b: Image.Image, ignore_rect=None):
        diff = ImageChops.difference(a, b).convert("L").point(lambda p: 255 if p > 20 else 0)
        if ignore_rect is not None:
            ix, iy, iw, ih = ignore_rect
            x0 = max(0, ix - 2)
            y0 = max(0, iy - 2)
            x1 = min(diff.width, ix + iw + 2)
            y1 = min(diff.height, iy + ih + 2)
            if x1 > x0 and y1 > y0:
                diff.paste(0, (x0, y0, x1, y1))
        bbox = diff.getbbox()
        if bbox is None:
            return None
        x0, y0, x1, y1 = bbox
        return [x0, y0, x1 - x0, y1 - y0]

    def is_scroll(self, a: Image.Image, b: Image.Image, bbox) -> bool:
        if bbox is None:
            return False
        x, y, w, h = bbox
        pane_area = a.width * a.height
        if (w * h) > pane_area * 0.45:
            return True
        diff = ImageChops.difference(a, b).convert("L").point(lambda p: 255 if p > 20 else 0)
        changed = diff.histogram()[255]
        return changed > pane_area * 0.12

    def save_crop(self, img: Image.Image, bbox, crop_dir: Path, order: int):
        x, y, w, h = bbox
        pad = 8
        x0 = max(0, x - pad)
        y0 = max(0, y - pad)
        x1 = min(img.width, x + w + pad)
        y1 = min(img.height, y + h + pad)
        crop = img.crop((x0, y0, x1, y1))
        scale = 4 if crop.height < 45 else (3 if crop.height < 70 else 2)
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
        canvas = Image.new("RGB", (crop.width + 40, crop.height + 24), (255, 255, 255))
        canvas.paste(crop, (20, 12))
        canvas.save(crop_dir / f"{order:04d}.png")

    def run_ocr(self, crop_dir: Path) -> dict[int, str]:
        texts = {}
        if not any(crop_dir.glob("*.png")):
            return texts
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(self.ocr_script), "-Dir", str(crop_dir)],
                capture_output=True, text=True, timeout=600,
            )
            for line in proc.stdout.splitlines():
                if "\t" in line:
                    k, v = line.split("\t", 1)
                    if k.isdigit():
                        texts[int(k)] = v.strip()
        except Exception:
            pass
        return texts

    def scan_current_page(self, crop_dir: Path, max_links: int | None = None):
        """Scan Tab highlights on the current page; returns (links, wrapped)."""
        crop_dir.mkdir(parents=True, exist_ok=True)
        for f in crop_dir.glob("*.png"):
            f.unlink()

        # Start clean: remove any highlight, then Tab to the first link.
        self.key(win32con.VK_ESCAPE, self.esc_wait)
        base = self.grab()
        self.key(win32con.VK_TAB, self.tab_wait)
        cur = self.grab()
        bbox = self.diff_bbox(base, cur)
        if bbox is None:
            # No highlight appeared: either no links or focus left the pane.
            return [], False
        if self.is_scroll(base, cur, bbox):
            self.key(win32con.VK_ESCAPE, self.esc_wait)
            base = self.grab()
            self.key(win32con.VK_TAB, self.tab_wait)
            cur = self.grab()
            bbox = self.diff_bbox(base, cur)
            if bbox is None:
                return [], False

        links = []
        first_bbox = None
        prev_shot = cur
        prev_bbox = bbox
        order = 1
        while order <= 20000:
            if first_bbox is None:
                first_bbox = list(bbox)
            elif bbox == first_bbox:
                break
            if max_links is not None and len(links) >= max_links:
                break
            links.append({
                "order": order,
                "bbox": [int(v) for v in bbox],
                "screen_bbox": [
                    self.pane["left"] + int(bbox[0]),
                    self.pane["top"] + int(bbox[1]),
                    self.pane["left"] + int(bbox[0] + bbox[2]),
                    self.pane["top"] + int(bbox[1] + bbox[3]),
                ],
            })
            self.save_crop(cur, bbox, crop_dir, order)
            order += 1

            # Next link.
            self.key(win32con.VK_TAB, self.tab_wait)
            nxt = self.grab()
            new_bbox = self.diff_bbox(prev_shot, nxt, ignore_rect=prev_bbox)
            if new_bbox is not None and not self.is_scroll(prev_shot, nxt, new_bbox):
                bbox = new_bbox
                prev_shot = nxt
                prev_bbox = bbox
                cur = nxt
                continue
            # Scroll or overlap: recover with Esc (removes highlight, keeps
            # focus and scroll), take a clean baseline, then Tab re-highlights
            # the same link.
            self.key(win32con.VK_ESCAPE, self.esc_wait)
            base = self.grab()
            self.key(win32con.VK_TAB, self.tab_wait)
            cur = self.grab()
            bbox = self.diff_bbox(base, cur)
            if bbox is None:
                break
            prev_shot = cur
            prev_bbox = bbox

        texts = self.run_ocr(crop_dir)
        for item in links:
            item["text"] = texts.get(item["order"], "")
        # Present links in visual reading order (top-to-bottom, left-to-right)
        # while keeping Tab count unchanged.
        links.sort(key=lambda it: (it["bbox"][1], it["bbox"][0]))
        for i, item in enumerate(links, 1):
            item["order"] = i
        return links, bool(bbox == first_bbox and len(links) > 0)

    def scan_page(self, page: int, crop_root: Path, max_links: int | None = None):
        actual = self.goto_page(page)
        if actual != page:
            raise RuntimeError(f"Gagal menuju halaman {page}; halaman aktif {actual}")
        page_dir = crop_root / f"page_{page:04d}"
        all_links = []
        offset = 0
        viewport = 0
        wrapped_any = False
        reached_bottom = False
        while viewport < 1000:
            viewport += 1
            crop_dir = page_dir / f"v{viewport:02d}"
            links, wrapped = self.scan_current_page(crop_dir, max_links=max_links)
            wrapped_any = wrapped_any or wrapped
            for it in links:
                bx, by, bw, bh = it["bbox"]
                it["bbox_page"] = [int(bx), int(by + offset), int(bw), int(bh)]
                it["viewport"] = viewport
                it["scroll_offset"] = int(offset)
                all_links.append(it)
            self.key(win32con.VK_ESCAPE, self.esc_wait)
            base = self.grab()
            pg_before = self.page_num()
            self.press_scroll()
            after = self.settle(base)
            pg_after = self.page_num()
            if pg_after != pg_before:
                break
            if ImageChops.difference(base, after).getbbox() is None:
                # No pixel moved: the page is really at the bottom.
                reached_bottom = True
                break
            dy = self.estimate_scroll(base, after)
            if dy <= 0:
                # Content did move but the score missed: retry once after a
                # short pause instead of stopping early.
                time.sleep(0.4)
                after = self.settle(base)
                if ImageChops.difference(base, after).getbbox() is None:
                    reached_bottom = True
                    break
                dy = self.estimate_scroll(base, after)
            if dy <= 0:
                break
            offset += dy
        # Merge viewports: drop duplicates that overlap >50%, keep best text.
        merged = []
        for it in all_links:
            rect = it["bbox_page"]
            dup = None
            for prev in merged:
                if self._rect_overlap(prev["bbox_page"], rect) > 0.5:
                    dup = prev
                    break
            if dup is None:
                merged.append(it)
            else:
                a_dup = dup["bbox_page"][2] * dup["bbox_page"][3]
                a_new = rect[2] * rect[3]
                if a_new > a_dup:
                    if it.get("text"):
                        dup["text"] = it["text"]
                    dup["bbox_page"] = rect
                elif not dup.get("text") and it.get("text"):
                    dup["text"] = it["text"]
        merged.sort(key=lambda it: (it["bbox_page"][1], it["bbox_page"][0]))
        for i, it in enumerate(merged, 1):
            it["order"] = i
        return {
            "page_index": page,
            "tab_count": len(merged),
            "links": merged,
            "wrapped": wrapped_any,
            "viewports": viewport,
            "scroll_height": int(offset),
            "reached_bottom": reached_bottom,
        }


def load_state(path: Path, total_pages: int):
    if path.is_file():
        try:
            state = json.load(open(path, encoding="utf-8"))
            if isinstance(state, dict) and isinstance(state.get("pages"), dict):
                return state
        except Exception:
            pass
    return {
        "version": 1,
        "tool": "pipeline/scan_links_tab.py",
        "total_pages": total_pages,
        "probed": 0,
        "last_page": 0,
        "pages": {},
    }


def save_state(path: Path, state: dict):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def claim_page(claim_dir: Path, page: int) -> bool:
    claim_dir.mkdir(parents=True, exist_ok=True)
    path = claim_dir / f"page_{page:04d}.claim"
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return True


def update_state_locked(state_path: Path, total_pages: int, page: int, entry: dict) -> dict:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = state_path.with_name(state_path.name + ".lock")
    with open(lock_path, "a+b") as lf:
        lf.seek(0, os.SEEK_END)
        if lf.tell() == 0:
            lf.write(b"\0")
            lf.flush()
        lf.seek(0)
        msvcrt.locking(lf.fileno(), msvcrt.LK_LOCK, 1)
        try:
            state = load_state(state_path, total_pages)
            if state.get("total_pages") != total_pages:
                state["total_pages"] = total_pages
            state["pages"][str(page)] = entry
            state["probed"] = len(state["pages"])
            state["last_page"] = max((int(k) for k in state["pages"]), default=0)
            save_state(state_path, state)
            return state
        finally:
            lf.seek(0)
            msvcrt.locking(lf.fileno(), msvcrt.LK_UNLCK, 1)


def page_order(start: int, end: int, score_path: Path):
    """Pages sorted by expected link count (largest first), then by number."""
    pages = list(range(start, end + 1))
    score = {}
    try:
        st = json.load(open(score_path, encoding="utf-8"))
        for k, v in st.get("pages", {}).items():
            try:
                score[int(k)] = int(v.get("links", 0))
            except Exception:
                pass
    except Exception:
        pass
    pages.sort(key=lambda p: (-score.get(p, 1), p))
    return pages


def write_page_file(out_dir: Path, page: int, result: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    page_file = out_dir / f"page_{page:04d}.json"
    payload = {
        "page_index": page,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "iSilo Tab highlight scan",
        "tab_count": result["tab_count"],
        "viewports": result.get("viewports", 1),
        "scroll_height": result.get("scroll_height", 0),
        "reached_bottom": bool(result.get("reached_bottom", False)),
        "links": result["links"],
    }
    tmp = page_file.with_name(page_file.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, page_file)
    return page_file


def run_worker(args):
    if getattr(args, "hwnd", 0):
        hwnd = args.hwnd
    elif args.launch:
        hwnd = launch_isilo_window()
    else:
        hwnd = find_isilo_window()
    scanner = TabScanner(hwnd, background=args.background)
    scanner.page_num()
    total = scanner.page_count or 1137
    end = args.end or total
    out_dir = Path(args.out_dir)
    state_path = Path(args.state)
    claim_dir = Path(args.claim_dir)
    crop_root = Path(tempfile.gettempdir()) / "isilo_tab_crops" / f"w{args.worker_id}"
    wid = args.worker_id
    try:
        workers_dir = BASE_DIR / "tab_scan_workers"
        workers_dir.mkdir(parents=True, exist_ok=True)
        (workers_dir / f"worker_{wid}.json").write_text(json.dumps({
            "pid": os.getpid(),
            "isilo_pid": scanner.pid,
            "hwnd": hwnd,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }), encoding="utf-8")
    except Exception:
        pass
    print(f"worker {wid}: hwnd={hwnd} total={total} start={args.start} end={end}", flush=True)
    def fail_count(page: int) -> int:
        f = claim_dir / f"page_{page:04d}.fail"
        try:
            return len(f.read_text(encoding="utf-8", errors="replace").splitlines())
        except Exception:
            return 0

    for page in page_order(args.start, end, BASE_DIR / "screen_state.json"):
        page_file = out_dir / f"page_{page:04d}.json"
        if page_file.exists() and not args.force:
            continue
        if fail_count(page) >= 3:
            continue
        if not claim_page(claim_dir, page):
            continue
        t0 = time.time()
        try:
            result = scanner.scan_page(page, crop_root, max_links=args.max_links)
        except Exception as exc:
            print(f"worker {wid}: page {page} GAGAL: {exc}", flush=True)
            try:
                scanner.close_dialogs()
            except Exception:
                pass
            try:
                with open(claim_dir / f"page_{page:04d}.fail", "a", encoding="utf-8") as ff:
                    ff.write(f"pid {os.getpid()}: {exc}\n")
            except Exception:
                pass
            if fail_count(page) >= 3:
                print(f"worker {wid}: page {page} dilewati setelah 3 kali gagal", flush=True)
            try:
                (claim_dir / f"page_{page:04d}.claim").unlink()
            except Exception:
                pass
            time.sleep(1.0)
            continue
        write_page_file(out_dir, page, result)
        entry = {
            "file": f"page_{page:04d}.json",
            "tab_count": result["tab_count"],
            "viewports": result.get("viewports", 1),
            "scroll_height": result.get("scroll_height", 0),
            "wrapped": result["wrapped"],
        }
        state = update_state_locked(state_path, total, page, entry)
        print(f"w{wid} page {page}: links={result['tab_count']} "
              f"viewports={result.get('viewports', 1)} "
              f"scroll={result.get('scroll_height', 0)} wrapped={result['wrapped']} "
              f"time={time.time()-t0:.1f}s probed={state['probed']}/{total}", flush=True)
    print(f"worker {wid}: selesai", flush=True)


def run_parallel(args):
    out_dir = Path(args.out_dir)
    state_path = Path(args.state)
    claim_dir = Path(args.claim_dir)
    claim_dir.mkdir(parents=True, exist_ok=True)
    total = args.end or 1137
    procs = []
    for i in range(1, args.workers + 1):
        log_path = BASE_DIR / f"tab_scan_worker_{i}.log"
        logf = open(log_path, "w", encoding="utf-8")
        cmd = [
            sys.executable, "-u", str(Path(__file__).resolve()),
            "--worker-id", str(i), "--background", "--launch",
            "--start", str(args.start), "--end", str(args.end),
            "--out-dir", str(out_dir), "--state", str(state_path),
            "--claim-dir", str(claim_dir),
        ]
        if args.max_links is not None:
            cmd += ["--max-links", str(args.max_links)]
        p = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
        procs.append((i, p, logf))
        print(f"[parallel] worker {i} pid {p.pid} log {log_path.name}", flush=True)
        time.sleep(3.0)
    while any(p.poll() is None for _, p, _ in procs):
        time.sleep(15.0)
        done = len(list(out_dir.glob("page_*.json"))) if out_dir.is_dir() else 0
        print(f"[parallel] progress {done}/{total}", flush=True)
    for _, _, logf in procs:
        logf.close()
    state = load_state(state_path, args.end or 1137)
    print(f"[parallel] selesai: probed={state['probed']}/{args.end or 1137}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int, default=0)
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--state", default=str(DEFAULT_STATE))
    parser.add_argument("--claim-dir", default=str(DEFAULT_CLAIM_DIR))
    parser.add_argument("--pages", type=int, default=0, help="batasi jumlah halaman (0 = semua)")
    parser.add_argument("--max-links", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--background", action="store_true",
                        help="kendalikan jendela iSilo lewat pesan jendela + PrintWindow")
    parser.add_argument("--launch", action="store_true",
                        help="buka instans iSilo baru untuk worker ini")
    parser.add_argument("--worker-id", type=int, default=0)
    parser.add_argument("--hwnd", type=int, default=0, help="HWND jendela iSilo tertentu")
    parser.add_argument("--workers", type=int, default=0,
                        help="jalankan N worker paralel (masing-masing instans iSilo)")
    args = parser.parse_args(argv)

    if args.workers and args.workers > 1:
        run_parallel(args)
        return
    if args.worker_id:
        run_worker(args)
        return

    hwnd = find_isilo_window()
    scanner = TabScanner(hwnd, background=args.background)
    current = scanner.page_num()
    total = scanner.page_count or 1137
    end = args.end or total
    out_dir = Path(args.out_dir)
    state_path = Path(args.state)
    state = load_state(state_path, total)
    if state.get("total_pages") != total:
        state["total_pages"] = total
    pages_to_scan = list(range(args.start, end + 1))
    if args.pages:
        pages_to_scan = pages_to_scan[:args.pages]
    done = 0
    crop_root = Path(tempfile.gettempdir()) / "isilo_tab_crops"
    for page in pages_to_scan:
        if not args.force and str(page) in state["pages"]:
            continue
        t0 = time.time()
        result = scanner.scan_page(page, crop_root, max_links=args.max_links)
        write_page_file(out_dir, page, result)
        state["pages"][str(page)] = {
            "file": f"page_{page:04d}.json",
            "tab_count": result["tab_count"],
            "viewports": result.get("viewports", 1),
            "scroll_height": result.get("scroll_height", 0),
            "wrapped": result["wrapped"],
        }
        state["probed"] = len(state["pages"])
        state["last_page"] = max(int(k) for k in state["pages"]) if state["pages"] else 0
        save_state(state_path, state)
        done += 1
        print(f"page {page}: links={result['tab_count']} viewports={result.get('viewports', 1)} "
              f"scroll={result.get('scroll_height', 0)} wrapped={result['wrapped']} "
              f"time={time.time()-t0:.1f}s probed={state['probed']}/{total}", flush=True)
    if current and current != state.get("last_page"):
        try:
            scanner.goto_page(current)
        except Exception:
            pass
    print(f"selesai: pages_scanned={done} probed={state['probed']}/{total} last_page={state['last_page']}", flush=True)


if __name__ == "__main__":
    main()
