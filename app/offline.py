"""外部通信ゼロのための、アプリの中でできること。

1. 起動前に、準備の時に記録したファイルの指紋（SHA-256）と照合する（層5：事前そろえ）。
2. Python の監査フック（sys.addaudithook）で、このプロセスからの通信の試みを記録する。
   policy="block" なら記録したうえで止める。

注意（知見として残す点）:
- 監査フックが見えるのは Python の socket モジュールを通る通信だけ。
  C/C++ の拡張（MediaPipe の中など）が直接ソケットを開いた場合や、
  サブプロセス（open_jtalk、pw-play）の通信は見えない。
  それらは フェーズ5 の systemd（IPAddressDeny）と nftables で止めて確かめる。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import sys
import threading
import time
from pathlib import Path

# ライブラリの自動ダウンロード・利用状況の送信を止める環境変数（層4）。
# フェーズ1で使うライブラリには不要なものもあるが、後のフェーズで足すライブラリに備えて先に置く。
OFFLINE_ENV = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_DATASETS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "GRADIO_ANALYTICS_ENABLED": "False",
    "PIP_NO_INDEX": "1",
}


def apply_offline_env() -> None:
    for k, v in OFFLINE_ENV.items():
        os.environ.setdefault(k, v)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_manifest(base: Path, manifest: Path) -> list[str]:
    """照合して、問題の一覧を返す（空なら合格）。"""
    if not manifest.exists():
        return [f"指紋の記録がありません: {manifest}（tools/prepare_assets.py を準備の時に実行）"]
    problems = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        digest, rel = line.split(None, 1)
        p = base / rel.strip()
        if not p.exists():
            problems.append(f"ファイルがありません: {rel}")
        elif sha256_file(p) != digest:
            problems.append(f"指紋が一致しません: {rel}")
    return problems


def _is_loopback(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    host = str(host)
    if host in ("localhost", "", "ip6-localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False  # ホスト名（名前解決が要る＝外へ出ようとしている可能性）


class EgressMonitor:
    """このプロセスからの、ローカル以外への通信の試みを数えて記録する。"""

    WATCH = {"socket.connect", "socket.sendto", "socket.sendmsg",
             "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
             "socket.gethostbyaddr", "urllib.Request"}

    def __init__(self, policy: str, log_path: Path):
        if policy not in ("log", "block"):
            raise ValueError("socket_policy は log か block")
        self.policy = policy
        self.log_path = log_path
        self.count = 0
        self.recent: list[dict] = []
        self._lock = threading.Lock()
        self._local = threading.local()

    def install(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        sys.addaudithook(self._hook)

    def _target(self, event: str, args: tuple):
        if event == "urllib.Request":
            return args[0]
        if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            addr = args[1] if len(args) > 1 else None
            if isinstance(addr, (str, bytes)):  # UNIXソケット（PipeWire など）はローカル
                return None
            if isinstance(addr, tuple) and addr:
                return None if _is_loopback(addr[0]) else f"{addr[0]}:{addr[1] if len(addr) > 1 else ''}"
            return None
        # 名前解決
        host = args[0] if args else None
        return None if _is_loopback(host) else f"{host}"

    def _hook(self, event: str, args: tuple) -> None:
        if event not in self.WATCH:
            return
        if getattr(self._local, "busy", False):
            return
        target = self._target(event, args)
        if target is None:
            return
        self._local.busy = True
        try:
            rec = {"t": time.time(), "event": event, "target": target,
                   "thread": threading.current_thread().name, "policy": self.policy}
            with self._lock:
                self.count += 1
                self.recent = (self.recent + [rec])[-20:]
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        finally:
            self._local.busy = False
        if self.policy == "block":
            raise PermissionError(f"外部通信は禁止されています: {event} {target}")

    def snapshot(self) -> dict:
        with self._lock:
            return {"policy": self.policy, "count": self.count, "recent": list(self.recent[-5:])}
