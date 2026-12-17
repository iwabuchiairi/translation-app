"""ImageNet の 1000 語に、日本語とまとめ語を付けた表（labels_ja.csv）を作る。準備の時だけ使う。

材料（すべて準備の時に手元へ入れる。ここでは通信しない）:
  - imagenet_class_index.json : 出力番号 → WordNet の ID と英語名
  - wordnet.zip   : WordNet 3.0（上位語をたどるため。data.noun を直接読む）
  - omw-1.4.zip   : Open Multilingual Wordnet（日本語 WordNet の wn-data-jpn.tab を含む）
  ※ NLTK のライブラリは使わない（版による違いと、自動ダウンロードの仕組みを避けるため）

日本語の決め方:
  1. tools/labels_ja_overrides.csv に書いた語（人が直したもの）を最優先
  2. 日本語 WordNet の、その語の見出し
  3. 見出しがなければ、上位の語の日本語に「の一種」を付ける（例: → 猫の一種）

まとめ語: GROUPS の語の下位にある語は、その語にまとめる（チワワ → 犬）。

    python tools/build_ja_labels.py --wordnet-zip wordnet.zip --omw-zip omw-1.4.zip \
        --index imagenet_class_index.json --out assets/labels/labels_ja.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import zipfile
from collections import defaultdict
from pathlib import Path

# まとめ語（WordNet 3.0 の名詞の番号, 確認用の英語見出し, 日本語, 英語）。上から順に、最初に当てはまったものを使う。
GROUPS = [
    ("02084071", "dog", "犬", "dog"),
    ("02121808", "domestic_cat", "猫", "cat"),
    ("02114100", "wolf", "オオカミ", "wolf"),
    ("02131653", "bear", "クマ", "bear"),
    ("02484322", "monkey", "サル", "monkey"),
    ("01726692", "snake", "ヘビ", "snake"),
    ("01674464", "lizard", "トカゲ", "lizard"),
    ("01662784", "turtle", "カメ", "turtle"),
    ("01639765", "frog", "カエル", "frog"),
    ("01482330", "shark", "サメ", "shark"),
    ("01772222", "spider", "クモ", "spider"),
    ("02164464", "beetle", "甲虫", "beetle"),
    ("02274259", "butterfly", "チョウ", "butterfly"),
    ("01503061", "bird", "鳥", "bird"),
    ("12992868", "fungus", "キノコ", "mushroom"),
]


def read_wordnet_nouns(zpath: Path) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """data.noun から {番号: 英語見出し}, {番号: 上位語の番号} を作る。"""
    words, hypers = {}, {}
    with zipfile.ZipFile(zpath) as z:
        name = next(n for n in z.namelist() if n.endswith("/data.noun"))
        for raw in z.read(name).decode("utf-8", "replace").splitlines():
            if raw.startswith("  "):  # ライセンス文
                continue
            t = raw.split(" | ")[0].split()
            off, w_cnt = t[0], int(t[3], 16)
            words[off] = [t[4 + 2 * k] for k in range(w_cnt)]
            p = 4 + 2 * w_cnt
            p_cnt = int(t[p])
            ptrs = t[p + 1: p + 1 + 4 * p_cnt]
            hypers[off] = [ptrs[k + 1] for k in range(0, len(ptrs), 4)
                           if ptrs[k] in ("@", "@i") and ptrs[k + 2] == "n"]
    return words, hypers


def read_japanese(zpath: Path) -> dict[str, list[str]]:
    ja = defaultdict(list)
    with zipfile.ZipFile(zpath) as z:
        name = next(n for n in z.namelist() if n.endswith("jpn/wn-data-jpn.tab"))
        for line in z.read(name).decode("utf-8").splitlines():
            if line.startswith("#"):
                continue
            p = line.split("\t")
            if len(p) >= 3 and p[0].endswith("-n") and p[1].endswith("lemma"):
                ja[p[0][:-2]].append(p[2])
    return ja


def pick_ja(lemmas: list[str]) -> str:
    """日本語 WordNet の見出しから1つ選ぶ。空白入り・長すぎる語は後ろに回す。"""
    clean = [l.replace("+", "").replace("_", " ").strip() for l in lemmas if l.strip()]
    if not clean:
        return ""
    return sorted(clean, key=lambda s: (" " in s, len(s) > 10, clean.index(s)))[0]


def ancestors(off: str, hypers: dict[str, list[str]]) -> list[str]:
    """近い順の上位語（幅優先）。"""
    seen, order, frontier = set(), [], list(hypers.get(off, []))
    while frontier:
        nxt = []
        for h in frontier:
            if h not in seen:
                seen.add(h)
                order.append(h)
                nxt.extend(hypers.get(h, []))
        frontier = nxt
    return order


def load_overrides(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        rows = (r for r in csv.DictReader(f) if r.get("key") and not r["key"].startswith("#"))
        return {r["key"].strip(): {k: (v or "").strip() for k, v in r.items()} for r in rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wordnet-zip", required=True)
    ap.add_argument("--omw-zip", required=True)
    ap.add_argument("--index", required=True, help="imagenet_class_index.json")
    ap.add_argument("--overrides", default=str(Path(__file__).with_name("labels_ja_overrides.csv")))
    ap.add_argument("--out", default="assets/labels/labels_ja.csv")
    args = ap.parse_args()

    words, hypers = read_wordnet_nouns(Path(args.wordnet_zip))
    ja_wn = read_japanese(Path(args.omw_zip))
    for off, head, _, _ in GROUPS:
        if head not in words.get(off, []):
            raise SystemExit(f"まとめ語の番号が合いません: {off} は {words.get(off)}（{head} のはず）")
    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    overrides = load_overrides(Path(args.overrides))
    unused = set(overrides)

    rows, stats = [], defaultdict(int)
    for i in range(len(index)):
        wnid, key = index[str(i)]
        off = wnid[1:]
        en = key.replace("_", " ")
        ja, note = pick_ja(ja_wn.get(off, [])), ""
        anc = ancestors(off, hypers)
        if ja:
            stats["wordnet"] += 1
        else:
            for h in anc:
                hj = pick_ja(ja_wn.get(h, []))
                if hj:
                    ja, note = f"{hj}の一種", f"上位語から: {words[h][0]}"
                    break
            stats["hypernym" if ja else "english"] += 1
        g_ja = g_en = ""
        for goff, _, gja, gen in GROUPS:
            if goff in anc:
                g_ja, g_en = gja, gen
                break

        o = overrides.get(key)
        if o:
            unused.discard(key)
            stats["override"] += 1
            ja = o.get("ja") or ja
            en = o.get("en") or en
            if o.get("group_ja") == "-":
                g_ja = g_en = ""
            elif o.get("group_ja"):
                g_ja, g_en = o["group_ja"], o.get("group_en") or g_en
            note = "人が修正" + (f"（{o['memo']}）" if o.get("memo") else "")
        rows.append({"index": i, "wnid": wnid, "key": key, "en": en, "ja": ja or en,
                     "group_en": g_en, "group_ja": g_ja, "note": note,
                     "ja_candidates": "|".join(ja_wn.get(off, []))})

    if unused:
        print("注意: 直しの表に、ImageNet にない key があります:", ", ".join(sorted(unused)))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    grouped = sum(1 for r in rows if r["group_ja"])
    print(f"{out}: {len(rows)}語  日本語WordNet {stats['wordnet']} / 上位語で補完 {stats['hypernym']} / "
          f"英語のまま {stats['english']} / 人が修正 {stats['override']} / まとめ語あり {grouped}")


if __name__ == "__main__":
    main()
