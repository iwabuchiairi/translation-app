準備の時に `python tools/prepare_assets.py` で、ここへモデル・ラベル・音声が入ります。
どれも Git には載せません（大きいことと、配布条件がそれぞれ違うため）。

```
assets/
  models/          画像分類モデル（MediaPipe）
  voices/          英語の読み上げ音声（Piper）
  wordnet/         日本語ラベルの材料（ImageNet の語一覧、WordNet、日本語 WordNet）
  labels/          作った日本語ラベル表（labels_ja.csv）
  manifest.sha256  実行時に照合する指紋
  SOURCES.tsv      入手元・指紋・日時の記録
```
