"""Optional per-user Windows sign-in launch for the local Tokosaki server."""

import os
import subprocess
import tempfile
import threading
import winreg
from pathlib import Path

from flask import jsonify, request

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "MyAI"
SCRIPT = Path(__file__).resolve().with_name("local.py")
PYTHONW = SCRIPT.parent / ".venv" / "Scripts" / "pythonw.exe"
LEGACY = f'"{PYTHONW}" "{SCRIPT}" --quiet'
LAUNCHER = SCRIPT.parent / "private" / "MyAI.exe"
COMMAND = f'"{LAUNCHER}"'
lock = threading.Lock()


def build_launcher():
    source = SCRIPT.parent / "integration" / "MyAI.cs"
    if LAUNCHER.is_file() and LAUNCHER.stat().st_mtime_ns >= source.stat().st_mtime_ns:
        return
    compiler = (
        Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    )
    if not compiler.is_file():
        raise ValueError(
            "未找到 Windows .NET Framework 编译器，无法创建 Tokosaki 启动程序。"
        )
    with tempfile.TemporaryDirectory(dir=LAUNCHER.parent) as temp:
        output = Path(temp) / LAUNCHER.name
        result = subprocess.run(
            [compiler, "/nologo", "/target:winexe", f"/out:{output}", source],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
        )
        if result.returncode:
            raise ValueError("创建 Tokosaki 启动程序失败。")
        output.replace(LAUNCHER)


def read_entry(key):
    try:
        value, kind = winreg.QueryValueEx(key, NAME)
    except FileNotFoundError:
        return None
    if kind != winreg.REG_SZ or value not in (COMMAND, LEGACY):
        raise ValueError("已有其他 MyAI 启动项，请先在 Windows 中核对。")
    return value


def startup_enabled(enabled=None):
    access = winreg.KEY_QUERY_VALUE
    if enabled is not None:
        access |= winreg.KEY_SET_VALUE
    with lock:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)
        except FileNotFoundError:
            if not enabled:
                return False
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)
        with key:
            current = read_entry(key)
            if enabled is None:
                return current is not None
            if enabled:
                if not PYTHONW.is_file() or not SCRIPT.is_file() or len(COMMAND) > 260:
                    raise ValueError("请检查 Python 环境和项目路径长度。")
                build_launcher()
                if current != COMMAND:
                    winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, COMMAND)
            elif current is not None:
                winreg.DeleteValue(key, NAME)
            return read_entry(key) is not None


def register(app):
    app.config["WINDOWS_STARTUP"] = True

    @app.route("/api/startup", methods=["GET", "POST"])
    def startup():
        enabled = None
        if request.method == "POST":
            obj = request.get_json()
            if not isinstance(obj, dict) or type(obj.get("enabled")) is not bool:
                return jsonify(error="开关值无效"), 400
            enabled = obj["enabled"]
        try:
            return jsonify(enabled=startup_enabled(enabled))
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        except OSError:
            return jsonify(error="无法访问 Windows 启动项，请检查当前账户权限。"), 503
