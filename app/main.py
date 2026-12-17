"""かざして学ぶ辞書 フェーズ1（画像識別）の起動。

    python -m app.main                 # config.toml を使う
    python -m app.main --source files  # カメラなしで samples/ の画像を流して試す
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import tomllib
from pathlib import Path

from . import offline

BASE = Path(__file__).resolve().parent.parent
log = logging.getLogger("main")


class App:
    def __init__(self, cfg: dict, egress: offline.EgressMonitor):
        # 重いライブラリは、監査フックを入れた後に読み込む（読み込み時の通信も記録するため）
        from .camera import FrameStore, make_camera
        from .classifier import Classifier
        from .engine import Engine
        from .labels import load_labels
        from .metrics import Metrics
        from .speech import Speaker

        self.cfg, self.egress = cfg, egress
        cam_cfg = dict(cfg["camera"])
        cam_cfg["files_dir"] = str(BASE / cam_cfg.get("files_dir", "samples"))
        self.store = FrameStore()
        self.camera = make_camera(self.store, cam_cfg)
        labels = load_labels(BASE / cfg["classifier"]["labels"])
        self.clf = Classifier(str(BASE / cfg["classifier"]["model"]), labels, cfg["classifier"])
        self.speaker = Speaker(cfg["speech"], BASE)
        m = cfg.get("metrics", {})
        self.metrics = Metrics(BASE / m.get("csv", "logs/metrics.csv"), float(m.get("interval_s", 10)))
        self.engine = Engine(self.store, self.camera, self.clf, self.speaker, self.metrics,
                             cfg["classifier"], cfg["speech"])
        self.model_name = Path(cfg["classifier"]["model"]).name
        self.label_count = len(labels)

    def start(self) -> None:
        self.camera.start()
        self.speaker.start()
        self.engine.start()
        threading.Thread(target=self.metrics.writer_loop, args=(self._extra,), daemon=True,
                         name="metrics").start()

    def _extra(self) -> dict:
        return {"egress_attempts": self.egress.count, "camera_ms": round(self.camera.capture_ms, 1),
                "model": self.model_name}

    def state(self) -> dict:
        s = self.engine.state()
        s["metrics"] = self.metrics.snapshot()
        s["metrics"]["camera_ms"] = round(self.camera.capture_ms, 1)
        s["speech"] = dict(self.speaker.status)
        s["egress"] = self.egress.snapshot()
        s["camera"] = {"source": self.cfg["camera"]["source"], "error": self.camera.error}
        s["model"] = {"name": self.model_name, "labels": self.label_count}
        return s


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(BASE / "config.toml"))
    ap.add_argument("--source", choices=["picamera2", "opencv", "files"], help="camera.source を上書き")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-verify", action="store_true", help="指紋の照合を飛ばす（開発用）")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    if args.source:
        cfg["camera"]["source"] = args.source
    if args.port:
        cfg["server"]["port"] = args.port

    off = cfg.get("offline", {})
    offline.apply_offline_env()
    egress = offline.EgressMonitor(off.get("socket_policy", "log"), BASE / off.get("egress_log", "logs/egress_attempts.jsonl"))
    egress.install()

    if off.get("verify", True) and not args.no_verify:
        problems = offline.verify_manifest(BASE, BASE / off.get("manifest", "assets/manifest.sha256"))
        if problems:
            for p in problems:
                log.error(p)
            log.error("準備の時に入れたファイルと一致しないため、起動しません。")
            return 2
        log.info("ファイルの指紋を照合しました（一致）")

    app = App(cfg, egress)
    app.start()

    from .server import make_server
    srv = make_server(app, cfg["server"], BASE / "web")
    log.info("画面: http://%s:%s/", cfg["server"].get("host"), cfg["server"].get("port"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        app.clf.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
