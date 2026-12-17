"""MediaPipe Tasks の画像分類で、画面中央の枠の中の物を判定する。

- モデルは手元のファイルだけを読む（model_asset_path）。ダウンロードはしない。
- まとめ語（犬の品種 → 犬 など）を使うときは、同じ語になる候補の確信度を足し合わせてから判定する。
  品種ごとに確信度が割れて「わからない」になるのを防ぐため。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, asdict

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

from .labels import Label


@dataclass
class Candidate:
    ja: str
    en: str
    score: float
    detail_ja: str = ""  # まとめ語にしたときの元の語（例: チワワ）
    detail_en: str = ""


@dataclass
class Result:
    status: str  # "ok" / "unknown" / "none"
    ja: str = ""
    en: str = ""
    score: float = 0.0
    detail_ja: str = ""
    detail_en: str = ""
    candidates: list[Candidate] = field(default_factory=list)
    preprocess_ms: float = 0.0
    infer_ms: float = 0.0
    frame_id: int = 0
    t: float = 0.0

    @property
    def key(self) -> str:
        return f"{self.status}:{self.en}"

    def to_dict(self) -> dict:
        return asdict(self)


def center_crop(frame: np.ndarray, roi: float) -> np.ndarray:
    h, w = frame.shape[:2]
    side = int(min(h, w) * roi)
    y, x = (h - side) // 2, (w - side) // 2
    return frame[y:y + side, x:x + side]


class Classifier:
    RAW_RESULTS = 20  # まとめ語で足し合わせるために、多めに受け取る

    def __init__(self, model_path: str, labels: dict[int, Label], cfg: dict):
        self.labels = labels
        self.roi = float(cfg.get("roi", 0.6))
        self.threshold = float(cfg.get("threshold", 0.35))
        self.top_k = int(cfg.get("top_k", 3))
        self.use_group = bool(cfg.get("use_group", True))
        opts = vision.ImageClassifierOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
            max_results=self.RAW_RESULTS,
            running_mode=vision.RunningMode.IMAGE,
        )
        self._clf = vision.ImageClassifier.create_from_options(opts)
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            if self._clf is not None:
                self._clf.close()
                self._clf = None

    def classify(self, frame_bgr: np.ndarray, frame_id: int = 0) -> Result:
        t0 = time.perf_counter()
        crop = center_crop(frame_bgr, self.roi)
        rgb = np.ascontiguousarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        t1 = time.perf_counter()
        with self._lock:
            out = self._clf.classify(image)
        t2 = time.perf_counter()

        merged: dict[tuple[str, str], Candidate] = {}
        for cat in out.classifications[0].categories:
            lab = self.labels.get(cat.index)
            if lab is None:
                continue
            ja, en = lab.word(self.use_group)
            c = merged.get((ja, en))
            if c is None:
                grouped = self.use_group and bool(lab.group_ja)
                merged[(ja, en)] = Candidate(ja, en, cat.score,
                                             lab.ja if grouped else "", lab.en if grouped else "")
            else:
                c.score += cat.score
        cands = sorted(merged.values(), key=lambda c: c.score, reverse=True)[: self.top_k]
        for c in cands:
            c.score = round(min(c.score, 1.0), 4)

        r = Result(status="unknown", candidates=cands, frame_id=frame_id, t=time.time(),
                   preprocess_ms=round((t1 - t0) * 1000, 1), infer_ms=round((t2 - t1) * 1000, 1))
        if cands and cands[0].score >= self.threshold:
            top = cands[0]
            r.status, r.ja, r.en, r.score = "ok", top.ja, top.en, top.score
            r.detail_ja, r.detail_en = top.detail_ja, top.detail_en
        elif cands:
            r.score = cands[0].score
        return r
