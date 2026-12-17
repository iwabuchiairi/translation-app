"""読み上げ。日本語は Open JTalk、英語は Piper。どちらもオフラインで動く。

- 作った音声は cache_dir に保存し、同じ語は作り直さない（2回目以降の待ち時間を減らす）。
- 再生は外部コマンド（pw-play / aplay）。Bluetooth スピーカーは PipeWire 経由で鳴らす。
- ブラウザの読み上げ（speechSynthesis）は使わない。ブラウザによってはネット上の音声を使うため。
"""
from __future__ import annotations

import hashlib
import logging
import queue
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger("speech")


class Speaker(threading.Thread):
    def __init__(self, cfg: dict, base: Path):
        super().__init__(daemon=True, name="speech")
        self.cfg = cfg
        self.enabled = bool(cfg.get("enabled", True))
        self.cache = base / cfg.get("cache_dir", "cache/tts")
        self.cache.mkdir(parents=True, exist_ok=True)
        self.player = list(cfg.get("player", ["aplay", "-q"]))
        self.q: queue.Queue = queue.Queue()
        self.status = {"ja": "未確認", "en": "未確認", "player": "未確認",
                       "speaking": False, "last_text": "", "last_synth_ms": None,
                       "last_play_ms": None, "error": ""}
        self._piper = None
        self._piper_voice = base / cfg.get("piper_voice", "")
        self._check_tools()

    # ---- 準備 ----
    def _check_tools(self) -> None:
        c = self.cfg
        jt_ok = Path(c.get("open_jtalk", "")).exists() and Path(c.get("open_jtalk_dic", "")).exists() \
            and Path(c.get("open_jtalk_voice", "")).exists()
        self.status["ja"] = "使える" if jt_ok else "使えない（Open JTalk か辞書・音声がない）"
        self.status["en"] = "読み込み待ち" if self._piper_voice.is_file() else "使えない（Piper の音声モデルがない）"
        self.status["player"] = "使える" if shutil.which(self.player[0]) else f"使えない（{self.player[0]} がない）"

    def _load_piper(self) -> None:
        if not self._piper_voice.is_file():
            return
        try:
            try:
                from piper_tts import PiperVoice
            except ImportError:
                from piper import PiperVoice
            t0 = time.perf_counter()
            self._piper = PiperVoice.load(str(self._piper_voice))
            self.status["en"] = f"使える（読み込み {int((time.perf_counter() - t0) * 1000)} ms）"
        except Exception as e:
            self.status["en"] = f"使えない（{e}）"
            log.exception("Piper の読み込みに失敗")

    # ---- 外から呼ぶ ----
    def say(self, ja: str, en: str) -> None:
        """日本語 → 英語の順に読む。読み上げ待ちが溜まっていたら古いものは捨てる。"""
        if not self.enabled:
            return
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put([("ja", ja), ("en", en)])

    # ---- 中身 ----
    def run(self) -> None:
        self._load_piper()
        while True:
            items = self.q.get()
            self.status["speaking"] = True
            try:
                for lang, text in items:
                    if not text:
                        continue
                    wav = self._synth(lang, text)
                    if wav:
                        self._play(wav)
            except Exception as e:
                self.status["error"] = str(e)
                log.exception("読み上げに失敗")
            finally:
                self.status["speaking"] = False

    def _cache_path(self, lang: str, text: str) -> Path:
        voice = self.cfg.get("open_jtalk_voice") if lang == "ja" else str(self._piper_voice)
        h = hashlib.sha1(f"{lang}|{voice}|{text}".encode()).hexdigest()[:16]
        return self.cache / f"{lang}-{h}.wav"

    def _synth(self, lang: str, text: str) -> Path | None:
        out = self._cache_path(lang, text)
        if out.exists():
            self.status["last_synth_ms"] = 0
            return out
        t0 = time.perf_counter()
        tmp = out.with_suffix(".tmp.wav")
        if lang == "ja":
            if not self.status["ja"].startswith("使える"):
                return None
            c = self.cfg
            subprocess.run([c["open_jtalk"], "-x", c["open_jtalk_dic"], "-m", c["open_jtalk_voice"],
                            "-ow", str(tmp)], input=text.encode("utf-8"), check=True,
                           capture_output=True, timeout=20)
        else:
            if self._piper is None:
                return None
            with wave.open(str(tmp), "wb") as wf:
                self._piper.synthesize_wav(text, wf)
        tmp.replace(out)
        self.status["last_synth_ms"] = round((time.perf_counter() - t0) * 1000)
        self.status["last_text"] = text
        return out

    def _play(self, wav: Path) -> None:
        if not self.status["player"].startswith("使える"):
            return
        t0 = time.perf_counter()
        r = subprocess.run(self.player + [str(wav)], capture_output=True, timeout=30)
        self.status["last_play_ms"] = round((time.perf_counter() - t0) * 1000)
        if r.returncode != 0:
            self.status["error"] = r.stderr.decode(errors="replace")[-200:]
