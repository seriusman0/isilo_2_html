#!/usr/bin/env python3
"""Supervisor for parallel iSilo Tab link scan.

Starts N workers (each worker opens its own iSilo window), restarts a worker
if it dies, removes stale page claims, and writes progress to
tab_scan_supervisor.log. Runs unattended until all pages are done or skipped.

Usage:
  python pipeline/run_parallel_scan.py --workers 6 --reset
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SCAN_SCRIPT = Path(__file__).resolve().parent / "scan_links_tab.py"
OUT_DIR = BASE_DIR / "tab_scan"
STATE_PATH = BASE_DIR / "tab_scan_state.json"
CLAIM_DIR = BASE_DIR / "tab_scan_claims"
WORKERS_DIR = BASE_DIR / "tab_scan_workers"
SUPERVISOR_LOG = BASE_DIR / "tab_scan_supervisor.log"
DONE_FILE = BASE_DIR / "tab_scan_done.json"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_kernel32 = ctypes.windll.kernel32
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def log(msg: str):
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    with open(SUPERVISOR_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = _kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    _kernel32.CloseHandle(h)
    return bool(ok and code.value == _STILL_ACTIVE)


def kill_pid(pid: int):
    if not pid or pid <= 0:
        return
    subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                   capture_output=True, creationflags=CREATE_NO_WINDOW)


def worker_info_path(wid: int) -> Path:
    return WORKERS_DIR / f"worker_{wid}.json"


def read_worker_info(wid: int) -> dict:
    try:
        return json.loads(worker_info_path(wid).read_text(encoding="utf-8"))
    except Exception:
        return {}


def page_files() -> set[int]:
    done = set()
    if OUT_DIR.is_dir():
        for p in OUT_DIR.glob("page_*.json"):
            m = re.match(r"page_(\d+)\.json$", p.name)
            if m:
                done.add(int(m.group(1)))
    return done


def skipped_pages() -> set[int]:
    out = set()
    if CLAIM_DIR.is_dir():
        for p in CLAIM_DIR.glob("page_*.fail"):
            m = re.match(r"page_(\d+)\.fail$", p.name)
            if not m:
                continue
            try:
                n = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
            except Exception:
                n = 0
            if n >= 3:
                out.add(int(m.group(1)))
    return out


def cleanup_stale_claims():
    if not CLAIM_DIR.is_dir():
        return
    for p in CLAIM_DIR.glob("page_*.claim"):
        try:
            owner = int(p.read_text(encoding="utf-8").strip() or "0")
        except Exception:
            owner = 0
        if not pid_alive(owner):
            try:
                p.unlink()
            except Exception:
                pass


def reset_all():
    # Kill iSilo instances left over from a previous worker run.
    if WORKERS_DIR.exists():
        for info in WORKERS_DIR.glob("worker_*.json"):
            try:
                data = json.loads(info.read_text(encoding="utf-8"))
                ipid = int(data.get("isilo_pid") or 0)
                if ipid and pid_alive(ipid):
                    kill_pid(ipid)
            except Exception:
                pass
    for d in (OUT_DIR, CLAIM_DIR, WORKERS_DIR):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    for f in (STATE_PATH, STATE_PATH.with_name(STATE_PATH.name + ".lock"), DONE_FILE):
        try:
            f.unlink()
        except Exception:
            pass
    for i in range(1, 33):
        logf = BASE_DIR / f"tab_scan_worker_{i}.log"
        try:
            logf.unlink()
        except Exception:
            pass
    temp_root = Path(os.environ.get("TEMP", "")) / "isilo_tab_crops"
    if temp_root.is_dir():
        for d in temp_root.glob("w*"):
            shutil.rmtree(d, ignore_errors=True)


def spawn_worker(wid: int, args, attempt: int = 1):
    log_path = BASE_DIR / f"tab_scan_worker_{wid}.log"
    logf = open(log_path, "a", encoding="utf-8")
    cmd = [
        sys.executable, "-u", str(SCAN_SCRIPT),
        "--worker-id", str(wid), "--background", "--launch",
        "--start", str(args.start), "--end", str(args.end),
        "--out-dir", str(OUT_DIR), "--state", str(STATE_PATH),
        "--claim-dir", str(CLAIM_DIR),
    ]
    p = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW)
    log(f"spawn worker {wid} pid {p.pid} attempt {attempt}")
    return p, logf, attempt


def cleanup_worker_slot(wid: int, proc):
    info = read_worker_info(wid)
    ipid = int(info.get("isilo_pid") or 0)
    wpid = int(info.get("pid") or 0)
    if ipid and ipid != os.getpid() and pid_alive(ipid):
        kill_pid(ipid)
        log(f"killed stale iSilo pid {ipid} of worker {wid}")
    # Release claims owned by this dead worker process / old worker pid.
    for p in list(CLAIM_DIR.glob("page_*.claim")) if CLAIM_DIR.is_dir() else []:
        try:
            owner = int(p.read_text(encoding="utf-8").strip() or "0")
        except Exception:
            owner = 0
        if owner in (wpid, proc.pid) or not pid_alive(owner):
            try:
                p.unlink()
            except Exception:
                pass
    try:
        worker_info_path(wid).unlink()
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int, default=1137)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args(argv)

    if args.reset and SUPERVISOR_LOG.exists():
        try:
            SUPERVISOR_LOG.unlink()
        except Exception:
            pass
    log(f"supervisor start workers={args.workers} pages={args.start}-{args.end} reset={args.reset}")
    if args.reset:
        reset_all()
        WORKERS_DIR.mkdir(parents=True, exist_ok=True)
        log("reset: output lama dihapus, mulai dari page 1")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    CLAIM_DIR.mkdir(parents=True, exist_ok=True)
    WORKERS_DIR.mkdir(parents=True, exist_ok=True)

    total = args.end - args.start + 1
    slots = {}
    for i in range(1, args.workers + 1):
        slots[i] = spawn_worker(i, args, 1)
        time.sleep(2.5)

    started = time.time()
    last_progress_log = 0.0
    while True:
        done = {p for p in page_files() if args.start <= p <= args.end}
        skipped = {p for p in skipped_pages() if args.start <= p <= args.end}
        finished = len(done) + len(skipped - done)
        now = time.time()
        if finished >= total:
            break
        cleanup_stale_claims()
        for wid in list(slots):
            proc, logf, attempt = slots[wid]
            if proc.poll() is not None:
                logf.close()
                log(f"worker {wid} (pid {proc.pid}) exited code {proc.returncode}; restarting")
                cleanup_worker_slot(wid, proc)
                time.sleep(1.5)
                slots[wid] = spawn_worker(wid, args, attempt + 1)
        if now - last_progress_log >= 20:
            alive = sum(1 for (p, _, _) in slots.values() if p.poll() is None)
            elapsed = int(now - started)
            log(f"progress {len(done)}/{total} skipped={len(skipped - done)} workers_alive={alive} elapsed={elapsed}s")
            last_progress_log = now
        time.sleep(3.0)

    # Let workers finish their current page and exit naturally.
    deadline = time.time() + 120
    while time.time() < deadline and any(p.poll() is None for p, _, _ in slots.values()):
        time.sleep(2.0)
    for wid, (proc, logf, _) in slots.items():
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        logf.close()

    done = {p for p in page_files() if args.start <= p <= args.end}
    skipped = {p for p in skipped_pages() if args.start <= p <= args.end}
    state = {}
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    summary = {
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": int(time.time() - started),
        "total_pages": total,
        "pages_done": len(done),
        "skipped_pages": sorted(skipped - done),
        "missing_pages": sorted(set(range(args.start, args.end + 1)) - done - skipped),
        "state_probed": state.get("probed"),
        "total_links": sum(int(v.get("tab_count", 0)) for v in state.get("pages", {}).values()),
    }
    DONE_FILE.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"DONE pages_done={summary['pages_done']}/{total} skipped={len(summary['skipped_pages'])} "
        f"missing={len(summary['missing_pages'])} total_links={summary['total_links']} "
        f"elapsed={summary['elapsed_seconds']}s")


if __name__ == "__main__":
    main()
