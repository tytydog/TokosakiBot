"""Test Windows startup through an isolated registry key, never the real Run key."""

import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path

if os.name != "nt":
    sys.exit(0)

import winreg
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(MYAI_ENV="test", MYAI_DATA=tmp)
    Path(tmp, "web.key").write_text("test")
    Path(tmp, "bridge.key").write_text("qq")
    from app import app
    import windows_startup as startup

    startup.RUN_KEY = "Software\\MyAI-test-" + uuid.uuid4().hex
    startup.LAUNCHER = Path(tmp) / "MyAI.exe"
    startup.COMMAND = f'"{startup.LAUNCHER}"'
    startup.register(app)
    auth = {"Authorization": "Bearer test"}
    client = app.test_client()
    url = "/api/startup"
    assert client.get(url).status_code == 403
    assert (
        client.post(
            url, headers={"Authorization": "Bearer qq"}, json={"enabled": True}
        ).status_code
        == 403
    )
    assert client.post(url, headers=auth, json={"enabled": "yes"}).status_code == 400
    assert not client.get(url, headers=auth).json["enabled"]
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            page.set_default_timeout(6000)
            page.goto(f"http://127.0.0.1:{server.server_port}/#key=test")
            nav = '#navigation [data-tab="settings"]'
            page.click(nav)
            toggle = page.get_by_role("switch", name="开机自启动")
            expect(toggle).to_be_enabled()
            expect(toggle).not_to_be_checked()
            toggle.click()
            expect(toggle).to_be_checked()
            assert startup.LAUNCHER.is_file()
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, startup.RUN_KEY) as key:
                assert winreg.QueryValueEx(key, startup.NAME)[0] == startup.COMMAND
            page.reload()
            page.click(nav)
            expect(toggle).to_be_checked()
            page.set_viewport_size({"width": 390, "height": 844})
            toggle.click()
            expect(toggle).not_to_be_checked()
            assert not startup.startup_enabled()
            browser.close()
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, startup.RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, startup.NAME, 0, winreg.REG_SZ, startup.LEGACY)
            assert startup.startup_enabled()
            assert startup.startup_enabled(True)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, startup.RUN_KEY) as reader:
                assert winreg.QueryValueEx(reader, startup.NAME)[0] == startup.COMMAND
            winreg.SetValueEx(
                key, startup.NAME, 0, winreg.REG_SZ, "another installation"
            )
        assert (
            client.post(url, headers=auth, json={"enabled": False}).status_code == 409
        )
    finally:
        server.shutdown()
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, startup.RUN_KEY)
        except FileNotFoundError:
            pass
    print("PASS authenticated toggle, persistence, mobile, conflict protection")
