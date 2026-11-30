"""本機 llama.cpp（llama-server）生命週期管理（純標準函式庫）。

讓使用者可在設定頁指定 llama-server 執行檔與 .gguf 模型檔
（若 model_path 留空，會自動掃描 models/ 目錄下的第一個 .gguf 檔）。
"""
import atexit
import os
import shlex
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

_LOCK = threading.Lock()
_PROC = None
_META = {}


def _get_hub():
    """若執行於 novel-studio 內，優先委派給全站唯一的 studio.llama_hub，避免多模組搶 8080 埠。"""
    try:
        from studio import llama_hub
        return llama_hub
    except Exception:
        return None


def _hub_root(models_dir):
    if models_dir:
        return Path(models_dir).resolve().parent
    return Path(__file__).resolve().parent.parent


class LlamaError(Exception):
    pass


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _find_default_gguf(models_dir):
    if not models_dir:
        return ""
    p = Path(models_dir)
    if not p.is_dir():
        return ""
    ggufs = sorted(p.glob("*.gguf"))
    return str(ggufs[0]) if ggufs else ""


def resolve_config(cfg, models_dir=None):
    raw = cfg.get("llama") if isinstance(cfg, dict) and isinstance(cfg.get("llama"), dict) else {}
    server_bin = str(raw.get("server_bin") or "").strip()
    model_path = str(raw.get("model_path") or "").strip()
    using_default_model = not model_path
    if not model_path and models_dir:
        model_path = _find_default_gguf(models_dir)
    host = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(raw.get("port") or 8080)
    except (TypeError, ValueError):
        port = 8080
    args = str(raw.get("args") if raw.get("args") is not None else "-ngl 99 -c 8192 -fa on -np 1").strip()
    auto_start = raw.get("auto_start", True) is not False
    return {
        "server_bin": server_bin,
        "model_path": model_path,
        "using_default_model": using_default_model,
        "host": host,
        "port": port,
        "args": args,
        "auto_start": auto_start,
        "base_url": "http://%s:%d/v1" % (host, port),
    }


def probe_alive(host, port, timeout=1.5):
    opener = _no_proxy_opener()
    for path in ("/health", "/v1/models"):
        url = "http://%s:%d%s" % (host, int(port), path)
        try:
            with opener.open(url, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def _proc_running():
    return _PROC is not None and _PROC.poll() is None


def probe_loaded_model(host, port, timeout=1.2):
    """查詢執行中的 llama-server /v1/models，取得實際載入的模型名稱或路徑。"""
    opener = _no_proxy_opener()
    url = "http://%s:%d/v1/models" % (host, int(port))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not (200 <= resp.status < 300):
                return ""
            import json
            data = json.loads(resp.read().decode("utf-8", "replace"))
            items = data.get("data") or []
            if items and isinstance(items[0], dict):
                return str(items[0].get("id") or "").strip()
    except Exception:
        return ""
    return ""


def _same_model_name(a, b):
    if not a or not b:
        return False
    na = Path(str(a)).name.lower()
    nb = Path(str(b)).name.lower()
    return na == nb or str(a).lower() == str(b).lower()


def status(cfg, models_dir=None):
    info = resolve_config(cfg, models_dir)
    hub = _get_hub()
    if hub is not None:
        st = hub.status(_hub_root(models_dir), models_dir)
        return {
            **info,
            "bin_exists": bool(info["server_bin"] and Path(info["server_bin"]).is_file()) or st["bin_exists"],
            "model_exists": bool(info["model_path"] and Path(info["model_path"]).is_file()),
            "running": st["running"],
            "ready": st["ready"],
            "managed": st["managed"],
            "pid": st["pid"],
            "active_model": st["active_model"],
            "loaded_model": st["loaded_model"],
        }
    managed = _proc_running()
    alive = probe_alive(info["host"], info["port"], timeout=0.8)
    loaded_raw = probe_loaded_model(info["host"], info["port"], timeout=0.8) if alive else ""
    active_path = _META.get("model_path") if managed else ""
    loaded_name = Path(active_path).name if active_path else (Path(loaded_raw).name if loaded_raw else "")
    bin_exists = bool(info["server_bin"] and Path(info["server_bin"]).is_file())
    model_exists = bool(info["model_path"] and Path(info["model_path"]).is_file())
    return {
        **info,
        "bin_exists": bin_exists,
        "model_exists": model_exists,
        "running": alive or managed,
        "ready": alive,
        "managed": managed,
        "pid": _PROC.pid if managed else None,
        "active_model": active_path,
        "loaded_model": loaded_name,
    }


def start(cfg, models_dir=None, *, model_path_override=None, wait_seconds=45):
    global _PROC, _META
    info = resolve_config(cfg, models_dir)
    target_model = str(model_path_override or "").strip() or info["model_path"]
    hub = _get_hub()
    if hub is not None:
        try:
            hub.start(
                _hub_root(models_dir),
                role="translation",
                model_path_override=target_model or None,
                mmproj_path_override="",
                args_override=info["args"],
                server_bin_override=info["server_bin"] or None,
                host_override=info["host"],
                port_override=info["port"],
                models_dir=models_dir,
                wait_seconds=wait_seconds,
            )
            return status(cfg, models_dir)
        except hub.LlamaHubError as err:
            raise LlamaError(str(err))
    with _LOCK:
        alive = probe_alive(info["host"], info["port"], timeout=1.0)
        if alive:
            loaded_raw = probe_loaded_model(info["host"], info["port"], timeout=1.0)
            active = _META.get("model_path") if _proc_running() else loaded_raw
            same_model = _same_model_name(active, target_model)
            if (not target_model) or same_model:
                return status(cfg, models_dir)
            if _proc_running():
                _stop_locked()
            else:
                raise LlamaError(
                    "埠 %d 已被外部 llama-server 佔用（目前載入：%s），無法自動切換為 %s，請先手動關閉外部程序"
                    % (info["port"], Path(loaded_raw).name if loaded_raw else "未知", Path(target_model).name)
                )
        if not info["server_bin"] or not Path(info["server_bin"]).is_file():
            raise LlamaError("找不到 llama-server 執行檔：請先在設定頁填入 llama-server.exe 路徑")
        if not target_model or not Path(target_model).is_file():
            raise LlamaError("找不到 .gguf 模型檔：%s" % (target_model or "（尚未指定）"))

        if _proc_running():
            _stop_locked()

        cmd = [
            info["server_bin"],
            "-m", target_model,
            "--host", info["host"],
            "--port", str(info["port"]),
        ]
        if info["args"]:
            cmd.extend(shlex.split(info["args"], posix=(os.name != "nt")))

        kwargs = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(Path(info["server_bin"]).resolve().parent),
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            _PROC = subprocess.Popen(cmd, **kwargs)
        except OSError as err:
            _PROC = None
            raise LlamaError("啟動 llama-server 失敗：%s" % err)
        _META = {"model_path": target_model, "port": info["port"]}

    deadline = time.time() + float(wait_seconds)
    while time.time() < deadline:
        if not _proc_running():
            code = _PROC.returncode if _PROC else -1
            raise LlamaError("llama-server 啟動後異常結束（退出碼 %s），請檢查參數與模型" % code)
        if probe_alive(info["host"], info["port"], timeout=1.0):
            return status(cfg, models_dir)
        time.sleep(0.5)
    raise LlamaError("等待 llama-server 就緒逾時（%d 秒）" % int(wait_seconds))


def _stop_locked():
    global _PROC, _META
    if _PROC is not None:
        try:
            if _PROC.poll() is None:
                _PROC.terminate()
                try:
                    _PROC.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _PROC.kill()
        except Exception:
            pass
    _PROC = None
    _META = {}


def stop():
    hub = _get_hub()
    if hub is not None:
        hub.stop(force_port=True)
    with _LOCK:
        _stop_locked()


def ensure_started_for_url(cfg, base_url, models_dir=None, *, model_path_override=None):
    info = resolve_config(cfg, models_dir)
    if not info["auto_start"]:
        return False
    norm_a = str(base_url or "").rstrip("/")
    norm_b = info["base_url"].rstrip("/")
    if norm_a != norm_b:
        return False
    target_model = str(model_path_override or "").strip() or info["model_path"]
    if not info["server_bin"] or not target_model:
        return False
    start(cfg, models_dir, model_path_override=target_model)
    return True


atexit.register(stop)
