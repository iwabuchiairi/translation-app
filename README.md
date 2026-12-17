# かざして学ぶ辞書：フェーズ1（画像識別）

カメラにかざした物の名前を、日本語と英語で表示して読み上げます。
映像はラズパイの外に出しません。実行中の外部通信はゼロです。通信が要るのは準備の時の1度だけです。

| 項目 | 内容 |
|---|---|
| 判定 | MediaPipe Tasks の画像分類（EfficientNet-Lite0、ImageNet の 1000 語） |
| 日本語 | 日本語 WordNet から自動で付け、よく使う約300語は人が直した表で上書き |
| まとめ語 | 犬の品種 → 「犬」のように、細かすぎる語をまとめて答える（切り替え可） |
| 読み上げ | 日本語は Open JTalk、英語は Piper。Bluetooth スピーカーへ PipeWire 経由で出す |
| 画面 | Python 標準の http.server と素の HTML/JS。外部の CDN やフォントは読まない |
| 通信の確認 | アプリ内の監視（Python の監査フック）で、外へ出ようとした試みを数えて画面に出す |

## フォルダ

```
app/        本体（main, camera, classifier, labels, speech, engine, server, offline, metrics）
web/        画面（index.html, app.js, style.css）
tools/      準備の時に使う道具（prepare_assets, build_ja_labels, labels_ja_overrides.csv, bench）
assets/     準備の時に入れるファイル（モデル・ラベル・音声）と、その指紋
systemd/    常時動かすためのサービス設定
samples/    カメラなしで試すための画像
logs/       測定（metrics.csv）と、通信の試みの記録（egress_attempts.jsonl）
```

## 準備の時（ネットにつないで1度だけ）

ラズパイ OS（64bit）で実行します。

1. apt で入れるもの

   ```bash
   sudo apt install -y python3-venv python3-picamera2 python3-opencv python3-numpy \
     open-jtalk open-jtalk-mecab-naist-jdic hts-voice-nitech-jp-atr503-m001 pipewire-bin libegl1 libgles2
   ```

2. Python の環境（picamera2 を apt から使うため `--system-site-packages`）

   ```bash
   cd ~/kazashite
   python3 -m venv --system-site-packages .venv
   . .venv/bin/activate
   pip download -r requirements.txt -d wheels      # 入れ直しに備えて手元に保存
   pip install --no-index --find-links wheels -r requirements.txt
   ```

3. モデル・ラベル・音声をそろえ、指紋を記録する

   ```bash
   python tools/prepare_assets.py
   ```

   - 入手元と指紋は `assets/SOURCES.tsv` に、実行時に照合する指紋は `assets/manifest.sha256` に書かれます。
   - モデルと WordNet は、指紋を決め打ちで照合します（入手元のファイルが変わっていたら止まります）。

4. Bluetooth スピーカーをつなぐ（1度だけ）

   ```bash
   bluetoothctl
   # power on → scan on → pair XX:XX:… → trust XX:XX:… → connect XX:XX:… → quit
   ```

## 実行

```bash
. .venv/bin/activate
python -m app.main                 # Camera Module 3
python -m app.main --source files  # カメラなし（samples/ の画像を流す）
```

ブラウザで `http://<ラズパイのIP>:8080/` を開きます。受け付ける送信元は `config.toml` の `server.allow` で決めます。

常時動かすときは `systemd/kazashite.service` の先頭に書いた手順で、ユーザーのサービスとして登録します。

### 画面の使い方

- 枠の中に物をかざすと、連続で判定して表示します。同じ答えが続くと自動で読み上げます。
- **これは何？**（Space キー）を押すと、ピントを合わせて1枚で判定し、画面を止めて読み上げます。**ライブに戻る**（Esc キー）で元の画面に戻ります。
- 「わからない」の境目と、まとめ語の有無は画面で変えられます。
- 下の帯に、判定の時間（平均と95%）、温度、メモリ、読み上げの状態を出します。

## 測る（知見用）

- 動かしている間、`logs/metrics.csv` に10秒ごとの値を追記します。
  - 記録する値：判定の時間、温度、速度低下の有無（vcgencmd）、メモリ、通信の試みの件数
  - 時刻は電池なしの RTC では信用できないため、起動IDと連番を主にしています。
- モデル同士は、画像のフォルダで比べられます。

  ```bash
  python tools/bench.py samples --all-models --repeat 20 --csv logs/bench.csv
  ```

  - 入っているモデル：lite0（float32 / int8）、lite2

参考値（クラウドの x86 で測った値です。ラズパイの値ではありません）：
lite0 は約13 ms、lite0 の int8 は約7 ms、lite2 は約25 ms でした。

## 通信について、フェーズ1で分かったこと

- **Python 標準の Web サーバーは、起動時に自分のホスト名を名前解決する。**
  - `HTTPServer.server_bind()` の中の `socket.getfqdn()` が `gethostbyaddr` を呼びます。DNS の設定によっては、外への問い合わせになります。
  - 最初に動かした時点で、アプリ内の監視が1件として記録しました。
  - `app/server.py` で、この処理を飛ばすようにしています。
- **アプリ内の監視が見えるのは、Python の socket を通る通信だけ。**
  - MediaPipe の中（C++）、Open JTalk、pw-play などの別プロセスの通信は見えません。
  - これらはフェーズ5で、systemd と nftables、外からの観測で確かめます。
- **ブラウザの読み上げ（speechSynthesis）は使っていない。** ブラウザによってはネット上の音声を使うためです。
- **画面には CSP を付けている。** 外部の読み込みを禁止し、うっかり CDN を足しても読み込まれないようにしています。

`config.toml` の `offline.socket_policy` を `block` にすると、記録したうえで止めます。
フェーズ1では、何が外へ出ようとするかの棚卸しのため、記録だけ（`log`）にしています。

## 分かっている弱点

- ImageNet には「人」の語がありません。人が写ると、服の名前（スーツ・ガウンなど）で答えます。
- ImageNet にない物は、近い語で答えます（例：ひまわり → デージー）。境目と「ほかの候補」で見極めます。
- 犬の品種、車の種類、楽器などは細かく、台所の道具などは少なめと、語の偏りがあります。足りない語はフェーズ3の「自分のものの登録」で補う予定です。
- 自動で付けた日本語には不自然な語が残っています。`tools/labels_ja_overrides.csv` に足して、`python tools/prepare_assets.py` で作り直します。作り直すと指紋も更新されます。
- 英語の読み上げ（Piper）は、まだ実機で鳴らしていません。日本語は Open JTalk で音声ファイルを作るところまで確認済みです。

## ライセンスの確認が要るもの

| もの | 条件 |
|---|---|
| WordNet 3.0 | WordNet License（Princeton） |
| 日本語 WordNet | NICT のライセンス（`omw-1.4.zip` 内の `jpn/LICENSE`） |
| MediaPipe / EfficientNet-Lite | Apache 2.0 |
| Piper の音声 | 音声ごとに異なる（lessac は MODEL_CARD を確認） |
| Open JTalk の音声 | nitech_jp_atr503_m001 は CC BY 3.0 |
