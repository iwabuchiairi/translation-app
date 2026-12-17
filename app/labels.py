"""日本語ラベル表（assets/labels/labels_ja.csv）を読む。

列: index, wnid, en, ja, group_en, group_ja, note
  - index    : モデルの出力番号（ImageNet の 0〜999）
  - en / ja  : その語の英語・日本語
  - group_*  : まとめた語（例: チワワ → 犬 / dog）。なければ空
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Label:
    index: int
    en: str
    ja: str
    group_en: str
    group_ja: str
    note: str

    def word(self, use_group: bool) -> tuple[str, str]:
        """（日本語, 英語）を返す。"""
        if use_group and self.group_ja:
            return self.group_ja, self.group_en
        return self.ja, self.en


def load_labels(path: Path) -> dict[int, Label]:
    labels: dict[int, Label] = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            i = int(row["index"])
            labels[i] = Label(i, row["en"], row["ja"] or row["en"],
                              row.get("group_en", ""), row.get("group_ja", ""), row.get("note", ""))
    return labels
