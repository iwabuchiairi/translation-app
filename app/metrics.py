"""測定（知見の測定表用）：判定の時間、温度、メモリ。"""
from __future__ import annotations

import csv
import os
import resource
import statistics
import threading
import time
from collections import deque
from pathlib import Path


def cpu_temp_c() -> float | None:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def throttled() -> str | None:
    """ラズパイの熱・電圧による速度低下の記録（vcgencmd がある時だけ）。"""
    try:
        import subprocess
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2)
        return out.stdout.strip().split("=")[-1] or None
    except Exception:
        return None


def rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


class Metrics:
    def __init__(self, csv_path: Path, interval_s: float):
        self.infer = deque(maxlen=200)
        self.pre = deque(maxlen=200)
        self.loop = deque(maxlen=200)
        self.csv_path = csv_path
        self.interval_s = interval_s
        self._lock = threading.Lock()
        self.started = time.time()

    def add(self, pre_ms: float, infer_ms: float, loop_ms: float) -> None:
        with self._lock:
            self.pre.append(pre_ms)
            self.infer.append(infer_ms)
            self.loop.append(loop_ms)

    @staticmethod
    def _stats(d) -> dict:
        if not d:
            return {"avg": None, "p95": None}
        s = sorted(d)
        return {"avg": round(statistics.fmean(s), 1), "p95": round(s[int(len(s) * 0.95) - 1 if len(s) > 1 else 0], 1)}

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "infer_ms": self._stats(self.infer),
                "preprocess_ms": self._stats(self.pre),
                "loop_ms": self._stats(self.loop),
                "cpu_temp_c": cpu_temp_c(),
                "rss_mb": rss_mb(),
                "load1": round(os.getloadavg()[0], 2),
                "uptime_s": int(time.time() - self.started),
            }

    def writer_loop(self, extra) -> None:
        """一定間隔で CSV に追記する。extra() は追加の列（dict）を返す関数。"""
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.csv_path.exists()
        seq = 0
        run = os.urandom(3).hex()  # 同じ起動中にアプリを再起動しても区別できるように
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()[:8] \
            if Path("/proc/sys/kernel/random/boot_id").exists() else "-"
        while True:
            time.sleep(self.interval_s)
            s = self.snapshot()
            row = {
                # 時刻は電池なしRTCでは信用できないため、起動ID＋連番を主にする
                "boot_id": boot, "run_id": run, "seq": seq, "uptime_s": s["uptime_s"], "wallclock": int(time.time()),
                "infer_avg_ms": s["infer_ms"]["avg"], "infer_p95_ms": s["infer_ms"]["p95"],
                "pre_avg_ms": s["preprocess_ms"]["avg"], "loop_avg_ms": s["loop_ms"]["avg"],
                "cpu_temp_c": s["cpu_temp_c"], "throttled": throttled(), "rss_mb": s["rss_mb"],
                "load1": s["load1"], **extra(),
            }
            with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(row.keys()))
                if new:
                    w.writeheader()
                    new = False
                w.writerow(row)
            seq += 1
