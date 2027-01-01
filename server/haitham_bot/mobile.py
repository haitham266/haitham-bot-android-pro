"""Runs the whole engine inside the Android app. It listens on this phone only (127.0.0.1)."""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from pathlib import Path

_server = None
_thread: threading.Thread | None = None


def _free_port() -> int:
    for p in (9555, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free port")


def start(data_dir: str, tz_hours: float = 3.0) -> str:
    """Starts the engine (once) and returns the private address, certificate fingerprint and token as JSON."""
    global _server, _thread
    import certifi
    os.environ.update(HB_EMBEDDED="1", HB_DATA=data_dir, HB_TZ_OFFSET=str(tz_hours), SSL_CERT_FILE=certifi.where(),
                      OPENBLAS_NUM_THREADS="1", TMPDIR=str(Path(data_dir) / "tmp"))
    Path(data_dir, "tmp").mkdir(parents=True, exist_ok=True)
    os.chdir(data_dir)                                       # the MetaApi SDK keeps a cache in the working directory
    stop()
    import secrets

    import uvicorn

    from . import config
    from .api import create_app
    from .db import DB
    from .security import ensure_cert, sha
    config.DATA_DIR = Path(data_dir)
    logging.basicConfig(level=logging.WARNING)
    key, crt, fp = ensure_cert(config.DATA_DIR)
    db = DB(config.DATA_DIR / "bot.db")
    db.run("UPDATE devices SET revoked=1")                   # a fresh key for every start; only this app ever receives it
    token = secrets.token_urlsafe(32)
    db.insert("devices", name="هذا الجوال", token_hash=sha(token), created=time.time(), last_seen=time.time())
    port = _free_port()
    _server = uvicorn.Server(uvicorn.Config(create_app(db=db), host="127.0.0.1", port=port, ssl_keyfile=str(key), ssl_certfile=str(crt), log_level="warning",
                                            loop="asyncio", http="h11", ws="websockets", server_header=False, timeout_graceful_shutdown=3))
    _thread = threading.Thread(target=_server.run, name="engine", daemon=True)
    _thread.start()
    for _ in range(600):
        if _server.started:
            return json.dumps({"h": "127.0.0.1", "p": port, "f": fp, "t": token})
        if not _thread.is_alive():
            break
        time.sleep(0.1)
    raise RuntimeError("the engine did not start")


def stop() -> None:
    global _server, _thread
    if _server:
        _server.should_exit = True
        if _thread:
            _thread.join(15)
    _server = _thread = None


def alive() -> bool:
    return bool(_thread and _thread.is_alive())
