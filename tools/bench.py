"""判定の速さと答えを、画像のフォルダでまとめて測る（知見の測定表用）。カメラは使わない。

    python tools/bench.py samples --model assets/models/efficientnet_lite0.tflite --repeat 20
    python tools/bench.py samples --all-models      # assets/models の全モデルを比べる

出力: 画像ごとの答えと、前処理・推論の時間（平均 / 95%）。--csv で表に書き出す。
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import cv2  # noqa: E402

from app.classifier import Classifier  # noqa: E402
from app.labels import load_labels  # noqa: E402
from app.metrics import cpu_temp_c  # noqa: E402


def p95(xs):
    s = sorted(xs)
    return s[max(0, int(len(s) * 0.95) - 1)]


def run(model: Path, images: list[Path], labels, cfg, repeat: int, writer):
    clf = Classifier(str(model), labels, cfg)
    print(f"\n== {model.name}")
    all_inf = []
    for img_path in images:
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        clf.classify(img)  # 1回目は準備の時間が入るので捨てる
        pre, inf = [], []
        for _ in range(repeat):
            r = clf.classify(img)
            pre.append(r.preprocess_ms)
            inf.append(r.infer_ms)
        all_inf += inf
        word = f"{r.ja}（{r.en}）" if r.status == "ok" else "わからない"
        top = r.candidates[0] if r.candidates else None
        print(f"  {img_path.name:28s} {word:30s} 確信度 {top.score if top else 0:.2f}  "
              f"推論 平均 {statistics.fmean(inf):.1f} ms / 95% {p95(inf):.1f} ms")
        if writer:
            writer.writerow({"model": model.name, "image": img_path.name, "status": r.status, "ja": r.ja,
                             "en": r.en, "score": top.score if top else 0,
                             "pre_avg_ms": round(statistics.fmean(pre), 2),
                             "infer_avg_ms": round(statistics.fmean(inf), 2), "infer_p95_ms": round(p95(inf), 2),
                             "cpu_temp_c": cpu_temp_c(), "time": int(time.time())})
    if all_inf:
        print(f"  全体: 推論 平均 {statistics.fmean(all_inf):.1f} ms / 95% {p95(all_inf):.1f} ms  温度 {cpu_temp_c()} ℃")
    clf.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--model")
    ap.add_argument("--all-models", action="store_true")
    ap.add_argument("--repeat", type=int, default=10)
    ap.add_argument("--no-group", action="store_true")
    ap.add_argument("--csv")
    args = ap.parse_args()

    cfg = tomllib.loads((BASE / "config.toml").read_text(encoding="utf-8"))["classifier"]
    if args.no_group:
        cfg["use_group"] = False
    labels = load_labels(BASE / cfg["labels"])
    images = sorted(p for p in Path(args.folder).iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    models = sorted((BASE / "assets/models").glob("*.tflite")) if args.all_models \
        else [Path(args.model) if args.model else BASE / cfg["model"]]
    f = open(args.csv, "w", newline="", encoding="utf-8") if args.csv else None
    writer = csv.DictWriter(f, fieldnames=["model", "image", "status", "ja", "en", "score", "pre_avg_ms",
                                           "infer_avg_ms", "infer_p95_ms", "cpu_temp_c", "time"]) if f else None
    if writer:
        writer.writeheader()
    for m in models:
        run(m, images, labels, cfg, args.repeat, writer)
    if f:
        f.close()


if __name__ == "__main__":
    main()
