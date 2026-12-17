カメラなしで試すときに使う画像を置くフォルダです（jpg / png）。

    python -m app.main --source files

画像は `config.toml` の `files_interval_s` 秒ごとに切り替わります。
`tools/bench.py samples` で、モデルごとの答えと速さもまとめて測れます。
