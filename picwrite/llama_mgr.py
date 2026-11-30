"""本機 llama.cpp（llama-server）生命週期管理（純標準函式庫，支援 --mmproj 多模態 VLM）。

特色：
  1. 沿用 novel-studio/ntrans/llama_mgr.py 的存活偵測、自動啟動與模型熱切換機制。
  2. 原生支援 --mmproj 參數，可載入 JoyCaption / Qwen2.5-VL / Gemma-3-12B 等多模態 VLM。
  3. 智慧判斷「一魚兩吃」情境：若寫作模型與 VLM 指向同一個 .gguf 且 mmproj 相同，
     完全免重啟、零等待直接沿用同一個 llama-server。
"""
import atexit
import json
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
_LAST_USED = 0.0
_IDLE_MINUTES = 10
_WATCHDOG_STARTED = False


def _get_hub():
    try:
        from studio import llama_hub
        return llama_hub
    except Exception:
        return None


def _hub_root(models_dir):
    if models_dir:
        return Path(models_dir).resolve().parent
    return Path(__file__).resolve().parent.parent


def touch(idle_minutes=None):
    """更新最後使用時間，供閒置自動卸載 VRAM 計時器使用。"""
    global _LAST_USED, _IDLE_MINUTES
    _LAST_USED = time.time()
    if idle_minutes is not None:
        try:
            _IDLE_MINUTES = max(0, int(idle_minutes))
        except (TypeError, ValueError):
            pass


def _start_watchdog_once():
    global _WATCHDOG_STARTED
    if _WATCHDOG_STARTED:
        return
    _WATCHDOG_STARTED = True

    def _loop():
        while True:
            time.sleep(30)
            try:
                idle_min = int(_IDLE_MINUTES or 0)
                if idle_min <= 0:
                    continue
                with _LOCK:
                    if _proc_running() and _LAST_USED > 0 and (time.time() - _LAST_USED) >= idle_min * 60:
                        _stop_locked()
            except Exception:
                continue

    threading.Thread(target=_loop, name="picwrite-llama-idle", daemon=True).start()


class LlamaError(Exception):
    pass


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_mmproj_file(path):
    return "mmproj" in Path(path).name.lower()


def _find_default_gguf(models_dir):
    if not models_dir:
        return ""
    p = Path(models_dir)
    if not p.is_dir():
        return ""
    ggufs = sorted(f for f in p.glob("*.gguf") if not _is_mmproj_file(f))
    return str(ggufs[0]) if ggufs else ""


def resolve_config(cfg, models_dir=None):
    raw = cfg.get("llama") if isinstance(cfg, dict) and isinstance(cfg.get("llama"), dict) else {}
    server_bin = str(raw.get("server_bin") or "").strip()
    model_path = str(raw.get("model_path") or "").strip()
    mmproj_path = str(raw.get("mmproj_path") or "").strip()
    vlm_model_path = str(raw.get("vlm_model_path") or "").strip()
    vlm_mmproj_path = str(raw.get("vlm_mmproj_path") or "").strip()
    using_default_model = not model_path
    if not model_path and models_dir:
        model_path = _find_default_gguf(models_dir)
    host = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(raw.get("port") or 8080)
    except (TypeError, ValueError):
        port = 8080
    args = str(raw.get("args") if raw.get("args") is not None else "-ngl 99 -c 16384 -fa on -ctk q8_0 -ctv q8_0 -np 1").strip()
    vlm_args = str(raw.get("vlm_args") if raw.get("vlm_args") is not None else "-ngl 99 -c 8192 -fa on -ctk q8_0 -ctv q8_0 -np 1").strip()
    auto_start = raw.get("auto_start", True) is not False
    try:
        idle_unload_minutes = max(0, int(raw.get("idle_unload_minutes", 10)))
    except (TypeError, ValueError):
        idle_unload_minutes = 10
    return {
        "server_bin": server_bin,
        "model_path": model_path,
        "mmproj_path": mmproj_path,
        "vlm_model_path": vlm_model_path,
        "vlm_mmproj_path": vlm_mmproj_path,
        "using_default_model": using_default_model,
        "host": host,
        "port": port,
        "args": args,
        "vlm_args": vlm_args,
        "auto_start": auto_start,
        "idle_unload_minutes": idle_unload_minutes,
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
    opener = _no_proxy_opener()
    url = "http://%s:%d/v1/models" % (host, int(port))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not (200 <= resp.status < 300):
                return ""
            data = json.loads(resp.read().decode("utf-8", "replace"))
            items = data.get("data") or []
            if items and isinstance(items[0], dict):
                return str(items[0].get("id") or "").strip()
    except Exception:
        return ""
    return ""


def _same_path_name(a, b):
    a_s = str(a or "").strip()
    b_s = str(b or "").strip()
    if not a_s and not b_s:
        return True
    if not a_s or not b_s:
        return False
    return Path(a_s).name.lower() == Path(b_s).name.lower() or a_s.lower() == b_s.lower()


def status(cfg, models_dir=None):
    info = resolve_config(cfg, models_dir)
    hub = _get_hub()
    if hub is not None:
        st = hub.status(_hub_root(models_dir), models_dir)
        hcfg = hub.load_config(_hub_root(models_dir))
        vlm_r = (hcfg.get("roles") or {}).get("vision_vlm") or {}
        wr_r = (hcfg.get("roles") or {}).get("picwrite_llm") or {}
        vlm_ok = bool(vlm_r.get("model_path") and Path(vlm_r["model_path"]).is_file() and vlm_r.get("mmproj_path") and Path(vlm_r["mmproj_path"]).is_file())
        return {
            **info,
            "bin_exists": st["bin_exists"],
            "model_exists": bool(wr_r.get("model_path") and Path(wr_r["model_path"]).is_file()) or bool(info["model_path"] and Path(info["model_path"]).is_file()),
            "vlm_configured": vlm_ok or bool(info["vlm_model_path"] and info["vlm_mmproj_path"]),
            "running": st["running"],
            "ready": st["ready"],
            "managed": st["managed"],
            "pid": st["pid"],
            "active_model": st["active_model"],
            "active_mmproj": st["active_mmproj"],
            "vision_active": st["vision_active"],
            "loaded_model": st["loaded_model"],
        }
    managed = _proc_running()
    alive = probe_alive(info["host"], info["port"], timeout=0.8)
    loaded_raw = probe_loaded_model(info["host"], info["port"], timeout=0.8) if alive else ""
    active_path = _META.get("model_path") if managed else ""
    active_mmproj = _META.get("mmproj_path") if managed else ""
    loaded_name = Path(active_path).name if active_path else (Path(loaded_raw).name if loaded_raw else "")
    bin_exists = bool(info["server_bin"] and Path(info["server_bin"]).is_file())
    model_exists = bool(info["model_path"] and Path(info["model_path"]).is_file())
    vlm_ready_cfg = bool(
        info["vlm_model_path"] and Path(info["vlm_model_path"]).is_file()
        and info["vlm_mmproj_path"] and Path(info["vlm_mmproj_path"]).is_file()
    ) or bool(
        info["model_path"] and Path(info["model_path"]).is_file()
        and info["mmproj_path"] and Path(info["mmproj_path"]).is_file()
    )
    return {
        **info,
        "bin_exists": bin_exists,
        "model_exists": model_exists,
        "vlm_configured": vlm_ready_cfg,
        "running": alive or managed,
        "ready": alive,
        "managed": managed,
        "pid": _PROC.pid if managed else None,
        "active_model": active_path,
        "active_mmproj": active_mmproj,
        "vision_active": bool(active_mmproj),
        "loaded_model": loaded_name,
    }


def _stop_peer_llama_if_same_port(port):
    """若已併入 novel-studio，啟動前先優雅停掉同行程的 ntrans.llama_mgr（避免 8080 埠互斥衝突）。"""
    import sys

    peer = sys.modules.get("ntrans.llama_mgr")
    if peer is None or peer is sys.modules.get(__name__):
        return False
    try:
        peer_running = getattr(peer, "_proc_running", None)
        peer_meta = getattr(peer, "_META", None) or {}
        if callable(peer_running) and peer_running():
            if not peer_meta.get("port") or int(peer_meta.get("port")) == int(port):
                peer.stop()
                return True
    except Exception:
        return False
    return False


def _find_llama_pids_on_port(port):
    """找出本機監聽指定埠且行程名稱為 llama-server 的 PID（安全防呆：絕不誤殺非 llama 程式）。"""
    pids = set()
    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["netstat", "-ano", "-p", "TCP"],
                text=True,
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=5,
            )
            needle = ":%d" % int(port)
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                    if parts[1].endswith(needle):
                        try:
                            pids.add(int(parts[4]))
                        except ValueError:
                            pass
        except Exception:
            return []
        verified = []
        for pid in pids:
            try:
                info = subprocess.check_output(
                    ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                    text=True,
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=5,
                )
                first_col = info.strip().split(",")[0].strip('"').lower()
                if "llama-server" in first_col or first_col.startswith("llama"):
                    verified.append(pid)
            except Exception:
                continue
        return verified
    return []


def _kill_orphan_llama_on_port(host, port):
    """若該埠被殘留（例如重啟後端遺留）的 llama-server 佔用，安全關閉並等待埠釋放。"""
    pids = _find_llama_pids_on_port(port)
    if not pids:
        return False
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=8,
                )
            else:
                os.kill(pid, 15)
        except Exception:
            continue
    deadline = time.time() + 6.0
    while time.time() < deadline:
        if not probe_alive(host, port, timeout=0.6):
            return True
        time.sleep(0.3)
    return not probe_alive(host, port, timeout=0.6)


def start(
    cfg,
    models_dir=None,
    *,
    model_path_override=None,
    mmproj_path_override=None,
    extra_args_override=None,
    wait_seconds=60,
):
    global _PROC, _META
    info = resolve_config(cfg, models_dir)
    target_model = str(model_path_override or "").strip() or info["model_path"]
    target_mmproj = (
        str(mmproj_path_override).strip()
        if mmproj_path_override is not None
        else info["mmproj_path"]
    )
    use_args = info["args"] if extra_args_override is None else str(extra_args_override).strip()

    with _LOCK:
        alive = probe_alive(info["host"], info["port"], timeout=1.0)
        if alive:
            loaded_raw = probe_loaded_model(info["host"], info["port"], timeout=1.0)
            active_model = _META.get("model_path") if _proc_running() else loaded_raw
            active_mmproj = _META.get("mmproj_path") if _proc_running() else ""
            same_model = _same_path_name(active_model, target_model)
            # 若需要 mmproj 但目前未載入 mmproj，必須重啟載入；若不需要 mmproj 且已載入同一模型（含一魚兩吃），可直接沿用
            mmproj_ok = (not target_mmproj) or _same_path_name(active_mmproj, target_mmproj)
            if (not target_model) or (same_model and mmproj_ok):
                touch(info["idle_unload_minutes"])
                return status(cfg, models_dir)
            if _proc_running():
                _stop_locked()
            elif _stop_peer_llama_if_same_port(info["port"]):
                pass
            elif _kill_orphan_llama_on_port(info["host"], info["port"]):
                pass
            else:
                raise LlamaError(
                    "埠 %d 已被外部程序佔用（目前載入：%s），無法自動切換為 %s，請先手動關閉外部程序"
                    % (info["port"], Path(loaded_raw).name if loaded_raw else "未知", Path(target_model).name)
                )

        if not info["server_bin"] or not Path(info["server_bin"]).is_file():
            raise LlamaError("找不到 llama-server 執行檔：請先在設定頁填入 llama-server.exe 路徑")
        if not target_model or not Path(target_model).is_file():
            raise LlamaError("找不到 .gguf 模型檔：%s" % (target_model or "（尚未指定）"))
        if target_mmproj and not Path(target_mmproj).is_file():
            raise LlamaError("找不到視覺投影檔（mmproj）：%s" % target_mmproj)

        if _proc_running():
            _stop_locked()

        cmd = [
            info["server_bin"],
            "-m", target_model,
            "--host", info["host"],
            "--port", str(info["port"]),
        ]
        if target_mmproj:
            cmd.extend(["--mmproj", target_mmproj])
        if use_args:
            cmd.extend(shlex.split(use_args, posix=(os.name != "nt")))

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
        _META = {"model_path": target_model, "mmproj_path": target_mmproj, "port": info["port"]}
        touch(info["idle_unload_minutes"])
        _start_watchdog_once()

    deadline = time.time() + float(wait_seconds)
    while time.time() < deadline:
        if not _proc_running():
            code = _PROC.returncode if _PROC else -1
            raise LlamaError("llama-server 啟動後異常結束（退出碼 %s），請檢查參數與模型（RTX 50 系列請確認使用支援 CUDA 12.8+ 或 Vulkan 的新版 llama.cpp）" % code)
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


def stop(cfg=None, models_dir=None):
    hub = _get_hub()
    if hub is not None:
        hub.stop(force_port=True)
        return
    with _LOCK:
        _stop_locked()
        if cfg is not None:
            info = resolve_config(cfg, models_dir)
            _stop_peer_llama_if_same_port(info["port"])
            if probe_alive(info["host"], info["port"], timeout=0.6):
                _kill_orphan_llama_on_port(info["host"], info["port"])


def ensure_started_for_writing(cfg, base_url, models_dir=None, *, model_path_override=None):
    info = resolve_config(cfg, models_dir)
    hub = _get_hub()
    if hub is not None:
        hcfg = hub.load_config(_hub_root(models_dir))
        hub_url = "http://%s:%d/v1" % (hcfg["host"], int(hcfg["port"]))
        if str(base_url or "").rstrip("/") != hub_url.rstrip("/"):
            return False
        if not hcfg.get("auto_start", True):
            return False
        try:
            hub.start(_hub_root(models_dir), role="picwrite_llm", model_path_override=model_path_override, models_dir=models_dir)
            return True
        except hub.LlamaHubError as err:
            raise LlamaError(str(err))
    if not info["auto_start"]:
        return False
    if str(base_url or "").rstrip("/") != info["base_url"].rstrip("/"):
        return False
    target_model = str(model_path_override or "").strip() or info["model_path"]
    if not info["server_bin"] or not target_model:
        return False
    start(cfg, models_dir, model_path_override=target_model, mmproj_path_override=info["mmproj_path"])
    touch(info["idle_unload_minutes"])
    return True


def ensure_started_for_vlm(cfg, models_dir=None):
    """啟動或切換至設定的本機 VLM（需具備 .gguf + mmproj）。回傳 base_url。"""
    hub = _get_hub()
    if hub is not None:
        try:
            st = hub.start(_hub_root(models_dir), role="vision_vlm", models_dir=models_dir)
            return st["base_url"]
        except hub.LlamaHubError as err:
            raise LlamaError(str(err))
    info = resolve_config(cfg, models_dir)
    vlm_model = info["vlm_model_path"] or info["model_path"]
    vlm_mmproj = info["vlm_mmproj_path"] or info["mmproj_path"]
    if not vlm_model or not vlm_mmproj:
        raise LlamaError("尚未設定本機 VLM 模型檔與 mmproj 檔（請至「模型與設定」下載或指定）")
    start(
        cfg,
        models_dir,
        model_path_override=vlm_model,
        mmproj_path_override=vlm_mmproj,
        extra_args_override=info["vlm_args"],
    )
    return info["base_url"]


atexit.register(stop)
