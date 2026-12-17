"""カメラ → 判定 → 読み上げ をつなぐ。画面（server.py）はここの状態を読むだけ。"""
from __future__ import annotations

import logging
import threading
import time

import cv2

from .camera import CameraBase, FrameStore
from .classifier import Classifier, Result, center_crop
from .metrics import Metrics
from .speech import Speaker

log = logging.getLogger("engine")


class Engine(threading.Thread):
    def __init__(self, store: FrameStore, camera: CameraBase, clf: Classifier,
                 speaker: Speaker, metrics: Metrics, clf_cfg: dict, sp_cfg: dict):
        super().__init__(daemon=True, name="engine")
        self.store, self.camera, self.clf = store, camera, clf
        self.speaker, self.metrics = speaker, metrics
        self.interval = clf_cfg.get("interval_ms", 300) / 1000
        self.auto_speak = bool(sp_cfg.get("auto_speak", True))
        self.stable_count = int(sp_cfg.get("stable_count", 4))
        self.repeat_after = float(sp_cfg.get("repeat_after_s", 8.0))
        self._lock = threading.Lock()
        self.live = Result(status="none")
        self.frozen: Result | None = None
        self.frozen_jpeg: bytes | None = None
        self._stable_key, self._stable_n = "", 0
        self._spoken_key, self._spoken_t = "", 0.0
        self.paused = False

    # ---- 連続判定 ----
    def run(self) -> None:
        last_id = 0
        while True:
            t0 = time.perf_counter()
            if self.paused or self.frozen is not None:
                time.sleep(0.2)
                continue
            frame, fid = self.store.wait_newer(last_id, timeout=1.0)
            if frame is None or fid == last_id:
                continue
            last_id = fid
            try:
                r = self.clf.classify(frame, fid)
            except Exception:
                log.exception("判定に失敗")
                time.sleep(1)
                continue
            with self._lock:
                self.live = r
            self._maybe_auto_speak(r)
            self.metrics.add(r.preprocess_ms, r.infer_ms, (time.perf_counter() - t0) * 1000)
            rest = self.interval - (time.perf_counter() - t0)
            if rest > 0:
                time.sleep(rest)

    def _maybe_auto_speak(self, r: Result) -> None:
        if r.key == self._stable_key:
            self._stable_n += 1
        else:
            self._stable_key, self._stable_n = r.key, 1
        if not self.auto_speak or r.status != "ok" or self._stable_n != self.stable_count:
            return
        now = time.monotonic()
        if r.key == self._spoken_key and now - self._spoken_t < self.repeat_after:
            return
        self._spoken_key, self._spoken_t = r.key, now
        self.speaker.say(r.ja, r.en)

    # ---- ボタン操作 ----
    def identify(self) -> Result:
        """「これは何？」：ピントを合わせ、今の1枚で判定して止め、読み上げる。"""
        self.camera.focus()
        frame, fid = self.store.get()
        if frame is None:
            return Result(status="none")
        r = self.clf.classify(frame, fid)
        ok, jpg = cv2.imencode(".jpg", center_crop(frame, self.clf.roi), [cv2.IMWRITE_JPEG_QUALITY, 85])
        with self._lock:
            self.frozen = r
            self.frozen_jpeg = jpg.tobytes() if ok else None
        if r.status == "ok":
            self.speaker.say(r.ja, r.en)
            self._spoken_key, self._spoken_t = r.key, time.monotonic()
        return r

    def resume(self) -> None:
        with self._lock:
            self.frozen, self.frozen_jpeg = None, None
        self._stable_key, self._stable_n = "", 0

    def speak_again(self) -> None:
        r = self.frozen or self.live
        if r.status == "ok":
            self.speaker.say(r.ja, r.en)

    def set_options(self, opts: dict) -> None:
        if "auto_speak" in opts:
            self.auto_speak = bool(opts["auto_speak"])
        if "use_group" in opts:
            self.clf.use_group = bool(opts["use_group"])
        if "threshold" in opts:
            self.clf.threshold = max(0.0, min(1.0, float(opts["threshold"])))

    def state(self) -> dict:
        with self._lock:
            return {
                "live": self.live.to_dict(),
                "frozen": self.frozen.to_dict() if self.frozen else None,
                "options": {"auto_speak": self.auto_speak, "use_group": self.clf.use_group,
                            "threshold": self.clf.threshold, "roi": self.clf.roi},
            }
