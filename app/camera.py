"""カメラから最新のフレームを取り続ける。フレームは OpenCV と同じ BGR の numpy 配列で持つ。"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger("camera")


class FrameStore:
    """最新の1枚だけを持つ。読む側は frame_id で新しいかどうかを判断する。"""

    def __init__(self):
        self._cond = threading.Condition()
        self.frame: np.ndarray | None = None
        self.frame_id = 0
        self.t = 0.0

    def put(self, frame: np.ndarray) -> None:
        with self._cond:
            self.frame = frame
            self.frame_id += 1
            self.t = time.monotonic()
            self._cond.notify_all()

    def get(self) -> tuple[np.ndarray | None, int]:
        with self._cond:
            return self.frame, self.frame_id

    def wait_newer(self, last_id: int, timeout: float = 1.0) -> tuple[np.ndarray | None, int]:
        with self._cond:
            self._cond.wait_for(lambda: self.frame_id != last_id, timeout=timeout)
            return self.frame, self.frame_id


class CameraBase(threading.Thread):
    def __init__(self, store: FrameStore, cfg: dict):
        super().__init__(daemon=True, name=f"camera-{cfg['source']}")
        self.store = store
        self.cfg = cfg
        self.running = True
        self.error: str | None = None
        self.capture_ms = 0.0

    def focus(self) -> None:
        """判定の直前に一度ピントを合わせる（対応するカメラだけ）。"""

    def stop(self) -> None:
        self.running = False


class PiCamera(CameraBase):
    """Camera Module 3（Picamera2）。apt の python3-picamera2 を使う。"""

    def run(self) -> None:
        try:
            from picamera2 import Picamera2
            from libcamera import controls
        except ImportError as e:
            self.error = f"Picamera2 を読み込めません: {e}（venv は --system-site-packages で作る）"
            log.error(self.error)
            return
        c = self.cfg
        self.cam = Picamera2()
        conf = self.cam.create_video_configuration(
            main={"size": (c["width"], c["height"]), "format": "RGB888"},  # 配列の並びは BGR
            controls={"FrameRate": c["fps"]},
        )
        self.cam.configure(conf)
        self.cam.start()
        mode = c.get("af_mode", "continuous")
        self._controls = controls
        try:
            if mode == "continuous":
                self.cam.set_controls({"AfMode": controls.AfModeEnum.Continuous})
            elif mode == "auto":
                self.cam.set_controls({"AfMode": controls.AfModeEnum.Auto})
        except Exception as e:  # オートフォーカスのないカメラ
            log.warning("オートフォーカスを設定できません: %s", e)
        self._af_mode = mode
        log.info("Picamera2 開始 %sx%s", c["width"], c["height"])
        while self.running:
            t0 = time.perf_counter()
            frame = self.cam.capture_array("main")
            self.capture_ms = (time.perf_counter() - t0) * 1000
            self.store.put(frame)
        self.cam.stop()

    def focus(self) -> None:
        if getattr(self, "_af_mode", "") == "auto":
            try:
                self.cam.autofocus_cycle()
            except Exception as e:
                log.warning("ピント合わせに失敗: %s", e)


class OpenCVCamera(CameraBase):
    """USBカメラ（PCでの開発用）。"""

    def run(self) -> None:
        c = self.cfg
        cap = cv2.VideoCapture(c.get("opencv_device", 0))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, c["width"])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, c["height"])
        if not cap.isOpened():
            self.error = "USBカメラを開けません"
            log.error(self.error)
            return
        while self.running:
            t0 = time.perf_counter()
            ok, frame = cap.read()
            self.capture_ms = (time.perf_counter() - t0) * 1000
            if ok:
                self.store.put(frame)
            else:
                time.sleep(0.1)
        cap.release()


class FileCamera(CameraBase):
    """フォルダの画像を順に流す。カメラなしで画面と判定を試すためのもの。"""

    EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

    def run(self) -> None:
        c = self.cfg
        folder = Path(c["files_dir"])
        files = sorted(p for p in folder.glob("*") if p.suffix.lower() in self.EXT)
        if not files:
            self.error = f"画像がありません: {folder}"
            log.error(self.error)
            files = []
        w, h = c["width"], c["height"]
        interval = float(c.get("files_interval_s", 4.0))
        period = 1.0 / max(1, c.get("fps", 15))
        i = 0
        while self.running:
            if files:
                img = cv2.imread(str(files[i % len(files)]))
                frame = _fit(img, w, h) if img is not None else np.zeros((h, w, 3), np.uint8)
            else:
                frame = np.zeros((h, w, 3), np.uint8)
            end = time.monotonic() + interval
            while self.running and time.monotonic() < end:
                self.store.put(frame)
                time.sleep(period)
            i += 1


def _fit(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """縦横比を保って w×h の中央に置く。"""
    ih, iw = img.shape[:2]
    s = min(w / iw, h / ih)
    nw, nh = int(iw * s), int(ih * s)
    out = np.zeros((h, w, 3), np.uint8)
    x, y = (w - nw) // 2, (h - nh) // 2
    out[y:y + nh, x:x + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    return out


def make_camera(store: FrameStore, cfg: dict) -> CameraBase:
    kind = cfg["source"]
    cls = {"picamera2": PiCamera, "opencv": OpenCVCamera, "files": FileCamera}.get(kind)
    if cls is None:
        raise ValueError(f"camera.source が不正です: {kind}")
    return cls(store, cfg)
