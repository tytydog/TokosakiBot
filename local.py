import os
import secrets
import webbrowser
import threading
from pathlib import Path

from waitress import create_server
import logging
from logging.handlers import RotatingFileHandler
import sys
import httpx
import hmac
import socket

base = Path(__file__).resolve().parent
os.chdir(base)
os.environ["MYAI_ENV"] = "local"
root = base / "private"
os.environ["MYAI_DATA"] = str(root)
root.mkdir(exist_ok=True)
for name in ("web.key", "bridge.key"):
    path = root / name
    if not path.exists():
        path.write_text(secrets.token_urlsafe(40))

from app import app, db, prune, mem

if os.name == "nt":
    import windows_startup

    windows_startup.register(app)


def maintain():
    with app.app_context():
        prune()
        mem.archive_reports(db())
    threading.Timer(3600, maintain).start()


if __name__ == "__main__":
    from config import PORT

    handler = RotatingFileHandler(
        root / "myai.log", maxBytes=512000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logging.getLogger("myai").setLevel(logging.INFO)
    logging.getLogger("myai").addHandler(handler)
    app.logger.addHandler(handler)
    url = f"http://127.0.0.1:{PORT}/"
    token = (root / "web.key").read_text().strip()
    listener = socket.socket()
    if os.name == "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind(("127.0.0.1", PORT))
    except OSError:
        listener.close()
        nonce = secrets.token_hex(16)
        proof = httpx.get(
            url + "local/identity", params={"nonce": nonce}, trust_env=False, timeout=3
        )
        expected = hmac.digest(token.encode(), nonce.encode(), "sha256").hex()
        if not hmac.compare_digest(proof.text, expected):
            raise RuntimeError("Port is occupied by another process")
        server = None
    else:
        listener.listen()
        server = create_server(app, sockets=[listener], threads=8, send_bytes=1)
    if "--quiet" not in sys.argv:
        webbrowser.open(url + "#key=" + token)
    if server:
        if (root / "qq-bot.json").is_file():
            try:
                from integration.local_bot import start_bot

                start_bot(app, root)
            except Exception as exc:
                app.config["QQ_STATUS"] = "启动失败，请检查配置及依赖"
                app.logger.error("QQ 启动失败 %s", type(exc).__name__)
        threading.Thread(target=maintain, daemon=True).start()
        print("Tokosaki local " + url, flush=True)
        server.run()
