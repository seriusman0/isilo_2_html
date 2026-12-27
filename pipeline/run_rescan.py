"""Run the full Tab scan with 1 worker.

Hasil scan hanya disimpan sebagai data probe di tab_scan/; overlay kotak gelap
tidak lagi di-inject ke output HTML (mekanisme overlay sudah dihapus).
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LOG_PATH = BASE_DIR / "tab_scan_rescan.log"


def log(msg: str):
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    py = sys.executable
    t0 = time.time()
    log("rescan start: 1 worker, pages 1-1137, reset=1")
    rc = subprocess.call([
        py, str(BASE_DIR / "pipeline" / "run_parallel_scan.py"),
        "--workers", "1", "--reset", "--start", "1", "--end", "1137",
    ])
    log(f"supervisor exit code {rc} after {int(time.time() - t0)}s")
    log("overlay injection skipped: tab_scan data is probe-only")
    log("rescan pipeline done")


if __name__ == "__main__":
    main()
