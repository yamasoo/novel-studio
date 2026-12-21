# -*- coding: utf-8 -*-
"""系統設定、執行者／金鑰、重新啟動、動作目錄、檔案系統瀏覽與示範書。"""
import json
import os
import re
import threading
import time
from fastapi import HTTPException, Request, APIRouter
from studio import actions, lang as lang_mod, native, providers, pipeline, runner as runner_mod, self_update


_APP = None


def _bind(appmod):
    global _APP
    _APP = appmod


def get_config():
    exe = runner_mod.find_claude(_APP.CONFIG.get("claude_cmd"))
    # choices：所有「執行者＋模型」的選項（前端下拉選單用；不寫回設定檔）
    return {"config": dict(_APP.CONFIG, choices=providers.choices(_APP.CONFIG.get("providers") or [])), "claude_found": exe, "version": _APP.VERSION,
            "port": int(_APP.CONFIG.get("port", 8765)), "running_port": _APP.RUNNING_PORT, "can_restart": _APP.SERVER is not None,
            "library_exists": os.path.isdir(_APP.CONFIG.get("library") or ""),
            "key_status": {p["id"]: providers.key_status(_APP.HERE, p) for p in _APP.CONFIG.get("providers") or []},
            "key_store": providers.store_name(), "secrets_pending": providers.pending_secrets(_APP.HERE),
            "suite": {
                "t2vn_url": os.environ.get("T2VN_URL", "").strip().rstrip("/"),
                "suite_url": os.environ.get("SUITE_URL", "").strip().rstrip("/"),
                "ms_url": os.environ.get("MS_URL", "").strip().rstrip("/"),
                # Manga Studio 深連結（#/open?ns=<完整路徑>）要用書的完整路徑預填匯入
                "library": str(_APP.CONFIG.get("library") or "").strip(),
            }}


async def set_config(req: Request):
    body = await req.json()
    removed_bash = False
    allow_bash = body.get("allow_bash_explicit") is True
    if "update_channel" in body:
        _APP.CONFIG["update_channel"] = self_update.normalize_channel(body.get("update_channel"))
    for k in ("library", "claude_cmd", "model", "permission_mode", "allowed_tools", "add_dirs",
              "stale_foreshadow", "stale_character", "default_provider",
              "reconcile_before_write", "goal_check_after_write", "write_points_per_call", "cards_per_call", "pipeline_severities", "pipeline_mode",
              "pipeline_profile", "pipeline_style_check", "pipeline_cold_read", "style_retry", "style_retry_chunked", "recall", "recall_paragraphs",
              "autopilot_every", "autopilot_stop_must", "autopilot_stop_style"):
        if k in body:
            if k == "allowed_tools" and not allow_bash:
                raw_tools = list(body[k] or [])
                cleaned = [t for t in raw_tools if not str(t).strip().lower().startswith("bash")]
                if len(cleaned) != len(raw_tools):
                    removed_bash = True
                _APP.CONFIG[k] = cleaned
            else:
                _APP.CONFIG[k] = body[k]
    if "pipeline_providers" in body:
        _APP.CONFIG["pipeline_providers"] = pipeline.clean_step_providers(body.get("pipeline_providers"), _APP.provider_ids())
    if "port" in body:
        try:
            port = int(body["port"])
        except (TypeError, ValueError):
            raise HTTPException(400, "連接埠要是數字")
        if not 1024 <= port <= 65535:
            raise HTTPException(400, "連接埠要在 1024～65535 之間")
        _APP.CONFIG["port"] = port
    if body.get("create_library") and _APP.CONFIG.get("library"):
        lib = _APP.CONFIG["library"]
        try:
            os.makedirs(lib, exist_ok=True)
        except OSError as e:
            raise HTTPException(400, "書庫資料夾建不起來（%s）：%s。請確認這個路徑存在、而且是工作台有權寫入的位置。"
                                % (lib, getattr(e, "strerror", None) or e))
        if not os.path.isdir(lib):
            raise HTTPException(400, "書庫路徑不是資料夾：%s" % lib)
    _APP.save_config_or_400(_APP.CONFIG)
    res = get_config()
    if removed_bash:
        res["removed_bash"] = True
    return res


async def set_providers(req: Request):
    body = await req.json()
    keep = [p for p in _APP.CONFIG.get("providers") or [] if p.get("type") == "claude_code"]
    seen = {p["id"] for p in keep}
    old_urls = {str(p.get("id")): str(p.get("base_url") or "").strip()
                for p in _APP.CONFIG.get("providers") or [] if p.get("type") != "claude_code"}
    for p in body.get("providers") or []:
        pid = str(p.get("id") or "").strip()
        if not pid or pid in seen or p.get("type") == "claude_code":
            continue
        ptype = "gemini" if (p.get("type") == "gemini" or pid == "gemini") else "openai"
        clean = {"id": pid, "type": ptype, "name": str(p.get("name") or pid),
                 "base_url": str(p.get("base_url") or "").strip(), "model": str(p.get("model") or "").strip(),
                 "key_env": str(p.get("key_env") or "").strip()}
        if pid in old_urls and old_urls[pid] != clean["base_url"]:
            raise HTTPException(400, "既有執行者「%s」的 API 端點（base_url）不可修改；要換端點請新增一個執行者，或先刪除再重建。" % clean["name"])
        if ptype == "gemini":
            clean["safety_relax"] = bool(p.get("safety_relax", True))
        for k, f, d in (("context_tokens", int, 32768), ("max_output", int, 4096), ("temperature", float, 0.8),
                        ("price_in", float, 0.0), ("price_out", float, 0.0)):
            try:
                clean[k] = f(p.get(k)) if p.get(k) not in (None, "") else d
            except (TypeError, ValueError):
                clean[k] = d
        try:
            r_ = float(p.get("cjk_token_ratio") or 0)
        except (TypeError, ValueError):
            r_ = 0
        if r_ > 0:
            clean["cjk_token_ratio"] = round(min(3.0, max(0.2, r_)), 2)   # 0／空白＝自動
        clean["json_mode"] = bool(p.get("json_mode", True))
        cm = str(p.get("context_mode") or "standard").strip()
        clean["context_mode"] = cm if cm in ("standard", "compact") else "standard"
        ex = p.get("extra") or {}
        if isinstance(ex, str):
            try:
                ex = json.loads(ex) if ex.strip() else {}
            except ValueError:
                raise HTTPException(400, "%s 的「額外參數」不是合法 JSON" % clean["name"])
        clean["extra"] = ex if isinstance(ex, dict) else {}
        r = p.get("reasoning") or {}
        clean["reasoning"] = {"adapter": r.get("adapter") if r.get("adapter") in providers.ADAPTERS else "none"}
        for st in providers.STAGES:
            v = r.get(st)
            clean["reasoning"][st] = v if v in providers.EFFORTS else providers.DEFAULT_REASONING[st]
        st_temps = p.get("stage_temperatures") or {}
        clean_st_temps = {}
        if isinstance(st_temps, dict):
            for st in providers.STAGES:
                raw_t = st_temps.get(st)
                if raw_t not in (None, ""):
                    try:
                        clean_st_temps[st] = round(min(2.0, max(0.0, float(raw_t))), 2)
                    except (TypeError, ValueError):
                        pass
        if clean_st_temps:
            clean["stage_temperatures"] = clean_st_temps
        if pid != "llamacpp":
            clean["models"] = providers.clean_models(p.get("models"), providers.STAGES, providers.EFFORTS)
        keep.append(clean)
        seen.add(pid)
    _APP.CONFIG["providers"] = keep
    for pid, key in (body.get("keys") or {}).items():
        if key is not None:
            try:
                providers.save_secret(_APP.HERE, pid, key.strip())
            except Exception as e:      # 金鑰庫不可用（憑證管理員被鎖、keyring 後端壞掉……）
                raise HTTPException(400, "金鑰存不起來（%s）：%s。可以改用環境變數 %s，或寫進 secrets.json。"
                                    % (pid, e, (providers.resolve(keep, pid) or {}).get("key_env") or "（見執行者設定）"))
    _APP.save_config_or_400(_APP.CONFIG)
    res = get_config()
    return res


def secrets_migrate():
    """把 secrets.json 的金鑰搬進系統金鑰庫（Windows 認證管理員等）。"""
    if not providers.store_name():
        raise HTTPException(400, "這台電腦沒有可用的系統金鑰庫（需要 keyring 套件），金鑰會繼續存在 secrets.json。")
    moved, left = providers.migrate_secrets(_APP.HERE)
    r = get_config()
    r["moved"], r["left"] = moved, left
    return r


def provider_models(pid: str):
    prov = _APP.get_provider(pid)
    if prov.get("type") == "claude_code":
        return {"models": ["sonnet", "opus", "haiku"]}
    try:
        return {"models": providers.list_models(_APP.HERE, prov)}
    except providers.ProviderError as e:
        raise HTTPException(400, str(e))


def provider_calibrate(pid: str):
    """llama.cpp：用 /tokenize 算出每個中文字約幾 token（不呼叫模型生成）。"""
    prov = _APP.get_provider(pid)
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "Claude Code 不需要設定")
    try:
        return {"ratio": providers.calibrate_cjk(_APP.HERE, prov)}
    except providers.ProviderError as e:
        raise HTTPException(400, str(e))


def reasoning_meta():
    return {"stages": providers.STAGES, "efforts": providers.EFFORTS, "adapters": providers.ADAPTERS}


def restart_server():
    if _APP.SERVER is None:
        raise HTTPException(400, "這個執行方式無法自動重新啟動，請手動關閉後再開。")
    running = [j for j in _APP.RUNNER.jobs.values() if j.status == "running"]
    if running:
        raise HTTPException(409, "還有 %d 個任務在執行（%s），請等它結束或先停止。" % (
            len(running), "、".join(j.title for j in running[:3])))
    _APP.request_restart()

    def stop():
        time.sleep(0.4)
        _APP.SERVER.should_exit = True
        time.sleep(6)
        _APP.SERVER.force_exit = True   # 有連線遲遲不關時強制結束
    threading.Thread(target=stop, daemon=True).start()
    host = _APP.CONFIG.get("host", "127.0.0.1")
    port = int(_APP.CONFIG.get("port", 8765))
    return {"ok": True, "url": "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "") else host, port)}


def check_update(channel: str = "", force: int = 0):
    ch = self_update.normalize_channel(channel or _APP.CONFIG.get("update_channel", "stable"))
    return self_update.check_update(_APP.HERE, channel=ch, force=bool(force))


def update_log():
    return {"log": self_update.read_update_log_tail(_APP.HERE)}


def _active_pipeline_count():
    pipes = getattr(_APP, "PIPES", None)
    if pipes is None:
        return 0
    items = getattr(pipes, "pipes", None)
    if isinstance(items, dict):
        return sum(1 for p in items.values() if getattr(p, "active", False) or getattr(p, "running", False))
    return 0


async def start_update(req: Request):
    if _APP.SERVER is None:
        raise HTTPException(400, "這個執行方式無法自動更新，請改用 start.bat／start.sh 啟動，或手動執行 git pull。")
    running = [j for j in _APP.RUNNER.jobs.values() if j.status == "running"]
    if running:
        raise HTTPException(409, "還有 %d 個任務在執行（%s），請等它結束或先停止再更新。" % (
            len(running), "、".join(j.title for j in running[:3])))
    if _active_pipeline_count() > 0:
        raise HTTPException(409, "目前有整章自動流程在執行中，請等它結束或先停止再更新。")
    try:
        body = await req.json()
    except Exception:
        body = {}
    ch = self_update.normalize_channel((body or {}).get("channel") or _APP.CONFIG.get("update_channel", "stable"))
    git_mode = self_update.is_git_repo(_APP.HERE)
    if git_mode:
        dirty = self_update.git_dirty_files(_APP.HERE)
        if dirty:
            raise HTTPException(409, "工作區有 %d 個未提交的修改（例如：%s），已中止更新以避免覆蓋本地檔案。請先提交或暫存後再試。" % (
                len(dirty), "、".join(dirty[:3])))
    mode = "git" if git_mode else "zip"
    self_update.write_update_request(_APP.HERE, channel=ch if git_mode else "stable", mode=mode)
    _APP.request_update()

    def stop():
        time.sleep(0.5)
        _APP.SERVER.should_exit = True
        time.sleep(6)
        _APP.SERVER.force_exit = True
    threading.Thread(target=stop, daemon=True).start()
    return {"ok": True, "mode": mode, "channel": ch if git_mode else "stable", "from_version": _APP.VERSION}


def get_actions():
    cat = actions.catalog()
    for a in cat:
        a["native"] = a["id"] in native.NATIVE_ACTIONS
    return cat


def _fs_roots():
    home = os.path.expanduser("~")
    roots = [("使用者資料夾", home)]
    for name, sub in (("文件", "Documents"), ("桌面", "Desktop"), ("下載", "Downloads")):
        p = os.path.join(home, sub)
        if os.path.isdir(p):
            roots.append((name, p))
    roots.append(("工作台資料夾", _APP.HERE))
    if os.name == "nt":
        import string
        for L in string.ascii_uppercase:
            d = L + ":\\"
            if os.path.exists(d):
                roots.append((L + ":", d))
    else:
        roots.append(("/", "/"))
    return [{"name": n, "path": p} for n, p in roots]


def fs_list(path: str = "", mode: str = "dir", exts: str = ""):
    want = [e.lower() if e.startswith(".") else "." + e.lower() for e in exts.split(",") if e.strip()]
    out = {"roots": _fs_roots(), "path": "", "parent": None, "dirs": [], "files": []}
    if not path:
        return out
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
    # 檔案就看它所在的資料夾；不存在的路徑往上找到第一個存在的資料夾
    while p and not os.path.isdir(p):
        up = os.path.dirname(p)
        if up == p:
            return out
        p = up
    if not p:
        return out
    try:
        names = os.listdir(p)
    except OSError as e:
        raise HTTPException(400, "無法讀取這個資料夾：%s" % e)
    for n in sorted(names, key=str.lower):
        if n.startswith((".", "$")) or n in ("__pycache__", "System Volume Information"):
            continue
        full = os.path.join(p, n)
        if os.path.isdir(full):
            out["dirs"].append(n)
        elif mode == "file" and (not want or os.path.splitext(n)[1].lower() in want):
            out["files"].append(n)
    parent = os.path.dirname(p)
    out.update(path=p, parent=parent if parent and parent != p else None, sep=os.sep)
    return out


async def fs_mkdir(req: Request):
    body = await req.json()
    base = os.path.abspath(os.path.expanduser(body.get("path") or ""))
    name = (body.get("name") or "").strip()
    if not os.path.isdir(base) or not name or re.search(r'[\\/:*?"<>|]', name):
        raise HTTPException(400, "資料夾名稱不合法")
    d = os.path.join(base, name)
    os.makedirs(d, exist_ok=True)
    return {"path": d}


DEMO_BOOKS = {
    "zh-TW": ("退婚之後", "退婚之後（示範）"),
    "en": ("en_TheLanternRoad", "The Lantern Road (Demo)"),
    "ja": ("ja_辺境の薬師と竜の約束", "辺境の薬師と竜の約束（サンプル）"),
}


async def add_demo(req: Request):
    import shutil
    try:
        body = await req.json()
    except Exception:
        body = {}          # 舊版前端不送內容：維持繁中示範書
    lang = lang_mod.normalize((body or {}).get("lang"))
    lib = _APP.CONFIG.get("library")
    if not lib:
        raise HTTPException(400, "請先設定書庫資料夾")
    try:
        os.makedirs(lib, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, "書庫資料夾建不起來（%s）：%s。請確認這個路徑存在、而且工作台有寫入權限。"
                            % (lib, e.strerror or e))
    src_name, dst_name = DEMO_BOOKS[lang]
    src = os.path.join(_APP.HERE, "demo", src_name)
    dst = os.path.join(lib, dst_name)
    if os.path.exists(dst):
        raise HTTPException(400, "示範書已經在書架上了")
    try:
        shutil.copytree(src, dst)
    except OSError as e:
        # 複製到一半失敗就清掉，避免書架上留下半本書
        shutil.rmtree(dst, ignore_errors=True)
        raise HTTPException(400, "示範書複製失敗（%s → %s）：%s。常見原因是書庫資料夾的寫入權限。"
                            % (src, dst, e.strerror or e))
    return {"id": os.path.basename(dst)}


def build_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/config")(get_config)
    router.post("/api/config")(set_config)
    router.post("/api/providers")(set_providers)
    router.post("/api/secrets/migrate")(secrets_migrate)
    router.post("/api/providers/{pid}/models")(provider_models)
    router.post("/api/providers/{pid}/calibrate")(provider_calibrate)
    router.get("/api/reasoning")(reasoning_meta)
    return router


def build_restart_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/restart")(restart_server)
    router.get("/api/system/check-update")(check_update)
    router.get("/api/system/update-log")(update_log)
    router.post("/api/system/update")(start_update)
    return router


def build_actions_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/actions")(get_actions)
    return router


def build_fs_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.get("/api/fs/list")(fs_list)
    router.post("/api/fs/mkdir")(fs_mkdir)
    return router


def build_demo_router(appmod):
    _bind(appmod)
    router = APIRouter()
    router.post("/api/demo")(add_demo)
    return router
