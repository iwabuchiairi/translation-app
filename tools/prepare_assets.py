"""準備の時（ネットにつながっている時に1度だけ）に、必要なファイルを全部そろえる。

  - 画像分類モデル（MediaPipe）
  - ImageNet の語の一覧、WordNet・日本語 WordNet（日本語ラベルを作る材料）
  - 英語の読み上げ音声（Piper）
そのあと、日本語ラベル表を作り、実行時に使うファイルの指紋（SHA-256）を assets/manifest.sha256 に書く。
入手元・指紋・日時は assets/SOURCES.tsv に残す（どこから何を入れたかの記録）。

    python tools/prepare_assets.py              # 全部
    python tools/prepare_assets.py --skip-voice # 読み上げ音声を除く
    python tools/prepare_assets.py --manifest-only

実行時（アプリ）は、ここで入れたファイルしか読まない。このスクリプトだけが通信する。
"""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
A = BASE / "assets"

# (保存先, 入手元, 期待する SHA-256 か None)
# 指紋がわかっているものは照合する。None は初回に記録する（以後の照合は manifest で行う）。
MP = "https://storage.googleapis.com/mediapipe-models/image_classifier"
NLTK = "https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora"
PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium"
DOWNLOADS = {
    "models": [
        ("models/efficientnet_lite0.tflite", f"{MP}/efficientnet_lite0/float32/1/efficientnet_lite0.tflite",
         "6c7ab0a6e5dcbf38a8c33b960996a55a3b4300b36a018c4545801de3a3c8bde0"),
        ("models/efficientnet_lite0_int8.tflite", f"{MP}/efficientnet_lite0/int8/1/efficientnet_lite0.tflite",
         "bc2ffe19c1118de0c0c2a9088992da5589722656e0fba81421385300a4a34b16"),
        ("models/efficientnet_lite2.tflite", f"{MP}/efficientnet_lite2/float32/1/efficientnet_lite2.tflite",
         "94b6c84a5d6de20f932558de213b50e0338dcc06ab83d8d64b12128a476b4b83"),
    ],
    "labels": [
        ("wordnet/imagenet_class_index.json",
         "https://storage.googleapis.com/download.tensorflow.org/data/imagenet_class_index.json",
         "a1e7a966a1f601d39e4b43e119b3e7dd4a2ad3ea08cf69847cbaf021013767bc"),
        ("wordnet/wordnet.zip", f"{NLTK}/wordnet.zip",
         "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59"),
        ("wordnet/omw-1.4.zip", f"{NLTK}/omw-1.4.zip",
         "3b941e664852f3297b6040236626065796a2aaf7d7f9eec8779a3beaa1096c2d"),
    ],
    "voice": [
        ("voices/en_US-lessac-medium.onnx", f"{PIPER}/en_US-lessac-medium.onnx", None),
        ("voices/en_US-lessac-medium.onnx.json", f"{PIPER}/en_US-lessac-medium.onnx.json", None),
    ],
}

# 実行時に読むファイル（manifest に載せるもの）
RUNTIME_GLOBS = ["models/*.tflite", "labels/labels_ja.csv", "voices/*.onnx", "voices/*.onnx.json"]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fetch(rel: str, url: str, expect: str | None, force: bool) -> str:
    dst = A / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not force:
        print(f"  あり   {rel}")
    else:
        print(f"  取得   {rel}  ← {url}")
        tmp = dst.with_suffix(dst.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "offline-prepare/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        tmp.replace(dst)
    got = sha256(dst)
    if expect and got != expect:
        dst.rename(dst.with_suffix(dst.suffix + ".bad"))
        raise SystemExit(f"指紋が違います: {rel}\n  期待 {expect}\n  実際 {got}\n"
                         "入手元のファイルが変わった可能性があります。確認してから期待値を更新してください。")
    with open(A / "SOURCES.tsv", "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{rel}\t{url}\t{got}\t{'照合済' if expect else '初回記録'}\n")
    return got


def write_manifest() -> None:
    lines = ["# 実行時に読むファイルの指紋。tools/prepare_assets.py が作る。手で直さない。"]
    for g in RUNTIME_GLOBS:
        for p in sorted(A.glob(g)):
            lines.append(f"{sha256(p)}  assets/{p.relative_to(A).as_posix()}")
    (A / "manifest.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"指紋を記録しました: assets/manifest.sha256（{len(lines) - 1} ファイル）")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-voice", action="store_true")
    ap.add_argument("--force", action="store_true", help="あっても取り直す")
    ap.add_argument("--manifest-only", action="store_true", help="取得せず、指紋の記録だけ作り直す")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)

    if not args.manifest_only:
        for group, items in DOWNLOADS.items():
            if group == "voice" and args.skip_voice:
                continue
            print(f"[{group}]")
            for rel, url, expect in items:
                fetch(rel, url, expect, args.force)
        print("[日本語ラベル表]")
        subprocess.run([sys.executable, str(BASE / "tools/build_ja_labels.py"),
                        "--wordnet-zip", str(A / "wordnet/wordnet.zip"),
                        "--omw-zip", str(A / "wordnet/omw-1.4.zip"),
                        "--index", str(A / "wordnet/imagenet_class_index.json"),
                        "--out", str(A / "labels/labels_ja.csv")], check=True)
    write_manifest()


if __name__ == "__main__":
    main()
