# -*- coding: utf-8 -*-
"""
小說工作台 Novel Studio
本機網頁介面：管理小說專案，並透過 Claude Code 呼叫 novel-* skills。

啟動：python app.py   （或雙擊 start.bat）
預設網址：http://127.0.0.1:8765
"""
import asyncio
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import webbrowser

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from urllib.parse import quote
from fastapi.staticfiles import StaticFiles
import uvicorn
from studio import fmkeys, layout
from studio import migrate
from studio import ids
from studio import tables

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from studio import actions, backups, bible_index, cards, comfy, context, contract, drift, export, fidelity, fingerprint, forge, goals, illust, importer, jsonkeys, kb, lang as lang_mod, native, native_files, project, promote, prompts, providers, pipeline, reader_ledger, recovery, relations, reverse, revision, runner as runner_mod, sdna, search, setup_flow, shared, spawn, spinoff, style_design, textguard, tracking, upcheck, upstream, visual_card, volume, wb_check, webdav as webdav_mod  # noqa: E402
# vendor/fekit/py 不是 site-packages，先加進 sys.path；要在 from fekit 之前
sys.path.insert(0, os.path.join(HERE, "vendor", "fekit", "py"))
from fekit import install as fekit_install  # noqa: E402
import ns_jobs  # noqa: E402  舊任務事件 → fekit 任務增量的轉接層（repo 根）

VERSION = "3.3.0"
PLUGIN_DIR = os.path.join(HERE, "plugin")
CONFIG_PATH = os.path.join(HERE, "config.json")
DEFAULT_CONFIG = {
    # 書庫：第一次使用時由使用者在書架頁選擇（不自動用任何既有資料夾）
    "library": "",
    "claude_cmd": "",
    "model": "",
    "permission_mode": "default",
    "allowed_tools": ["Skill"],
    # 額外允許 Claude Code 讀取的資料夾（內建 skills 會自動加入，不用填）
    "add_dirs": [],
    "providers": providers.DEFAULT_PROVIDERS,
    "default_provider": "claude_code",
    "reconcile_before_write": True,     # 非 Claude 模型寫稿前先做定稿對帳
    "goal_check_after_write": True,     # 非 Claude 模型寫完候選稿後自動核對章綱
    "write_points_per_call": 0,         # 產候選稿時每次呼叫寫幾個情節點（0＝一次寫整章；1/2/4/8＝分段接力寫完再組合）
    "cards_per_call": 0,                # 排章綱時每批最多排幾章（0＝依最大輸出自動分批；2/3/4/6/8＝指定每批章數）
    "pipeline_severities": ["必須修", "建議修"],   # 整章自動流程：自動勾選哪些等級的審查意見
    "pipeline_mode": "stop",            # 整章自動流程：stop＝每章定稿後停下來；continue＝連續寫到最後一章
    "pipeline_profile": "full",         # 整章自動流程：full＝完整精修；fast＝精簡快速（3～4 次 LLM，本機推薦）
    "pipeline_style_check": True,       # 整章自動流程：跑不跑「文風檢查」（本機計算，不花錢）
    "style_retry": True,                # 寫稿／去 AI 味後，文風偏離太多就帶數字重寫一次
    "style_retry_chunked": False,       # 分段寫作（points_per_call > 0）時是否仍執行單次整章文風重寫
    "recall": True,                     # 檢索式記憶：把作者寫過的相似段落注入寫稿上下文
    "recall_paragraphs": 6,             # 檢索注入幾個段落
    "autopilot_every": 0,               # 自動駕駛：每幾章停下來檢查一次（0＝不檢查）
    "autopilot_stop_must": 1,           # 檢查點：累計幾個「必須修」就停
    "autopilot_stop_style": 2.4,        # 檢查點：文風偏離幾倍就停（閘門 1.2 的兩倍）
    "pipeline_providers": {},           # 整章自動流程：各步驟的執行者（空白＝跟流程的執行者）；面板按鈕也預設帶入
    "stale_foreshadow": project.STALE_FORESHADOW_CHAPTERS,
    "stale_character": 15,
    "host": "127.0.0.1",
    "port": 8765,
    "allowed_hosts": [],                 # 僅允許本機 loopback 連線（5-1A）
}

_cfg_lock = threading.Lock()


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _safe_host(host):
    """5-1A：嚴守本機定位，禁止綁定 0.0.0.0 或非 loopback 位址。"""
    h = str(host or "").strip()
    return h if h in _LOOPBACK_HOSTS else "127.0.0.1"


def _safe_int(val, default=0):
    try:
        return int(val)
    except (TypeError, ValueError, OverflowError):
        return default


def _migrate_config_security(cfg):
    """一次性安全遷移（P1-C）：收緊舊版 config.json 預設的 acceptEdits／Bash 授權與舊伏筆門檻 10。"""
    if _safe_int(cfg.get("security_migration_v"), 0) >= 1:
        return False
    if cfg.get("permission_mode") == "acceptEdits":
        cfg["permission_mode"] = "default"
    tools = list(cfg.get("allowed_tools") or [])
    cleaned = [t for t in tools if not str(t).strip().lower().startswith("bash")]
    if cleaned != tools:
        cfg["allowed_tools"] = cleaned or ["Skill"]
    if _safe_int(cfg.get("stale_foreshadow"), 0) == 10:
        cfg["stale_foreshadow"] = project.STALE_FORESHADOW_CHAPTERS
    cfg["security_migration_v"] = 1
    return True


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    loaded_from_disk = False
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f))
            loaded_from_disk = True
        except Exception:
            pass
    migrated = _migrate_config_security(cfg)
    cfg["host"] = _safe_host(cfg.get("host"))
    cfg["allowed_hosts"] = []
    # 舊版設定：移除指向 ~/.claude/skills 的額外資料夾（skills 已內建在工作台）
    cfg["add_dirs"] = [d for d in cfg.get("add_dirs") or [] if not os.path.normpath(d).endswith(os.path.join(".claude", "skills"))]
    for p in cfg.get("providers") or []:
        # 舊版預設 8192 對推理模型太小（思考過程也算輸出）
        if p.get("id") == "deepseek" and int(p.get("max_output") or 0) == 8192:
            p["max_output"] = 32768
        if p.get("type") in ("openai", "gemini") and not p.get("reasoning"):
            ad = "gemini_thinking" if p.get("type") == "gemini" else ("deepseek" if p.get("id") == "deepseek" else "none")
            p["reasoning"] = dict(providers.DEFAULT_REASONING, adapter=ad)
    have = {p.get("id") for p in cfg.get("providers") or []}
    cfg["providers"] = list(cfg.get("providers") or []) + [dict(p) for p in providers.DEFAULT_PROVIDERS if p["id"] not in have]
    if not (cfg.get("library") or "").strip():
        env_lib = os.environ.get("T2X_LIBRARY_DIR", "").strip()
        if env_lib:
            cfg["library"] = env_lib
    if loaded_from_disk and migrated:
        try:
            save_config(cfg)
        except OSError:
            pass
    return cfg


def save_config(cfg):
    """寫設定檔：先寫 .tmp 再換掉，避免寫到一半斷電／被同步程式鎖住時留下半個 JSON。"""
    with _cfg_lock:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_PATH)


def save_config_or_400(cfg):
    """存設定；失敗時回 400 加原因（而不是讓它變成 HTTP 500 的一頁 traceback）。"""
    try:
        save_config(cfg)
    except OSError as e:
        raise HTTPException(400, "設定存不起來（%s）：%s。請確認工作台資料夾可以寫入。"
                            % (CONFIG_PATH, getattr(e, "strerror", None) or e))


CONFIG = load_config()
# 檢查工具（內建 novel-deslop skill 的 check_text.py）
_spec = importlib.util.spec_from_file_location(
    "check_text", os.path.join(PLUGIN_DIR, "skills", "novel-deslop", "scripts", "check_text.py"))
check_text = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_text)
check_text = textguard.wrap(check_text)   # 英文、日文正文改用 plugin-en／plugin-ja 的檢查；繁中正文行為不變

RUNNER = runner_mod.Runner(lambda: CONFIG, HERE, PLUGIN_DIR, check_text)
PIPES = pipeline.Manager()
CLAUDE_SPECIAL = {}   # 動作 → 建立 Claude Code 特殊任務的函式（各函式定義後登記）


def get_provider(pid=None):
    """pid 可以是「執行者」或「執行者/模型」（例如 deepseek/deepseek-v4-pro）。"""
    pid = pid or CONFIG.get("default_provider") or "claude_code"
    p = providers.resolve(CONFIG.get("providers") or [], pid)
    if p:
        return p
    base = pid.partition("/")[0]
    if base != pid and providers.resolve(CONFIG.get("providers") or [], base):
        raise HTTPException(400, "執行者「%s」的模型清單裡沒有「%s」（可能已經從設定刪掉），請重新選擇。" % (base, pid.partition("/")[2]))
    raise HTTPException(400, "找不到執行者：%s" % pid)


def provider_ids():
    return {c["id"] for c in providers.choices(CONFIG.get("providers") or [])}

app = FastAPI(title="小說工作台")

# ---------------------------------------------------------------------------
# 變更端點的守門（報告 S2）：改由 fekit 的 LocalGuard 負責
# 所有請求驗 Host（擋 DNS rebinding），變更方法再加驗 Sec-Fetch-Site／Origin／X-FE-Token。
# 實作在 vendor/fekit/py/fekit/guard.py，於下面的 fekit_install() 時裝上。
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# 共用
# ---------------------------------------------------------------------------
def book_dir(book_id, allow_old=False):
    lib = CONFIG.get("library")
    if not lib or not os.path.isdir(lib):
        raise HTTPException(400, "書庫資料夾不存在，請先在設定中指定。")
    d = os.path.normpath(os.path.join(lib, book_id))
    if os.path.dirname(d) != os.path.normpath(lib) or not os.path.isdir(d):
        raise HTTPException(404, "找不到這本書")
    if not allow_old and migrate.needs_migration(d):
        raise HTTPException(409, "「%s」是舊格式的書，要先轉換成新格式才能開啟。請回書架按「轉換」。" % book_id)
    return d


def wrap(fn):
    try:
        return fn()
    except project.ProjectError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        # 最常見的原因：用「放在工作區裡的 .venv」啟動，那個 python 寫不進書庫外的資料夾。
        # 直接給能動的解法，不要把 traceback 丟給作者。
        raise HTTPException(400, "沒有權限寫入這個檔案：%s\n\n"
                                 "如果是「用專案裡的 .venv 啟動、書庫在專案外」的情況，這個 python 會被限制在專案資料夾裡。"
                                 "請改用外部虛擬環境啟動：\n"
                                 "  set NS_VENV=C:\\Users\\你\\venvs\\novel-studio\n"
                                 "  start.bat\n"
                                 "（目前用的 python：%s）" % (getattr(e, "filename", "?"), sys.executable))


# 審查與修訂只處理書裡的這幾種稿子（報告 S1：不要把用戶端送來的路徑直接拼成檔案路徑）
REVIEWABLE_DIRS = (layout.MANUSCRIPT, layout.CANDIDATES, layout.BIBLE)


def book_path(d, rel, must_exist=True):
    """用戶端送來的相對路徑 → 驗證過的書內相對路徑（限 正文／候選／設定）。"""
    if not isinstance(rel, str) or not rel.strip():
        raise HTTPException(400, "缺少要處理的檔案路徑")
    full = wrap(lambda: project.safe_path(d, rel.strip()))
    rel_norm = project.rel_of(d, full)
    if rel_norm.split("/")[0] not in REVIEWABLE_DIRS:
        raise HTTPException(400, "只能指定 %s 底下的檔案：%s" % ("、".join(x + "/" for x in REVIEWABLE_DIRS), rel))
    if must_exist and not os.path.isfile(full):
        raise HTTPException(404, "找不到檔案：%s" % rel)
    return rel_norm


@app.exception_handler(HTTPException)
async def http_err(request, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unhandled(request, exc):
    """沒預期的例外：後端視窗印完整堆疊，前端拿到一句人話（而不是只有「HTTP 500」）。"""
    traceback.print_exc()
    print("↑ 上面是 %s %s 的完整堆疊" % (request.method, request.url.path), flush=True)
    # Python 3.11+ 會把同步端點的例外包成 ExceptionGroup，訊息要先剝到真正那一層才有用
    root, hops = exc, 0
    while hasattr(root, "exceptions") and getattr(root, "exceptions", None) and hops < 5:
        root, hops = root.exceptions[0], hops + 1
    return JSONResponse({"error": "工作台內部錯誤（%s：%s）。完整堆疊在後端視窗，請把它貼給開發者。"
                                 % (type(root).__name__, str(root)[:200])}, status_code=500)


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
@app.get("/api/config")
def get_config():
    exe = runner_mod.find_claude(CONFIG.get("claude_cmd"))
    # choices：所有「執行者＋模型」的選項（前端下拉選單用；不寫回設定檔）
    return {"config": dict(CONFIG, choices=providers.choices(CONFIG.get("providers") or [])), "claude_found": exe, "version": VERSION,
            "port": int(CONFIG.get("port", 8765)), "running_port": RUNNING_PORT, "can_restart": SERVER is not None,
            "library_exists": os.path.isdir(CONFIG.get("library") or ""),
            "key_status": {p["id"]: providers.key_status(HERE, p) for p in CONFIG.get("providers") or []},
            "key_store": providers.store_name(), "secrets_pending": providers.pending_secrets(HERE),
            "suite": {
                "t2vn_url": os.environ.get("T2VN_URL", "").strip().rstrip("/"),
                "suite_url": os.environ.get("SUITE_URL", "").strip().rstrip("/"),
                "ms_url": os.environ.get("MS_URL", "").strip().rstrip("/"),
                # Manga Studio 深連結（#/open?ns=<完整路徑>）要用書的完整路徑預填匯入
                "library": str(CONFIG.get("library") or "").strip(),
            }}


@app.post("/api/config")
async def set_config(req: Request):
    body = await req.json()
    removed_bash = False
    allow_bash = body.get("allow_bash_explicit") is True
    for k in ("library", "claude_cmd", "model", "permission_mode", "allowed_tools", "add_dirs",
              "stale_foreshadow", "stale_character", "default_provider",
              "reconcile_before_write", "goal_check_after_write", "write_points_per_call", "cards_per_call", "pipeline_severities", "pipeline_mode",
              "pipeline_profile", "pipeline_style_check", "style_retry", "style_retry_chunked", "recall", "recall_paragraphs",
              "autopilot_every", "autopilot_stop_must", "autopilot_stop_style"):
        if k in body:
            if k == "allowed_tools" and not allow_bash:
                raw_tools = list(body[k] or [])
                cleaned = [t for t in raw_tools if not str(t).strip().lower().startswith("bash")]
                if len(cleaned) != len(raw_tools):
                    removed_bash = True
                CONFIG[k] = cleaned
            else:
                CONFIG[k] = body[k]
    if "pipeline_providers" in body:
        CONFIG["pipeline_providers"] = pipeline.clean_step_providers(body.get("pipeline_providers"), provider_ids())
    if "port" in body:
        try:
            port = int(body["port"])
        except (TypeError, ValueError):
            raise HTTPException(400, "連接埠要是數字")
        if not 1024 <= port <= 65535:
            raise HTTPException(400, "連接埠要在 1024～65535 之間")
        CONFIG["port"] = port
    if body.get("create_library") and CONFIG.get("library"):
        lib = CONFIG["library"]
        try:
            os.makedirs(lib, exist_ok=True)
        except OSError as e:
            raise HTTPException(400, "書庫資料夾建不起來（%s）：%s。請確認這個路徑存在、而且是工作台有權寫入的位置。"
                                % (lib, getattr(e, "strerror", None) or e))
        if not os.path.isdir(lib):
            raise HTTPException(400, "書庫路徑不是資料夾：%s" % lib)
    save_config_or_400(CONFIG)
    res = get_config()
    if removed_bash:
        res["removed_bash"] = True
    return res


@app.post("/api/providers")
async def set_providers(req: Request):
    body = await req.json()
    keep = [p for p in CONFIG.get("providers") or [] if p.get("type") == "claude_code"]
    seen = {p["id"] for p in keep}
    for p in body.get("providers") or []:
        pid = str(p.get("id") or "").strip()
        if not pid or pid in seen or p.get("type") == "claude_code":
            continue
        ptype = "gemini" if (p.get("type") == "gemini" or pid == "gemini") else "openai"
        clean = {"id": pid, "type": ptype, "name": str(p.get("name") or pid),
                 "base_url": str(p.get("base_url") or "").strip(), "model": str(p.get("model") or "").strip(),
                 "key_env": str(p.get("key_env") or "").strip()}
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
    CONFIG["providers"] = keep
    for pid, key in (body.get("keys") or {}).items():
        if key is not None:
            try:
                providers.save_secret(HERE, pid, key.strip())
            except Exception as e:      # 金鑰庫不可用（憑證管理員被鎖、keyring 後端壞掉……）
                raise HTTPException(400, "金鑰存不起來（%s）：%s。可以改用環境變數 %s，或寫進 secrets.json。"
                                    % (pid, e, (providers.resolve(keep, pid) or {}).get("key_env") or "（見執行者設定）"))
    save_config_or_400(CONFIG)
    res = get_config()
    if removed_bash:
        res["removed_bash"] = True
    return res


@app.post("/api/secrets/migrate")
def secrets_migrate():
    """把 secrets.json 的金鑰搬進系統金鑰庫（Windows 認證管理員等）。"""
    if not providers.store_name():
        raise HTTPException(400, "這台電腦沒有可用的系統金鑰庫（需要 keyring 套件），金鑰會繼續存在 secrets.json。")
    moved, left = providers.migrate_secrets(HERE)
    r = get_config()
    r["moved"], r["left"] = moved, left
    return r


@app.post("/api/providers/{pid}/models")
def provider_models(pid: str):
    prov = get_provider(pid)
    if prov.get("type") == "claude_code":
        return {"models": ["sonnet", "opus", "haiku"]}
    try:
        return {"models": providers.list_models(HERE, prov)}
    except providers.ProviderError as e:
        raise HTTPException(400, str(e))


@app.post("/api/providers/{pid}/calibrate")
def provider_calibrate(pid: str):
    """llama.cpp：用 /tokenize 算出每個中文字約幾 token（不呼叫模型生成）。"""
    prov = get_provider(pid)
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "Claude Code 不需要設定")
    try:
        return {"ratio": providers.calibrate_cjk(HERE, prov)}
    except providers.ProviderError as e:
        raise HTTPException(400, str(e))


@app.get("/api/reasoning")
def reasoning_meta():
    return {"stages": providers.STAGES, "efforts": providers.EFFORTS, "adapters": providers.ADAPTERS}


@app.get("/api/books/{book_id}/goals/{no}")
def goal_result(book_id: str, no: int):
    d = book_dir(book_id)
    _, card = context.card_text(d, no)
    return {"goals": goals.freeze_goals(card), "result": goals.load(d, no)}


def claude_goal_job(book_id, d, prov, params):
    """用 Claude Code 核對章綱：Claude 只讀檔並回傳 JSON，驗證與存檔由工作台做。"""
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    no = int(params.get("chapter"))
    _, card = context.card_text(d, no)
    gl = goals.freeze_goals(card)
    rel = context.chapter_text(d, no, (layout.CANDIDATES,))[0] if params.get("candidate") else goals.target(d, no, True)[0]
    if not gl or not rel:
        raise HTTPException(400, "第%d章沒有章綱情節點或沒有正文，無法核對。" % no)
    prompt = (goals.build_prompt(no, gl, prompts.t(lang, "claude_read_only", rel=rel)) +
              "\n" + prompts.t(lang, "json_last_only"))
    job = runner_mod.Job(book_id, d, "核對第%d章章綱" % no, prompt, provider=prov,
                         meta={"action": "goal_check", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的核對結果：%s" % e)
        text = project.read_text(os.path.join(d, rel))
        items = goals.verify(gl, data, text)
        goals.save(d, no, rel, text, items, prov.get("id"))
        j.result = goals.report_md(no, items)
        j.emit("result", text=j.result)
    job.after = after
    return job


@app.get("/api/books/{book_id}/review/{no}")
def review_result(book_id: str, no: int):
    return {"review": revision.load_review(book_dir(book_id), no)}


@app.get("/api/books/{book_id}/revision/{no}")
def revision_result(book_id: str, no: int):
    rec = revision.load_revision(book_dir(book_id), no)
    if rec:
        rec.pop("base_text", None)
        rec.pop("new_text", None)
    return {"revision": rec}


@app.post("/api/books/{book_id}/revision/{no}/apply")
async def revision_apply(book_id: str, no: int, req: Request):
    d = book_dir(book_id)
    _guard_pipeline(book_id)
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請稍後再套用。")
    body = await req.json()
    return wrap(lambda: revision.apply_revision(d, no, body.get("choices") or {}, check_text))


@app.post("/api/books/{book_id}/revision/{no}/discard")
def revision_discard(book_id: str, no: int):
    revision.discard_revision(book_dir(book_id), no)
    return {"ok": True}


@app.get("/api/books/{book_id}/recoveries")
def recoveries(book_id: str):
    return recovery.list_all(book_dir(book_id))


@app.get("/api/books/{book_id}/recoveries/{rid}")
def recovery_get(book_id: str, rid: str):
    return wrap(lambda: recovery.load(book_dir(book_id), rid))


@app.post("/api/books/{book_id}/recoveries/{rid}/discard")
def recovery_discard(book_id: str, rid: str):
    wrap(lambda: recovery.discard(book_dir(book_id), rid))
    return {"ok": True}


@app.post("/api/books/{book_id}/recoveries/{rid}/candidate")
def recovery_to_candidate(book_id: str, rid: str):
    """直接把恢復稿存成候選稿（不續寫）。"""
    d = book_dir(book_id)
    rec = wrap(lambda: recovery.load(d, rid))
    if not rec.get("chapter"):
        raise HTTPException(400, "這份恢復稿不屬於任何章節")
    no = int(rec["chapter"])
    title, text, _ = native._split_output(rec["text"], no, native._card_title(d, no))
    cand = layout.path(d, layout.CANDIDATES)
    os.makedirs(cand, exist_ok=True)
    old = project._scan_dir(cand).get(no)
    if old:
        native.tracking.backup(d, os.path.join(cand, old), layout.CANDIDATES)
        os.remove(os.path.join(cand, old))
    name = layout.chapter_md(no)            # 章名在正文的一級標題裡（_split_output 保證有）
    fixed, _ = check_text.fix_punct(text)
    project.write_atomic(os.path.join(cand, name), fixed)
    recovery.discard(d, rid)
    return {"path": layout.CANDIDATES + "/" + name, "chapter": no}


def claude_review_job(book_id, d, prov, params):
    prompts.set_lang(lang_mod.book_lang(d))     # 請求執行緒：後面組提示詞與檢查都要用這本書的語言
    no = int(params.get("chapter"))
    if params.get("path"):
        rel = book_path(d, params.get("path"))          # 用戶端指定稿子：一律驗證在 正文／候選／設定 底下
    else:
        rel = context.chapter_text(d, no, (layout.CANDIDATES,))[0] if params.get("candidate") else goals.target(d, no, True)[0]
    if not rel:
        raise HTTPException(400, "第%d章沒有可以審查的稿子" % no)
    lang = lang_mod.book_lang(d)
    note = (params.get("note") or "").strip()
    prompt = prompts.t(lang, "claude_review_at", n=no, rel=rel,
                       note=(prompts.pack(lang)["author_req"] + note) if note else "")
    prompt += "\n" + revision.review_schema() + "\n" + prompts.t(lang, "json_last_only")
    job = runner_mod.Job(book_id, d, "審查第%d章" % no, prompt, provider=prov, meta={"action": "review_notes", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的審查結果：%s" % e)
        text = project.read_text(os.path.join(d, rel))
        rv = revision.merge_local_checks(revision.normalize_review(data, text), d, rel, check_text)
        rec = revision.save_review(d, no, rel, text, rv, prov.get("id"))
        j.result = revision.review_md(no, rec)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_revise_job(book_id, d, prov, params):
    prompts.set_lang(lang_mod.book_lang(d))     # 同上：修訂稿的提示詞與檢查都依這本書的語言
    no = int(params.get("chapter"))
    rv = revision.load_review(d, no)
    notes = revision.notes_text(rv, params.get("ids") or [], params.get("extra") or "")
    if not notes:
        raise HTTPException(400, "請至少勾選一條審查意見，或寫下你自己的修改意見。")
    rel = (rv or {}).get("path")
    rel = book_path(d, rel) if rel else goals.target(d, no, True)[0]
    if not rel:
        raise HTTPException(400, "第%d章沒有可以修訂的稿子" % no)
    draft = layout.revision_draft(no)
    prompt = prompts.t(lang_mod.book_lang(d), "claude_revise_at", n=no, rel=rel, notes=notes, draft=draft)
    job = runner_mod.Job(book_id, d, "修訂第%d章" % no, prompt, provider=prov, meta={"action": "revise_notes", "params": params})
    base_text = project.read_text(os.path.join(d, rel))

    def after(j):
        p = os.path.join(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產生修訂稿（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        title = native._split_output(new_text, no, native._card_title(d, no))[0]
        revision.save_revision(d, no, rel, base_text, title, new_text, notes, j.result, prov.get("id"))
        n = sum(1 for b in revision.diff_blocks(base_text, new_text) if b["type"] == "change")
        j.result = "**第%d章修訂好了**：共 %d 處段落變更，原稿沒有被改動。請到章節頁逐段確認。\n\n%s" % (no, n, j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_recover_job(book_id, d, prov, params):
    rec = wrap(lambda: recovery.load(d, params.get("id")))
    if not rec.get("chapter"):
        raise HTTPException(400, "這份恢復稿不屬於任何章節")
    no = int(rec["chapter"])
    lang = lang_mod.book_lang(d)
    prompt = prompts.t(lang, "recover_continue", n=no, rid=rec["id"], ch=layout.chapter_stem(no), rule=actions.candidate_rule(lang))
    job = runner_mod.Job(book_id, d, "續寫第%d章" % no, prompt, provider=prov, meta={"action": "recover_continue", "params": params})
    job.after = lambda j: recovery.discard(d, rec["id"]) if project._scan_dir(layout.path(d, layout.CANDIDATES)).get(no) else None
    return job


@app.get("/api/books/{book_id}/export")
def export_meta(book_id: str):
    return export.meta(book_dir(book_id))


@app.post("/api/books/{book_id}/export")
async def export_run(book_id: str, req: Request):
    d = book_dir(book_id)
    opts = await req.json()
    return wrap(lambda: export.export(d, opts))


@app.get("/api/books/{book_id}/exports/{name}")
def export_download(book_id: str, name: str):
    p = wrap(lambda: export.export_path(book_dir(book_id), name))
    mt = "application/epub+zip" if name.endswith(".epub") else "text/plain; charset=utf-8"
    return FileResponse(p, media_type=mt,
                        headers={"Content-Disposition": "attachment; filename=\"novel%s\"; filename*=UTF-8''%s"
                                 % (os.path.splitext(name)[1], quote(name))})


@app.delete("/api/books/{book_id}/exports/{name}")
def export_delete(book_id: str, name: str):
    wrap(lambda: export.delete_export(book_dir(book_id), name))
    return {"ok": True}


@app.get("/api/webdav")
def webdav_get():
    return webdav_mod.public_cfg(HERE, CONFIG)


@app.post("/api/webdav")
async def webdav_save(req: Request):
    body = await req.json()
    wd = webdav_mod.normalize_cfg(body)
    CONFIG["webdav"] = wd
    save_config_or_400(CONFIG)
    if body.get("clear_password"):
        webdav_mod.save_password(HERE, "")
    elif str(body.get("password") or "").strip():
        webdav_mod.save_password(HERE, str(body.get("password")).strip())
    return webdav_mod.public_cfg(HERE, CONFIG)


@app.post("/api/webdav/test")
async def webdav_test(req: Request):
    body = await req.json()
    wd = webdav_mod.normalize_cfg({**webdav_mod.normalize_cfg(CONFIG.get("webdav")), **(body or {})})
    pw = str((body or {}).get("password") or "").strip() or webdav_mod.get_password(HERE)
    try:
        return webdav_mod.test_connection(wd["url"], wd["username"], pw, folder=wd["folder"])
    except webdav_mod.WebDAVError as e:
        raise HTTPException(400, str(e))


@app.post("/api/books/{book_id}/export/webdav")
async def export_webdav_push(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    existing_file = str((body or {}).get("file") or "").strip()
    if existing_file:
        exp_res = {"file": existing_file}
        title = str((body or {}).get("title") or "").strip()
    else:
        exp_res = wrap(lambda: export.export(d, body or {}))
        title = str((body or {}).get("title") or "").strip()
    try:
        wd_res = webdav_mod.push_export(HERE, CONFIG, d, exp_res, title=title)
    except webdav_mod.WebDAVError as e:
        raise HTTPException(400, str(e))
    return {**exp_res, "webdav": wd_res}


# ---------------------------------------------------------------------------
# 重新啟動
# ---------------------------------------------------------------------------
SERVER = None          # 由 serve() 設定的 uvicorn.Server
RUNNING_PORT = None
RESTART_CODE = 75
_restart = {"requested": False}


@app.post("/api/restart")
def restart_server():
    if SERVER is None:
        raise HTTPException(400, "這個執行方式無法自動重新啟動，請手動關閉後再開。")
    running = [j for j in RUNNER.jobs.values() if j.status == "running"]
    if running:
        raise HTTPException(409, "還有 %d 個任務在執行（%s），請等它結束或先停止。" % (
            len(running), "、".join(j.title for j in running[:3])))
    _restart["requested"] = True

    def stop():
        time.sleep(0.4)
        SERVER.should_exit = True
        time.sleep(6)
        SERVER.force_exit = True   # 有連線遲遲不關時強制結束
    threading.Thread(target=stop, daemon=True).start()
    host = CONFIG.get("host", "127.0.0.1")
    port = int(CONFIG.get("port", 8765))
    return {"ok": True, "url": "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "") else host, port)}


# ---------------------------------------------------------------------------
# 共用庫（書庫/_shared/）：文風、章節結構、共用作者偏好
# ---------------------------------------------------------------------------
def library():
    lib = CONFIG.get("library")
    if not lib or not os.path.isdir(lib):
        raise HTTPException(400, "書庫資料夾不存在，請先在設定中指定。")
    return lib


def _book_list():
    return [b["id"] for b in project.list_books(CONFIG.get("library")) if b.get("is_book")]


def _sample_text(body):
    """文風分析的樣本：貼上的文字、上傳的檔案，或某本書的正文。"""
    src = body.get("source")
    if src == "book":
        d = book_dir(body.get("book") or "")
        a = int(body["from"]) if body.get("from") else None
        b = int(body["to"]) if body.get("to") else None
        text = shared.book_sample(d, a, b)
        if not text.strip():
            raise HTTPException(400, "這本書在這個範圍內沒有正文")
        return text, shared.book_names(d)
    if src in ("text", "files"):
        payload = {"text": body.get("text") or ""} if src == "text" else {"files": body.get("files") or []}
        parts = wrap(lambda: importer.load_sources(payload))
        return "\n\n".join(p[1] for p in parts), []
    return None, []


def _guard_book(book_id):
    if RUNNER.running_for(book_id) or PIPES.active(book_id):
        raise HTTPException(409, "這本書有任務或自動流程在執行，請等它結束再套用。")


@app.get("/api/shared")
def shared_overview():
    lib = library()
    d = shared.shared_dir(lib)
    prefs = os.path.join(d, layout.SHARED_PREFS)
    banned = check_text.parse_banned(project.read_text(prefs)) if os.path.isfile(prefs) else []
    return {"dir": d, "exists": os.path.isdir(d), "styles": wrap(lambda: shared.list_styles(lib)),
            "structures": wrap(lambda: shared.list_structures(lib)),
            "prefs": {"exists": os.path.isfile(prefs), "banned": len(banned),
                      "active": bool(os.path.isfile(prefs) and shared._meaningful(project.read_text(prefs)))},
            "books": _book_list(),
            "book_langs": {b: lang_mod.book_lang(book_dir(b)) for b in _book_list()}}   # 套用時，語言不同的書要標出來


@app.post("/api/shared/init")
def shared_init():
    d = wrap(lambda: shared.shared_dir(library(), create=True))
    return {"dir": d}


@app.get("/api/shared/file")
def shared_file(path: str):
    lib = library()
    if path.startswith("preset:"):
        p = os.path.join(shared.PRESET_DIR, os.path.basename(path[7:]))
        readonly = True
    else:
        p = wrap(lambda: shared.safe_shared_path(lib, path))
        readonly = False
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    text = project.read_text(p)
    raw = project.split_frontmatter_raw(text)[0]
    # 內建結構的檔名是英文 ID（three-act.md），文件列顯示 frontmatter 的 name（三幕式）
    title = str(raw.get("name") or "") if readonly else ""
    return {"path": path, "text": text, "mtime": os.path.getmtime(p), "chars": project.count_chars(text),
            "readonly": readonly, "metrics": shared.parse_metrics(text),
            "fm_view": fmkeys.view(raw), "title": title}


@app.put("/api/shared/file")
async def shared_file_put(req: Request):
    body = await req.json()
    path = body.get("path") or ""
    if path.startswith("preset:"):
        raise HTTPException(400, "內建結構不能直接修改，請先「複製到我的結構」")
    p = wrap(lambda: shared.safe_shared_path(library(), path))
    if not p.endswith(".md"):
        raise HTTPException(400, "只能編輯 .md 檔案")
    if os.path.isfile(p) and body.get("mtime") and abs(os.path.getmtime(p) - float(body["mtime"])) > 0.001:
        raise HTTPException(409, "檔案在你編輯期間被修改過了。請複製你的修改，重新載入後再存。")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(body.get("text", ""))
    return {"ok": True, "mtime": os.path.getmtime(p)}


@app.post("/api/shared/styles")
async def shared_style_new(req: Request):
    body = await req.json()
    lib = library()
    src = body.get("source") or "blank"
    if src == "copy_book":
        d = book_dir(body.get("book") or "")
        return wrap(lambda: shared.create_style(lib, body.get("name"), source=("book", d)))
    # 語言：用某本書的正文當樣本就是那本書的語言，其他（貼上、上傳、空白範本）用選的語言
    lang = lang_mod.book_lang(book_dir(body.get("book") or "")) if src == "book" else lang_mod.normalize(body.get("lang"))
    prompts.set_lang(lang)      # 文字指標與範本都依這個語言挑
    text, names = _sample_text(body)
    if text:
        wrap(lambda: shared.analyze(text, names))  # 樣本太短時先報錯
    return wrap(lambda: shared.create_style(lib, body.get("name"), sample_text=text, exclude=names, lang=lang))


def _shared_style_path(name):
    safe_name = wrap(lambda: shared._name_ok(name))
    styles_dir = os.path.realpath(os.path.join(shared.shared_dir(library()), layout.SHARED_STYLES))
    p = os.path.realpath(os.path.join(styles_dir, safe_name + ".md"))
    try:
        if os.path.commonpath([styles_dir, p]) != styles_dir or p == styles_dir:
            raise HTTPException(400, "無效的文風名稱")
    except ValueError:
        raise HTTPException(400, "無效的文風名稱")
    return p


@app.post("/api/shared/styles/{name}/restat")
async def shared_style_restat(name: str, req: Request):
    body = await req.json()
    text, names = _sample_text(body)
    if not text:
        raise HTTPException(400, "請提供樣本文字")
    p = _shared_style_path(name)
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個文風")
    m = wrap(lambda: shared.analyze(text, names))
    t = shared.put_metrics(project.read_text(p), m)
    project.write_atomic(p, t)
    return {"metrics": m}


@app.post("/api/shared/styles/{name}/apply")
async def shared_style_apply(name: str, req: Request):
    body = await req.json()
    _guard_book(body.get("book"))
    return {"path": wrap(lambda: shared.apply_style(library(), name, book_dir(body.get("book") or "")))}


@app.post("/api/shared/styles/{name}/compare")
async def shared_style_compare(name: str, req: Request):
    body = await req.json()
    p = _shared_style_path(name)
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個文風")
    target = shared.parse_metrics(project.read_text(p))
    if not target:
        raise HTTPException(400, "這個文風還沒有文字指標，請先「重新統計」")
    text, names = _sample_text(dict(body, source=body.get("source") or "book"))
    actual = wrap(lambda: shared.analyze(text, names))
    return {"rows": shared.compare(target, actual), "actual": actual}


def start_shared_style(body):
    """請 AI 設計／調整／試寫共用文風（任務掛在 _shared 底下）；回傳啟動後的任務。"""
    lib = library()
    params = {k: body.get(k) for k in ("mode", "name", "genre", "feel", "refs", "pov", "readers", "avoid", "note", "overwrite")}
    text, names = _sample_text(body)
    params["sample"] = text or ""
    params["exclude"] = ",".join(names)
    shared.shared_dir(lib, create=True)
    d = book_dir(shared.SHARED)
    try:
        info = style_design.prepare(lib, params)
    except (style_design.DesignError, shared.SharedError) as e:
        raise HTTPException(400, str(e))
    prov = get_provider(body.get("provider"))
    lang = lang_mod.normalize(body.get("lang") or prompts.cur_lang())
    params["lang"] = lang          # 共用庫沒有「書的語言」：任務照介面選的語言組提示詞
    prompts.set_lang(lang)
    title = actions.build("style_design", params, shared.SHARED, lang=lang)[0]
    try:
        if prov.get("type") == "claude_code":
            job = runner_mod.Job(shared.SHARED, d, title, style_design.claude_prompt(info, params, PLUGIN_DIR),
                                 provider=prov, meta={"action": "style_design", "params": {k: v for k, v in params.items() if k != "sample"}})

            def after(j):
                try:
                    j.result = style_design.finish(lib, info, j.result or "")
                except style_design.DesignError as e:
                    raise RuntimeError(str(e))
                j.emit("result", text=j.result)
            job.after = after
        else:
            job = runner_mod.Job(shared.SHARED, d, title, "（由工作台組裝）", provider=prov,
                                 meta={"action": "style_design", "params": params})
        job = RUNNER.start(job)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return job


@app.post("/api/shared/styles/design")
async def shared_style_design(req: Request):
    """請 AI 設計／調整／試寫共用文風（任務掛在 _shared 底下）。"""
    return start_shared_style(await req.json()).to_dict()


@app.post("/api/shared/styles/save")
async def shared_style_save(req: Request):
    body = await req.json()
    return wrap(lambda: shared.save_style_from_book(library(), body.get("name"), book_dir(body.get("book") or ""),
                                                    bool(body.get("overwrite"))))


@app.delete("/api/shared/{kind}/{name}")
def shared_delete(kind: str, name: str):
    if kind not in ("styles", "structures"):
        raise HTTPException(404, "不支援")
    wrap(lambda: shared.delete_item(library(), "style" if kind == "styles" else "structure", name))
    return {"ok": True}


@app.post("/api/shared/structures")
async def shared_structure_new(req: Request):
    body = await req.json()
    if body.get("copy_preset"):
        return wrap(lambda: shared.copy_preset(library(), body["copy_preset"], body.get("name")))
    return wrap(lambda: shared.new_structure(library(), body.get("name"), lang=body.get("lang")))


@app.post("/api/shared/structures/{name}/apply")
async def shared_structure_apply(name: str, req: Request):
    body = await req.json()
    _guard_book(body.get("book"))
    d = book_dir(body.get("book") or "")
    return {"path": wrap(lambda: shared.apply_structure(library(), name, body.get("origin") or "mine", d,
                                                        bool(body.get("default")), bool(body.get("overwrite"))))}


@app.get("/api/books/{book_id}/structures")
def book_structures(book_id: str, chapter: int = None):
    d = book_dir(book_id)
    out = {"list": shared.book_structures(d)}
    if chapter:
        name, _, src = shared.structure_for(d, chapter, target_length=native._target_chars(d, chapter))
        _, card = context.card_text(d, chapter)
        fm = project.split_frontmatter(card)[0] if card else {}
        out["chapter"] = {"assigned": str(fm.get("structure") or ""), "effective": name, "from": src, "has_card": bool(card)}  # literal-ok: frontmatter 鍵，P2 換
    return out


@app.post("/api/books/{book_id}/structures/default")
async def book_structure_default(book_id: str, req: Request):
    body = await req.json()
    _guard_book(book_id)
    wrap(lambda: shared.set_book_default(book_dir(book_id), body.get("name") or None))
    return {"ok": True}


@app.post("/api/books/{book_id}/structures/apply-presets")
def book_structure_apply_presets(book_id: str):
    _guard_book(book_id)
    return wrap(lambda: shared.apply_all_presets(library(), book_dir(book_id)))


@app.post("/api/books/{book_id}/chapters/{no}/structure")
async def chapter_structure(book_id: str, no: int, req: Request):
    body = await req.json()
    _guard_book(book_id)
    wrap(lambda: shared.set_chapter_structure(book_dir(book_id), no, body.get("name") or None))
    return {"ok": True}


@app.post("/api/books/{book_id}/style-compare")
async def book_style_compare(book_id: str, req: Request):
    """本書的 bible/style.md 文字指標 vs 正文實際統計。"""
    body = await req.json()
    d = book_dir(book_id)
    sp = layout.path(d, layout.STYLE)
    target = shared.parse_metrics(project.read_text(sp)) if os.path.isfile(sp) else {}
    text, names = _sample_text(dict(body, source="book", book=book_id))
    actual = wrap(lambda: shared.analyze(text, names))
    return {"rows": shared.compare(target, actual) if target else [], "actual": actual, "has_target": bool(target)}


# ---------------------------------------------------------------------------
# 匯入舊稿
# ---------------------------------------------------------------------------
@app.get("/api/import/info")
def import_info():
    return {"has_opencc": importer.has_opencc(), "books": _book_list()}


@app.post("/api/import/preview")
async def import_preview(req: Request):
    body = await req.json()
    return wrap(lambda: importer.preview(body.get("payload") or {}, body.get("opts") or {}))


@app.post("/api/import/commit")
async def import_commit(req: Request):
    body = await req.json()
    lib = library()
    opts = body.get("opts") or {}
    if body.get("new_book"):
        name = (body.get("new_book") or "").strip()
        wrap(lambda: importer.plan(body.get("payload") or {}, opts))  # 先確認拆得出章節，再建書
        d = wrap(lambda: project.create_book(lib, name))
        importer.set_import_lang(d, opts.get("lang"))   # 先記語言，骨架（_templates/style.md 等）、CLAUDE.md 與之後的提示詞才會用對的語言
        native_files.ensure_skeleton(d, PLUGIN_DIR)
        importer.make_claude_md(d, PLUGIN_DIR, name)
        book_id = os.path.basename(d)
    else:
        book_id = body.get("book") or ""
        d = book_dir(book_id)
        _guard_book(book_id)
    r = wrap(lambda: importer.commit(d, body.get("payload") or {}, opts, check_text))
    r["book"] = book_id
    return r


# ---------------------------------------------------------------------------
# 插圖（Forge Neo 出圖、上傳、主圖、提示詞組裝）
# ---------------------------------------------------------------------------
def illust_cfg():
    cfg = dict(illust.DEFAULTS)
    user = CONFIG.get("illust") or {}
    cfg.update(user)
    if not str(user.get("comfy_url") or "").strip():
        env_comfy = os.environ.get("T2X_COMFYUI_URL", "").strip()
        if env_comfy:
            cfg["comfy_url"] = env_comfy
    if not str(user.get("tag_csv") or "").strip():
        env_csv = os.environ.get("T2X_TAGCOMPLETE_CSV", "").strip()
        if env_csv:
            cfg["tag_csv"] = env_csv
    return cfg


FORGE_QUEUE = forge.Queue(illust_cfg)


EXAMPLE_SHEET = os.path.join(HERE, "examples", "styles.example.json")


def _sheet_path(cfg):
    """樣式表：設定的路徑；沒填就用專案附的範例（examples/styles.example.json）。"""
    p = cfg.get("style_sheet") or EXAMPLE_SHEET
    return p if os.path.isfile(p) else ""


@app.get("/api/illust/config")
def illust_config():
    cfg = illust_cfg()
    t, z = illust.tag_dict_paths(cfg)
    sheet = _sheet_path(cfg)
    n = 0
    err = ""
    try:
        n = len(illust.load_sheet(cfg.get("style_sheet") or sheet)) if (cfg.get("style_sheet") or sheet) else 0
    except Exception as e:  # noqa: BLE001
        err = str(e)
    return {"config": cfg, "sizes": illust.SIZES, "tag_csv": t, "tag_zh_csv": z, "sheet": sheet, "sheet_count": n,
            "sheet_is_example": bool(sheet) and not cfg.get("style_sheet"),
            "sheet_error": err, "providers": [{"id": c["id"], "name": c["name"], "type": c["type"]}
                                              for c in providers.choices(CONFIG.get("providers") or [])]}


@app.post("/api/illust/config")
async def illust_config_save(req: Request):
    body = await req.json()
    cur = dict(CONFIG.get("illust") or {})
    for k in illust.DEFAULTS:
        if k in body:
            cur[k] = body[k]
    for k in ("width", "height"):
        if k in cur:
            try:
                cur[k] = max(256, min(4096, int(cur[k]) // 8 * 8))
            except (TypeError, ValueError):
                cur.pop(k)
    if "comfy_profiles" in body:
        cur["comfy_profiles"] = _clean_profiles(body["comfy_profiles"])
    if "forge_loras" in body:
        cur["forge_loras"] = _clean_loras(body["forge_loras"])
    cur["comfy_lora_dir"] = str(cur.get("comfy_lora_dir") or "").strip()
    if cur.get("backend") not in ("forge", "comfy"):
        cur["backend"] = "forge"
    CONFIG["illust"] = cur
    save_config_or_400(CONFIG)
    return illust_config()


PROFILE_KEYS = ("id", "name", "kind", "workflow", "unet", "clip", "vae",
                "steps", "cfg", "sampler", "scheduler",
                "upsampler", "upsampler_clip", "negative")


def _clean_profiles(items):
    out, seen = [], set()
    for i, p in enumerate(items or []):
        if not isinstance(p, dict):
            continue
        q = {k: p.get(k, "") for k in PROFILE_KEYS}
        q["kind"] = q["kind"] if q["kind"] in comfy.KINDS else "anima"
        q["upsampler"] = bool(p.get("upsampler"))
        q["name"] = str(q["name"] or comfy.KINDS[q["kind"]]["label"]).strip()[:40]
        pid = re.sub(r"[^\w-]", "", str(q["id"] or "")) or "p%d" % (i + 1)
        while pid in seen:
            pid += "_"
        seen.add(pid)
        q["id"] = pid
        for k in ("workflow", "unet", "clip", "vae", "sampler", "scheduler", "upsampler_clip", "negative"):
            q[k] = str(q[k] or "").strip()
        try:
            st = int(q["steps"]) if str(q["steps"]).strip() != "" else ""
            q["steps"] = max(1, min(150, st)) if isinstance(st, int) else ""
        except (TypeError, ValueError):
            q["steps"] = ""
        try:
            cf = float(q["cfg"]) if str(q["cfg"]).strip() != "" else ""
            q["cfg"] = round(max(0.0, min(30.0, cf)), 2) if isinstance(cf, float) else ""
        except (TypeError, ValueError):
            q["cfg"] = ""
        q["loras"] = _clean_loras(p.get("loras"))
        out.append(q)
    return out or list(illust.DEFAULTS["comfy_profiles"])


def _clean_loras(items):
    """LoRA 清單：檔名、強度（-4～4）、是否使用、觸發詞；最多 8 個。檔名空白的也保留（設定頁還在選）。"""
    out = []
    for x in (items or [])[:8]:
        if not isinstance(x, dict):
            continue
        try:
            st = max(-4.0, min(4.0, round(float(x.get("strength", 1)), 2)))
        except (TypeError, ValueError):
            st = 1.0
        out.append({"name": str(x.get("name") or "").strip(), "strength": st, "on": bool(x.get("on", True)),
                    "trigger": str(x.get("trigger") or "").strip()[:200]})
    return out


def comfy_profile(cfg, pid=None):
    profs = cfg.get("comfy_profiles") or illust.DEFAULTS["comfy_profiles"]
    pid = pid or cfg.get("comfy_profile")
    return next((p for p in profs if p.get("id") == pid), profs[0])


@app.get("/api/illust/comfy/status")
def illust_comfy_status():
    """連線 ComfyUI：版本、可選的模型檔、各出圖設定的 workflow 檢查結果。"""
    cfg = illust_cfg()
    base = cfg.get("comfy_url") or illust.DEFAULTS["comfy_url"]
    try:
        stats = comfy.system_stats(base)
        info = comfy.object_info(base)
    except comfy.ComfyError as e:
        return {"ok": False, "error": str(e)}
    lists = comfy.model_lists(info)
    profs = []
    for p in cfg.get("comfy_profiles") or illust.DEFAULTS["comfy_profiles"]:
        r = {"id": p["id"], "guess": comfy.guess_models(p.get("kind"), lists)}
        try:
            path = p.get("workflow") or comfy.template_path(p.get("kind"))
            r["summary"] = comfy.summary(comfy.load_workflow(path), info, p)
            if p.get("upsampler") and "TextGenerate" not in info:
                r["summary"]["missing"].append("TextGenerate（Prompt Upsampler 需要較新的 ComfyUI）")
        except (comfy.ComfyError, OSError) as e:
            r["error"] = str(e)
        profs.append(r)
    sysinfo = stats.get("system") or {}
    devs = stats.get("devices") or []
    return {"ok": True, "version": sysinfo.get("comfyui_version") or "", "device": devs[0].get("name") if devs else "",
            "lists": lists, "profiles": profs}


@app.post("/api/illust/comfy/inspect")
async def illust_comfy_inspect(req: Request):
    """檢查一份 workflow（不需要連線 ComfyUI）。"""
    body = await req.json()
    path = (body.get("workflow") or "").strip() or comfy.template_path(body.get("kind") or "anima")
    if not os.path.isfile(path):
        raise HTTPException(400, "找不到檔案：%s" % path)
    try:
        return comfy.summary(comfy.load_workflow(path))
    except comfy.ComfyError as e:
        raise HTTPException(400, str(e))


FORGE_LORA_PATHS = {}   # 名稱 → 檔案路徑（測試連線時更新，讀同名 JSON 用）


def _forge_base():
    return illust_cfg().get("forge_url") or illust.DEFAULTS["forge_url"]


def _lora_folder(path, roots):
    p = path.replace("\\", "/")
    for r in roots:
        if r and p.lower().startswith(r.lower()):
            sub = os.path.dirname(p[len(r):].strip("/"))
            return sub
    return os.path.basename(os.path.dirname(p))


@app.get("/api/illust/forge/status")
def illust_forge_status():
    try:
        out = forge.status(_forge_base())
    except forge.ForgeError as e:
        return {"ok": False, "error": str(e)}
    try:
        items = forge.loras(_forge_base())
        dirs = [os.path.dirname(x["path"].replace("\\", "/")) for x in items if x["path"]]
        root = os.path.commonpath(dirs).replace("\\", "/") if dirs else ""
        FORGE_LORA_PATHS.clear()
        FORGE_LORA_PATHS.update({x["name"]: x["path"] for x in items})
        out["loras"] = [{"name": x["name"], "folder": _lora_folder(x["path"], [root])} for x in items]
    except (forge.ForgeError, ValueError) as e:
        out["loras"], out["lora_error"] = [], str(e)
    return out


def _comfy_lora_roots(cfg):
    if cfg.get("comfy_lora_dir"):
        return [cfg["comfy_lora_dir"]]
    try:
        fp = comfy._req(cfg.get("comfy_url") or illust.DEFAULTS["comfy_url"], "/internal/folder_paths", timeout=6)
    except comfy.ComfyError:
        return []
    v = (fp or {}).get("loras") or []
    if v and isinstance(v[0], list):   # 有些版本是 [[路徑…], [副檔名…]]
        v = v[0]
    return [str(x) for x in v if isinstance(x, str)]


@app.post("/api/illust/lora_hint")
async def illust_lora_hint(req: Request):
    """選 LoRA 時：讀同目錄同名 JSON，建議觸發詞（前 3 個詞）與強度；找不到就用檔名。"""
    body = await req.json()
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "沒有 LoRA 名稱")
    cfg = illust_cfg()
    path = ""
    if body.get("backend") == "comfy":
        rel = name.replace("\\", "/")
        for r in _comfy_lora_roots(cfg):
            cand = os.path.join(r, *rel.split("/"))
            if os.path.isfile(cand) or os.path.isfile(os.path.splitext(cand)[0] + ".json"):
                path = cand
                break
        path = path or rel
    else:
        path = FORGE_LORA_PATHS.get(name) or ""
        if not path:
            try:
                FORGE_LORA_PATHS.update({x["name"]: x["path"] for x in forge.loras(_forge_base())})
            except forge.ForgeError:
                pass
            path = FORGE_LORA_PATHS.get(name) or name
    return illust.lora_hint(path)


@app.post("/api/illust/forge/params")
async def illust_forge_params(req: Request):
    body = await req.json()
    d = body.get("forge_dir") or illust_cfg().get("forge_dir")
    line = wrap(lambda: illust.params_from_forge_dir(d))
    raw = open(os.path.join(d, "params.txt"), encoding="utf-8", errors="replace").read()
    w, h = illust.params_size(raw)
    return {"params": line, "width": w, "height": h}


@app.get("/api/illust/styles")
def illust_styles(nsfw: bool = False):
    cfg = illust_cfg()
    path = cfg.get("style_sheet") or _sheet_path(cfg)
    out = wrap(lambda: illust.sheet_index(path or "", nsfw or bool(cfg.get("show_nsfw_styles"))))
    if not path:
        out["missing"] = True        # 沒有樣式表也照樣列出內建的「基本畫風」
    return out


@app.get("/api/illust/queue")
def illust_queue(book: str = None):
    return FORGE_QUEUE.list(book)


@app.post("/api/illust/queue/{qid}/cancel")
def illust_queue_cancel(qid: str):
    return {"ok": FORGE_QUEUE.cancel(qid)}


def _has_running_llm_jobs():
    return any(j.status == "running" for j in RUNNER.jobs.values())


@app.get("/api/illust/vram-check")
def illust_vram_check():
    return llama_hub_mod.check_vram_for_image(HERE, busy_writing=_has_running_llm_jobs())


@app.post("/api/illust/vram-release")
async def illust_vram_release(req: Request):
    body = await req.json()
    return llama_hub_mod.release_for_image(
        HERE,
        stop_managed=bool(body.get("stop_managed", True)),
        kill_external_pids=body.get("kill_pids") or [],
    )


@app.get("/api/books/{book_id}/illust")
def book_illust(book_id: str, target: str):
    d = book_dir(book_id)
    info = wrap(lambda: illust.list_images(d, target))
    info["style"] = illust.load_book_style(d)
    draft = info.get("draft")
    if isinstance(draft, dict) and isinstance(draft.get("chars"), list):
        for ch in draft["chars"]:
            if not isinstance(ch, dict):
                continue
            vc = visual_card.find_by_source(d, ch.get("file") or "", char_name=ch.get("name") or "")
            if vc and isinstance(vc.get("card"), dict):
                c = vc["card"]
                ch["stages"] = [{"id": s["id"], "label": s["label"], "from_chapter": s["from_chapter"]}
                                for s in (c.get("stages") or [])]
                ch["outfits"] = [{"id": oid, "notes": str((ov or {}).get("notes") or "").strip()}
                                 for oid, ov in (c.get("outfits") or {}).items()]
    return info


@app.get("/api/books/{book_id}/illust/overview")
def book_illust_overview(book_id: str):
    d = book_dir(book_id)
    return {"items": illust.overview(d), "style": illust.load_book_style(d),
            "chapters": [{"no": r["no"], "title": r["title"]} for r in project.scan_chapters(d) if r["text_file"] or r["candidate_file"]]}


@app.post("/api/books/{book_id}/illust/style")
async def book_illust_style(book_id: str, req: Request):
    return illust.save_book_style(book_dir(book_id), await req.json())


@app.get("/api/books/{book_id}/illust/image")
def book_illust_image(book_id: str, path: str, w: int = 0):
    d = book_dir(book_id)
    p = wrap(lambda: illust.image_path(d, path))
    if w and 64 <= int(w) <= 1200:
        try:
            import hashlib
            from PIL import Image
            st = os.stat(p)
            key = hashlib.sha1(("%s|%d|%d" % (path, int(st.st_mtime), int(w))).encode("utf-8")).hexdigest()[:20]
            tdir = os.path.join(d, ".studio", "cache", "thumbs")
            tp = os.path.join(tdir, "%s_%d.webp" % (key, int(w)))
            if not os.path.isfile(tp):
                os.makedirs(tdir, exist_ok=True)
                with Image.open(p) as im:
                    if im.width > int(w):
                        nh = max(1, int(im.height * (int(w) / float(im.width))))
                        im = im.convert("RGB").resize((int(w), nh), Image.LANCZOS)
                        tmp = tp + ".tmp"
                        im.save(tmp, format="WEBP", quality=82, method=4)
                        os.replace(tmp, tp)
                    else:
                        tp = p
            if os.path.isfile(tp):
                return FileResponse(tp, headers={"Cache-Control": "max-age=86400"})
        except Exception:
            pass
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


@app.post("/api/books/{book_id}/illust/upload")
async def book_illust_upload(book_id: str, req: Request):
    body = await req.json()
    return {"files": wrap(lambda: illust.upload(book_dir(book_id), body.get("target"), body.get("files")))}


@app.post("/api/books/{book_id}/illust/ref_search")
async def book_illust_ref_search(book_id: str, req: Request):
    """依角色名／關鍵字搜尋公開 Bangumi／Wiki／Fandom／AniList／MyAnimeList 參考圖（免 API Key）。"""
    from studio import ref_image
    body = await req.json()
    d = book_dir(book_id)
    suggested = ref_image.suggest_wiki_url(d)
    query = str(body.get("query") or "").strip()
    if not query:
        return {"items": [], "suggested_wiki": suggested, "resolved_names": []}
    wiki_url = str(body.get("wiki_url") or "").strip()
    sources = body.get("sources") or ("bangumi", "wiki", "anilist", "jikan")
    try:
        items, resolved = ref_image.search_ref_images(
            query, wiki_url=wiki_url, sources=sources, limit=int(body.get("limit") or 12), return_meta=True
        )
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    return {"items": items, "suggested_wiki": suggested, "resolved_names": resolved}


@app.post("/api/books/{book_id}/illust/ref_import")
async def book_illust_ref_import(book_id: str, req: Request):
    """下載選定的參考圖存進插圖資料夾，可選設為主圖並以 WD14／VLM 反推視覺卡。"""
    import base64
    from studio import ref_image
    body = await req.json()
    d = book_dir(book_id)
    target = str(body.get("target") or "").strip()
    url = str(body.get("url") or "").strip()
    if not target or not url:
        raise HTTPException(400, "缺少 target 或圖片網址")
    try:
        raw, ext = ref_image.download_ref_image(url)
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    b64 = base64.b64encode(raw).decode("ascii")
    saved_files = wrap(lambda: illust.upload(d, target, [{"name": "ref" + ext, "data": b64}]))
    fname = saved_files[0] if saved_files else ""
    if fname and body.get("set_main", True):
        wrap(lambda: illust.set_main(d, target, fname))
    vcard_info = None
    vcard_err = ""
    if fname and body.get("reverse_vcard") and target.startswith("entity:"):
        entry_rel = target.split(":", 1)[1]
        tdir, _, _ = illust.target_dir(d, target)
        img_abs = os.path.join(tdir, fname)
        try:
            vcard_info = ref_image.reverse_image_to_vcard(
                HERE, d, entry_rel, img_abs, engine=str(body.get("engine") or "auto")
            )
        except ref_image.RefImageError as e:
            vcard_err = str(e)
    return {"file": fname, "vcard": vcard_info, "vcard_error": vcard_err}


@app.post("/api/books/{book_id}/illust/reverse_vcard")
async def book_illust_reverse_vcard(book_id: str, req: Request):
    """從角色／設定已上傳的主圖（或指定圖片）反推結構化視覺卡與繪圖提示。"""
    from studio import ref_image
    body = await req.json()
    d = book_dir(book_id)
    entry_rel = str(body.get("file") or "").strip()
    if not entry_rel:
        raise HTTPException(400, "缺少設定檔路徑")
    target = "entity:" + entry_rel
    info = wrap(lambda: illust.list_images(d, target))
    fname = str(body.get("image_file") or "").strip() or info.get("main") or (info["images"][0]["file"] if info.get("images") else "")
    if not fname:
        raise HTTPException(400, "這個角色還沒有任何圖片，請先到「插圖」分頁上傳或搜尋參考圖。")
    tdir, _, _ = illust.target_dir(d, target)
    img_abs = os.path.join(tdir, fname)
    try:
        res = ref_image.reverse_image_to_vcard(HERE, d, entry_rel, img_abs, engine=str(body.get("engine") or "auto"))
    except ref_image.RefImageError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "image_file": fname, **res}


@app.post("/api/books/{book_id}/illust/main")
async def book_illust_main(book_id: str, req: Request):
    body = await req.json()
    wrap(lambda: illust.set_main(book_dir(book_id), body.get("target"), body.get("file")))
    return {"ok": True}


@app.post("/api/books/{book_id}/illust/delete")
async def book_illust_delete(book_id: str, req: Request):
    body = await req.json()
    wrap(lambda: illust.delete_image(book_dir(book_id), body.get("target"), body.get("file")))
    return {"ok": True}


@app.post("/api/books/{book_id}/illust/draft")
async def book_illust_draft(book_id: str, req: Request):
    body = await req.json()
    wrap(lambda: illust.save_draft(book_dir(book_id), body.get("target"), body.get("draft") or {}))
    return {"ok": True}


@app.post("/api/books/{book_id}/illust/pick")
async def book_illust_pick(book_id: str, req: Request):
    """本機挑片段：依動作詞、畫面詞、章綱情節點打分，回傳前三段。"""
    body = await req.json()
    d = book_dir(book_id)
    no = int(body.get("chapter"))
    rel, text = context.chapter_text(d, no, (layout.MANUSCRIPT, layout.CANDIDATES))
    if not text:
        raise HTTPException(400, "第%d章還沒有正文或候選稿" % no)
    _, card = context.card_text(d, no)
    cspecs = illust.pick_character_specs(d)
    return {"source": rel, "passages": illust.pick_passages(text, body.get("mode") or "highlight", card or "", char_specs=cspecs)}


@app.post("/api/books/{book_id}/illust/detect")
async def book_illust_detect(book_id: str, req: Request):
    """片段裡出現的角色、地點，以及本機中文→標籤查表的結果。"""
    body = await req.json()
    d = book_dir(book_id)
    text = body.get("text") or ""
    target = body.get("target") or ""
    all_cards = illust.entity_cards(d)
    if text:
        ents = [e for e in all_cards if any(n and n in text for n in [e["name"]] + list(e.get("aliases") or []))]
    else:
        ents = []
    if target.startswith("entity:"):
        f = target.split(":", 1)[1]
        own = [e for e in all_cards if e["file"] == f]
        ents = own + [e for e in ents if e["file"] != f]
    out = {"entities": ents, "all": [{"name": e["name"], "kind": e["kind"], "file": e["file"], "has_card": bool(e["card"]),
                                      "stages": (e.get("card") or {}).get("stages") or [],
                                      "outfits": (e.get("card") or {}).get("outfits") or []}
                                     for e in all_cards]}
    # 中文→標籤查表很慢（要載入整份對照表、逐詞比對），只有明確要求時才做；目前前端都改用 /api/illust/zh
    if body.get("zh"):
        cfg = illust_cfg()
        t, z = illust.tag_dict_paths(cfg)
        out.update(zh_tags=illust.zh_lookup(text, z, t) if text and z else [], has_dict=bool(z))
    return out


def _resolve_backend_profile(cfg, bs, backend=None, profile=None):
    """決定本書出圖執行者與 ComfyUI 設定：明確指定 → 本書畫風預設 → 全域設定（ComfyUI 優先選 MOSS）。"""
    eff_backend = backend or (bs or {}).get("backend") or cfg.get("backend") or "comfy"
    want_prof = profile or (bs or {}).get("comfy_profile")
    if eff_backend == "comfy" and not want_prof:
        moss = next((p for p in (cfg.get("comfy_profiles") or []) if p.get("kind") == "moss"), None)
        want_prof = moss.get("id") if moss else None
    prof = comfy_profile(cfg, want_prof) if eff_backend == "comfy" else None
    return eff_backend, prof


def _backend_cfg(cfg, spec, backend=None, profile=None):
    """依出圖後端調整提示詞格式：MOSS-Image 用自然語言、不加品質與分級標籤、不用畫師標籤。"""
    cfg = dict(cfg)
    if (backend or cfg.get("backend")) != "comfy":
        return cfg
    p = comfy_profile(cfg, profile)
    if p.get("negative"):
        cfg["negative"] = p["negative"]
    if p.get("kind") == "moss":
        spec["format"] = "natural"
        spec["quality"], spec["safety"], spec["artist"] = "", "", ""
        cfg.update(format="natural", quality="", safety="", style_source="naturl_prompt",
                   negative=p.get("negative") or comfy.MOSS_NEGATIVE, allow_text=True, moss_layout=True)
    return cfg


@app.post("/api/books/{book_id}/illust/assemble")
async def book_illust_assemble(book_id: str, req: Request):
    body = await req.json()
    d = book_dir(book_id)
    cfg = illust_cfg()
    spec = dict(body.get("draft") or {})
    bs = illust.load_book_style(d)
    if "styles" not in spec:
        spec["styles"] = bs.get("styles") or []
    if "artist" not in spec:
        spec["artist"] = bs.get("artist") or ""
    spec["extra"] = ", ".join(x for x in [spec.get("extra") or "", bs.get("extra") or ""] if x)
    spec["negative_extra"] = ", ".join(x for x in [spec.get("negative_extra") or "", bs.get("negative_extra") or ""] if x)
    # 舊草稿若還沒帶結構化視覺卡的 body_tags/outfit_tags，或有跨卷外觀階段時，依章號即時解析對應階段
    ch_no = body.get("chapter")
    if not ch_no:
        t_raw = str(body.get("target") or spec.get("target") or "")
        if t_raw.startswith("chapter:"):
            try:
                ch_no = int(t_raw.split(":", 1)[1])
            except (TypeError, ValueError):
                ch_no = None
    hydrated = []
    for c in spec.get("chars") or []:
        c2 = dict(c)
        om = str(c2.get("outfit_mode") or "default")
        explicit_outfit = om.split(":", 1)[1] if om.startswith("outfit:") else None
        if explicit_outfit:
            c2["outfit_mode"] = "default"
        if c2.get("file"):
            vc = visual_card.find_by_source(d, c2["file"])
            if vc:
                has_stages = bool((vc.get("card") or {}).get("stages"))
                if not c2.get("body_tags") or explicit_outfit or (has_stages and (ch_no or c2.get("stage_id"))):
                    c2.update(illust._card_parts_from_vcard(
                        vc, chapter_no=ch_no, stage_id=c2.get("stage_id"), outfit=explicit_outfit
                    ))
        hydrated.append(c2)
    if hydrated:
        spec["chars"] = hydrated
    eff_backend, eff_prof = _resolve_backend_profile(cfg, bs, body.get("backend"), body.get("profile"))
    cfg = _backend_cfg(cfg, spec, eff_backend, eff_prof.get("id") if eff_prof else None)
    cfg["moss_clean_tags"] = bool(bs.get("moss_clean_tags", True))
    r = wrap(lambda: illust.assemble(spec, cfg, _sheet_path(cfg)))
    t, _ = illust.tag_dict_paths(cfg)
    notes = []
    if t:
        tag_part = ", ".join(x for x in [spec.get("action_tags", ""), spec.get("scene_tags", ""), spec.get("composition", "")]
                             + [c.get("action", "") for c in spec.get("chars") or []] if x)
        _, notes = illust.check_tags(tag_part, t)
    r["notes"] = notes
    return r


@app.post("/api/books/{book_id}/illust/generate")
async def book_illust_generate(book_id: str, req: Request):
    body = await req.json()
    d = book_dir(book_id)
    cfg = illust_cfg()
    target = body.get("target")
    _, _, label = wrap(lambda: illust.target_dir(d, target))
    if not (body.get("positive") or "").strip():
        raise HTTPException(400, "提示詞是空的")
    bs = illust.load_book_style(d)
    w = body.get("width") or (bs.get("cover_width") if target == "cover" else bs.get("width")) or cfg.get("width")
    h = body.get("height") or (bs.get("cover_height") if target == "cover" else bs.get("height")) or cfg.get("height")
    draft = body.get("draft") or {}
    if draft:
        illust.save_draft(d, target, draft)
    meta = {"styles": draft.get("styles"), "passage": (draft.get("passage") or "")[:600], "target": target}
    backend, prof = _resolve_backend_profile(cfg, bs, body.get("backend"), body.get("profile"))
    if prof:
        w, h = int(w) // 16 * 16, int(h) // 16 * 16   # MOSS／Flux2 系的 latent 要 16 的倍數
        if prof.get("kind") == "moss" and illust.clean_texts(draft.get("texts")):
            meta["texts"] = illust.clean_texts(draft.get("texts"))
    positive = body["positive"]
    if backend != "comfy":
        on = comfy.active_loras({"loras": cfg.get("forge_loras") or []})
        if on:
            added = [x for x in on if "<lora:%s:" % x["name"] not in positive]   # 提示詞裡自己寫的以提示詞為準
            positive = forge.with_loras(positive, on)
            if added:
                meta["loras"] = [{"name": x["name"], "strength": x["strength"]} for x in added]
    if body.get("auto_release_llm", True) and not _has_running_llm_jobs():
        if llama_hub_mod._proc_running():
            llama_hub_mod.stop(force_port=False)
    it = FORGE_QUEUE.add(book_id, d, target, label, positive, body.get("negative") or "",
                         body.get("params") if body.get("params") is not None else cfg.get("params") or "",
                         body.get("seed", -1), w, h, body.get("count") or 1, meta, backend=backend, profile=prof)
    return FORGE_QUEUE._pub(it)


@app.post("/api/books/{book_id}/cards")
async def book_card_save(book_id: str, req: Request):
    """手動編輯視覺卡（寫進設定檔的「## 繪圖提示」一節）。"""
    body = await req.json()
    d = book_dir(book_id)
    _guard_book(book_id)
    f = body.get("file") or ""
    if not f.startswith((layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/")):
        raise HTTPException(400, "只有角色、勢力、世界觀的設定檔可以加視覺卡")
    p = wrap(lambda: project.safe_path(d, f))
    text = project.read_text(p)
    native.tracking.backup(d, p, "視覺卡")
    card, note = textguard.guard_text(d, illust.write_card(text, {"tags": body.get("tags") or "", "description": body.get("description") or ""}))
    textguard.notify(note)
    project.write_atomic(p, card)
    return {"card": illust.read_card(project.read_text(p))}


@app.get("/api/books/{book_id}/visual-cards")
def book_visual_cards_list(book_id: str):
    """列出本書所有結構化角色視覺卡（bible/visual-cards/*.md）。"""
    d = book_dir(book_id)
    return {"items": visual_card.list_cards(d)}


def _find_vcard_for_file(d, f):
    char_name = os.path.splitext(os.path.basename(f))[0]
    try:
        p = project.safe_path(d, f)
        if os.path.isfile(p):
            fm, _ = project.split_frontmatter(project.read_text(p))
            if fm.get("name"):
                char_name = str(fm.get("name")).strip()
    except Exception:
        pass
    return visual_card.find_by_source(d, f, char_name=char_name)


@app.post("/api/books/{book_id}/visual-cards/stage/generate")
async def book_visual_card_stage_generate(book_id: str, req: Request):
    """用 AI 把中文外觀變化說明轉成結構化英文標籤（服裝 top/bottom/set 與外觀增補 head_add/body_add/accessory_add）。"""
    body = await req.json()
    d = book_dir(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    notes = str(body.get("notes") or "").strip()
    if not notes:
        raise HTTPException(400, "請先填寫「中文變化說明」，再讓 AI 產生英文欄位")
    prov = get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "自動轉英文標籤請選擇 API 執行者（非 Claude Code）")
    found = _find_vcard_for_file(d, f) if f else None
    base_card = found["card"] if found else {}
    base_head = ", ".join((base_card.get("sections") or {}).get("head") or [])
    base_def = (base_card.get("outfits") or {}).get("default") or {}
    base_out = ", ".join((base_def.get("top") or []) + (base_def.get("bottom") or []) + (base_def.get("set") or []))
    label = str(body.get("label") or "").strip()
    sys_p = (
        "You convert a Chinese character appearance/outfit change note into structured English visual tags "
        "for an illustration character card. Output ONLY a JSON object with keys: "
        "top, bottom, set, head_add, body_add, accessory_add (each is an array of short, concrete English visual tag strings). "
        "Rules: "
        "1) Put upper-body garments (shirt, coat, jacket, vest) in `top`; lower-body garments & footwear (trousers, skirt, boots, shoes) in `bottom`; one-piece outfits/dresses/suits in `set` (use `set` only if whole-body outfit, otherwise split into `top` and `bottom`). "
        "2) Put ONLY NEW or CHANGED physical/hair/scar/age traits in `head_add` or `body_add`, and NEW worn accessories (glasses, monocle, gloves, hat, jewelry, bag) in `accessory_add`. Leave arrays empty [] if unchanged. "
        "3) Strictly NO emotion words, NO action/pose words, NO abstract personality adjectives."
    )
    user_p = (
        f"Stage label: {label or '(none)'}\n"
        f"Base head (for reference, do not repeat unchanged traits): {base_head or '(none)'}\n"
        f"Base default outfit (for reference): {base_out or '(none)'}\n"
        f"Chinese description of new stage appearance/outfit:\n{notes}\n\n"
        "Return ONLY valid JSON."
    )

    def _call():
        txt, _ = providers.chat(
            HERE, prov,
            [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
            json_mode=True, max_tokens=1024, stage="structured",
        )
        return providers.parse_json(txt)

    try:
        data = await run_in_threadpool(_call)
    except Exception as e:
        raise HTTPException(400, "AI 產生失敗：%s" % e)
    if not isinstance(data, dict):
        raise HTTPException(400, "AI 回傳格式不是 JSON 物件")
    return {
        "top": visual_card._str_list(data.get("top")),
        "bottom": visual_card._str_list(data.get("bottom")),
        "set": visual_card._str_list(data.get("set")),
        "head_add": visual_card._str_list(data.get("head_add")),
        "body_add": visual_card._str_list(data.get("body_add")),
        "accessory_add": visual_card._str_list(data.get("accessory_add")),
    }


@app.post("/api/books/{book_id}/visual-cards/stage")
async def book_visual_card_stage_save(book_id: str, req: Request):
    """新增或更新一筆跨卷外觀階段（追加模式，不覆蓋既有基底外觀與預設服裝）。"""
    body = await req.json()
    d = book_dir(book_id)
    _guard_book(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    if not f.startswith(layout.CHARACTERS + "/"):
        raise HTTPException(400, "只有角色設定檔可以新增跨卷外觀階段")
    found = _find_vcard_for_file(d, f)
    if not found:
        raise HTTPException(400, "請先建立這名角色的基底視覺卡，再新增跨卷外觀階段")
    stage = body.get("stage") or {}
    outfit = body.get("outfit") or None
    sync_char = bool(body.get("sync_character"))
    rel, saved, chk, synced = visual_card.upsert_stage(d, found["card"], stage, outfit_data=outfit, sync_character=sync_char)
    return {"file": rel, "card": saved, "check": chk, "vn": visual_card.compose_vn_prompts(saved), "synced": synced}


@app.delete("/api/books/{book_id}/visual-cards/stage")
async def book_visual_card_stage_delete(book_id: str, req: Request):
    """刪除單一跨卷外觀階段（保留基底外觀與預設服裝）。"""
    body = await req.json()
    d = book_dir(book_id)
    _guard_book(book_id)
    f = (body.get("file") or "").replace("\\", "/")
    sid = str(body.get("stage_id") or "").strip()
    found = _find_vcard_for_file(d, f)
    if not found or not sid:
        raise HTTPException(404, "找不到對應的視覺卡或階段")
    rel, saved, chk = visual_card.delete_stage(d, found["card"], sid)
    return {"file": rel, "card": saved, "check": chk, "vn": visual_card.compose_vn_prompts(saved)}


@app.get("/api/books/{book_id}/visual-cards/by-file")
def book_visual_card_by_file(book_id: str, file: str = "", outfit: str = "default"):
    """依角色設定檔路徑取得對應的結構化視覺卡、檢查結果與 VN 提示詞組裝。"""
    d = book_dir(book_id)
    f = (file or "").replace("\\", "/")
    if not f.startswith(layout.CHARACTERS + "/"):
        return {"exists": False, "supported": False}
    char_name, aliases = os.path.splitext(os.path.basename(f))[0], []
    p = wrap(lambda: project.safe_path(d, f))
    if os.path.isfile(p):
        fm, _ = project.split_frontmatter(project.read_text(p))
        if fm.get("name"):
            char_name = str(fm.get("name")).strip()
        if isinstance(fm.get("aliases"), list):
            aliases = [str(a).strip() for a in fm.get("aliases") if str(a).strip()]
    found = visual_card.find_by_source(d, f, char_name=char_name)
    if not found:
        stub = visual_card.normalize_card(
            {}, name=char_name, aliases=aliases, source=f, fill_vn_defaults=True
        )
        return {"exists": False, "supported": True, "stub": stub}
    c = found["card"]
    return {
        "exists": True,
        "supported": True,
        "file": found["file"],
        "card": c,
        "check": found["check"],
        "vn": visual_card.compose_vn_prompts(c, outfit=outfit or "default"),
        "comic_markdown": visual_card.render_card(c, include_vn=False),
    }


@app.post("/api/books/{book_id}/visual-cards")
async def book_visual_card_save(book_id: str, req: Request):
    """儲存結構化角色視覺卡（寫入 bible/visual-cards/<id>.md，並同步摘要至原角色檔）。"""
    body = await req.json()
    d = book_dir(book_id)
    _guard_book(book_id)
    raw = body.get("card") if isinstance(body.get("card"), dict) else body
    source = str(raw.get("source") or body.get("file") or "").replace("\\", "/")
    if source and not source.startswith(layout.CHARACTERS + "/"):
        raise HTTPException(400, "結構化視覺卡目前僅支援角色設定檔")
    vrel, card, chk = wrap(lambda: visual_card.save_card(d, raw, backup_tag="視覺卡"))
    if source:
        sp = wrap(lambda: project.safe_path(d, source))
        if os.path.isfile(sp):
            text = project.read_text(sp)
            native.tracking.backup(d, sp, "視覺卡")
            legacy = illust.sanitize_card(visual_card.to_legacy_card(card), "characters")
            guarded, note = textguard.guard_text(d, illust.write_card(text, legacy))
            textguard.notify(note)
            project.write_atomic(sp, guarded)
    outfit = str(body.get("outfit") or "default")
    return {
        "file": vrel,
        "card": card,
        "check": chk,
        "vn": visual_card.compose_vn_prompts(card, outfit=outfit),
        "comic_markdown": visual_card.render_card(card, include_vn=False),
    }


@app.get("/api/illust/tags/suggest")
def illust_tags_suggest(q: str = "", limit: int = 15, mode: str = "all"):
    """即時標籤補全（類 tagcomplete）：依設定的 tag_csv / tag_zh_csv 搜尋英文、別名或中文標籤。"""
    t, z = illust.tag_dict_paths(illust_cfg())
    return illust.suggest_tags(q, t, z, limit=limit, mode=mode)


@app.post("/api/illust/zh")
async def illust_zh(req: Request):
    """中文→Danbooru 標籤查表（本機）。"""
    body = await req.json()
    t, z = illust.tag_dict_paths(illust_cfg())
    if not z:
        return {"tags": [], "has_dict": False}
    return {"tags": illust.zh_lookup(body.get("text") or "", z, t, limit=60), "has_dict": True}


def claude_illust_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    try:
        kind, passage, chars, places = native.illust_inputs(d, params)
    except (native.NativeError, project.ProjectError) as e:
        raise HTTPException(400, str(e))
    system, user = illust.ai_scene_prompt(d, params.get("target"), passage, chars, places, kind)
    prompt = system + "\n\n" + user + "\n\n" + prompts.t(lang, "json_no_files_tail")
    job = runner_mod.Job(book_id, d, "產生插圖提示詞", prompt, provider=prov, meta={"action": "illust_prompt", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = native.save_illust_result(d, params, data, prov.get("id"))
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_card_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    f = params.get("file") or ""
    text = context.read(d, f)
    if not text:
        raise HTTPException(400, "找不到 %s" % f)
    system, user = illust.ai_card_prompt(text, os.path.splitext(os.path.basename(f))[0], f.split("/")[1])
    prompt = system + "\n\n" + user + "\n\n" + prompts.t(lang, "json_no_files_tail")
    job = runner_mod.Job(book_id, d, "產生視覺卡", prompt, provider=prov, meta={"action": "visual_card", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = native.save_card_result(d, params, data)
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_reader_job(book_id, d, prov, params):
    if not project.read_table(d, layout.TIMELINE)["rows"]:
        raise HTTPException(400, "這本書還沒有時間線，沒有東西可以轉換")
    job = runner_mod.Job(book_id, d, "從時間線建立讀者認知", reader_ledger.claude_prompt(d), provider=prov,
                         meta={"action": "reader_init", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = reader_ledger.save_draft(d, reader_ledger.merge([jsonkeys.to_keys(data)]))
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_reader_recon_job(book_id, d, prov, params):
    try:
        prompt = reader_ledger.recon_claude_prompt(d)
    except project.ProjectError as e:
        raise HTTPException(400, str(e))
    job = runner_mod.Job(book_id, d, "比對讀者認知回收", prompt, provider=prov, meta={"action": "reader_reconcile", "params": params})

    def after(j):
        try:
            data = providers.parse_json(j.result or "")
        except providers.ProviderError as e:
            raise RuntimeError("無法解析 Claude 回傳的結果：%s" % e)
        j.result = reader_ledger.apply_recon(d, [jsonkeys.to_keys(data)])
        j.emit("result", text=j.result)
    job.after = after
    return job


def claude_deslop_job(book_id, d, prov, params):
    """Claude Code 去 AI 味：不改原稿，改好的全文寫到暫存檔，工作台建立逐段對照（或流程裡直接全部套用）。"""
    no = int(params.get("chapter"))
    where = (layout.CANDIDATES,) if params.get("candidate") else (layout.MANUSCRIPT,)
    rel, base_text = context.chapter_text(d, no, where)
    if not base_text:
        raise HTTPException(400, "第%d章沒有%s" % (no, "正文" if where[0] == layout.MANUSCRIPT else "候選稿"))  # literal-ok: 錯誤訊息文字
    pending = revision.load_revision(d, no)
    if pending and not params.get("auto_apply"):
        raise HTTPException(409, "第%d章還有一份待確認的修訂。請先到章節頁的「修訂對照」套用或捨棄，再去 AI 味。" % no)
    draft = layout.revision_draft(no)
    note = (params.get("note") or "").strip()
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    prompt = prompts.t(lang, "claude_deslop_at", n=no, rel=rel, draft=draft,
                       note=(prompts.pack(lang)["author_req"] + note) if note else "",
                       table=prompts.t(lang, "change_table_rule"))
    job = runner_mod.Job(book_id, d, "去AI味 第%d章" % no, prompt, provider=prov, meta={"action": "deslop", "params": params})

    def after(j):
        p = os.path.join(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產生去 AI 味的稿子（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        if pending:
            revision.discard_revision(d, no)
        title = native._split_output(new_text, no, native._card_title(d, no))[0]
        fixed, _ = check_text.fix_punct(new_text)
        j.result = native.deslop_result(d, book_id, no, rel, base_text, title, fixed, j.result or "", prov.get("id"),
                                        auto_apply=bool(params.get("auto_apply")), checker=check_text)
        j.emit("result", text=j.result)
    job.after = after
    return job


CLAUDE_SPECIAL.update({"deslop": claude_deslop_job})
CLAUDE_SPECIAL.update({"reader_init": claude_reader_job, "reader_reconcile": claude_reader_recon_job})
def claude_consolidate_job(book_id, d, prov, params):
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    f = params.get("file") or ""
    try:
        system, user = native.consolidate_prompt(d, f)
    except (native.NativeError, project.ProjectError) as e:
        raise HTTPException(400, str(e))
    prompt = system + "\n\n" + user
    job = runner_mod.Job(book_id, d, "AI 整併重複段落", prompt, provider=prov,
                         meta={"action": "consolidate_entry", "params": params})

    def after(j):
        j.result = native.save_consolidate_result(d, f, j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


CLAUDE_SPECIAL.update({"goal_check": claude_goal_job, "review_notes": claude_review_job,
                       "revise_notes": claude_revise_job, "recover_continue": claude_recover_job,
                       "illust_prompt": claude_illust_job, "visual_card": claude_card_job,
                       "consolidate_entry": claude_consolidate_job})


def claude_doc_revise_job(book_id, d, prov, params):
    """Claude Code 通用文件修訂：修訂後的完整文件寫到暫存檔，工作台建立逐段對照（原檔不動）。"""
    rel = str(params.get("rel") or "").replace("\\", "/").lstrip("/")
    if not revision.doc_revisable(rel):
        raise HTTPException(400, "這份文件不支援修訂：%s" % rel)
    full = wrap(lambda: project.safe_path(d, rel))
    if not os.path.isfile(full):
        raise HTTPException(404, "找不到文件：%s" % rel)
    base_text = project.read_text(full)
    draft = layout.STUDIO_REVISIONS + "/docs/" + revision._doc_key(rel) + ".draft.md"
    os.makedirs(os.path.dirname(layout.path(d, draft)), exist_ok=True)
    lang = lang_mod.book_lang(d)
    prompts.set_lang(lang)
    notes = str(params.get("notes") or "").strip()
    prompt = prompts.t(lang, "claude_doc_revise_at", rel=rel, draft=draft,
                       note=(prompts.pack(lang)["author_req"] + notes) if notes else "")
    job = runner_mod.Job(book_id, d, "修訂文件：%s" % rel.rsplit("/", 1)[-1], prompt, provider=prov,
                         meta={"action": "doc_revise", "params": params})

    def after(j):
        p = layout.path(d, draft)
        if not os.path.isfile(p):
            raise RuntimeError("Claude 沒有產出修訂稿（%s）。" % draft)
        new_text = project.read_text(p)
        os.remove(p)
        rec = revision.save_doc_revision(d, rel, base_text, new_text, notes, j.result or "", prov.get("id"))
        n = sum(1 for b in revision.diff_blocks_full(base_text, rec["new_text"]) if b["type"] == "change")
        j.result = prompts.t(lang, "doc_revise_ready") + "\n\n" + (j.result or "")
        j.emit("result", text=j.result)
    job.after = after
    return job


CLAUDE_SPECIAL.update({"doc_revise": claude_doc_revise_job})


@app.get("/api/actions")
def get_actions():
    cat = actions.catalog()
    for a in cat:
        a["native"] = a["id"] in native.NATIVE_ACTIONS
    return cat


# ---------------------------------------------------------------------------
# 書架
# ---------------------------------------------------------------------------
SUGGESTED_LIBRARY = os.path.join(os.path.expanduser("~"), "Documents", "小說")  # literal-ok: 建議的書庫位置（使用者自己的資料夾）


@app.get("/api/books")
def books():
    lib = CONFIG.get("library")
    items = project.list_books(lib)
    if lib and os.path.isdir(lib):
        for b in items:
            if b.get("is_book") and not b.get("needs_migration"):
                cov = illust.cover_info(os.path.join(lib, b["id"]))
                if cov:
                    b["cover"] = cov["path"]
                    b["cover_mtime"] = cov["mtime"]
    return {"library": lib, "exists": os.path.isdir(lib or ""), "books": items,
            "suggested": SUGGESTED_LIBRARY, "suggested_exists": os.path.isdir(SUGGESTED_LIBRARY),
            "shared_needs_migration": migrate.library_needs_migration(lib)}


# ---------------------------------------------------------------------------
# 格式移轉（v3）：舊書要先轉換才能開；共用資料夾另外轉
# ---------------------------------------------------------------------------
def _migrate_view(d, r):
    """移轉結果給前端：路徑改成書內相對路徑。"""
    out = dict(r)
    for k in ("backup", "report"):
        if out.get(k):
            out[k] = os.path.relpath(out[k], d).replace(os.sep, "/")
    return out


@app.post("/api/books/{book_id}/migrate")
async def migrate_book(book_id: str, req: Request):
    body = await req.json() if (await req.body()) else {}
    dry = bool(body.get("dry_run"))
    d = book_dir(book_id, allow_old=True)
    if not dry:
        _guard_book(book_id)
    r = _migrate_view(d, wrap(lambda: migrate.migrate(d, dry_run=dry)))
    try:
        r["library"] = migrate.migrate_library(CONFIG.get("library"), dry_run=dry)
    except project.ProjectError as e:
        r["library_error"] = str(e)
    return r


@app.post("/api/library/migrate")
async def migrate_shared(req: Request):
    body = await req.json() if (await req.body()) else {}
    lib = CONFIG.get("library")
    if not lib or not os.path.isdir(lib):
        raise HTTPException(400, "書庫資料夾不存在，請先在設定中指定。")
    return {"library": wrap(lambda: migrate.migrate_library(lib, dry_run=bool(body.get("dry_run"))))}


# ---------------------------------------------------------------------------
# 選資料夾／檔案（只列名稱，不讀檔案內容；服務只開在本機）
# ---------------------------------------------------------------------------
def _fs_roots():
    home = os.path.expanduser("~")
    roots = [("使用者資料夾", home)]
    for name, sub in (("文件", "Documents"), ("桌面", "Desktop"), ("下載", "Downloads")):
        p = os.path.join(home, sub)
        if os.path.isdir(p):
            roots.append((name, p))
    roots.append(("工作台資料夾", HERE))
    if os.name == "nt":
        import string
        for L in string.ascii_uppercase:
            d = L + ":\\"
            if os.path.exists(d):
                roots.append((L + ":", d))
    else:
        roots.append(("/", "/"))
    return [{"name": n, "path": p} for n, p in roots]


@app.get("/api/fs/list")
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


@app.post("/api/fs/mkdir")
async def fs_mkdir(req: Request):
    body = await req.json()
    base = os.path.abspath(os.path.expanduser(body.get("path") or ""))
    name = (body.get("name") or "").strip()
    if not os.path.isdir(base) or not name or re.search(r'[\\/:*?"<>|]', name):
        raise HTTPException(400, "資料夾名稱不合法")
    d = os.path.join(base, name)
    os.makedirs(d, exist_ok=True)
    return {"path": d}


@app.post("/api/books")
async def new_book(req: Request):
    body = await req.json()
    lib = CONFIG.get("library")
    if not lib:
        raise HTTPException(400, "請先設定書庫資料夾")
    mode = str(body.get("mode") or "interview").strip()
    if mode not in ("interview", "skeleton"):
        raise HTTPException(400, "開書方式不對")
    ref = (body.get("ref") or "").strip()
    if mode == "skeleton" and not ref:
        raise HTTPException(400, "用參考書骨架直接開書，要先選一本參考書")
    prov = get_provider(body.get("provider"))
    if mode == "skeleton" and prov.get("type") == "claude_code":
        raise HTTPException(400, "用骨架直接開書要走 API 的執行者（Claude Code 不行），請先切換執行者。")
    os.makedirs(lib, exist_ok=True)
    d = wrap(lambda: project.create_book(lib, body.get("name", "")))
    name = os.path.basename(d)
    lang_mod.set_book_lang(d, body.get("lang"))   # 先記下這本書的語言，開書訪談的指令與之後的所有提示詞才會用對的語言
    if mode == "skeleton":            # 先把空白範本建好，之後套用骨架時才有檔案可備份、覆寫
        wrap(lambda: native_files.ensure_skeleton(d, PLUGIN_DIR))
    seeded = []
    if ref:                          # 參考書（P6）：把它的風格指標與章節結構補進新書，全程不呼叫模型
        try:
            ref_dir = book_dir(ref)
            prompts.set_lang(lang_mod.book_lang(ref_dir))
            fp = fingerprint.build(ref_dir)          # 指紋很貴（大書 10 秒以上）：只算一次，DNA 直接重用
            seeded = spawn.seed(d, name, fp, sdna.build(ref_dir, fp), source=ref)
        except Exception as e:       # 參考書讀不到不該讓「開新書」失敗
            print("（參考書 seed 失敗：%s）" % e, flush=True)
        finally:
            prompts.set_lang(lang_mod.book_lang(d))
    mounted_kbs = []
    cs_kb_ids = [str(x).strip() for x in (body.get("cs_kbs") or []) if str(x).strip()]
    cs_kb_mode = "clone" if str(body.get("cs_kb_mode") or "mount").strip() == "clone" else "mount"
    for cs_id in cs_kb_ids:
        try:
            item = kb.clone_cs_kb(d, cs_id) if cs_kb_mode == "clone" else kb.mount_cs_kb(d, cs_id)
            mounted_kbs.append(item.get("name") or cs_id)
        except Exception as e:
            print("（參考知識庫掛載失敗 %s：%s）" % (cs_id, e), flush=True)
    job = None
    if mode != "skeleton" and body.get("start_setup", True):
        params = {"idea": body.get("idea", "")}
        title, prompt = actions.build("setup_new", params, name, lang=lang_mod.book_lang(d))
        job = RUNNER.start(runner_mod.Job(name, d, title, prompt,
                                          meta={"action": "setup_new", "params": params,
                                                "provider_type": prov.get("type")},
                                          provider=prov))
    return {"id": name, "job": job.to_dict() if job else None, "seeded": seeded,
            "mounted_kbs": mounted_kbs, "mode": mode}


@app.get("/api/kb/cs")
def list_cs_kbs():
    """列出 Chat Studio 的知識庫（開新書彈窗進階選項用）。"""
    return {"cs_kbs": kb.list_cs_kbs()}


SPINOFF_TASKS = {}
SPINOFF_LOCK = threading.Lock()
SPINOFF_KEEP = 20


def _spinoff_put(tid, state):
    with SPINOFF_LOCK:
        SPINOFF_TASKS[tid] = state
        while len(SPINOFF_TASKS) > SPINOFF_KEEP:
            SPINOFF_TASKS.pop(next(iter(SPINOFF_TASKS)))


def _spinoff_get(tid):
    with SPINOFF_LOCK:
        st = SPINOFF_TASKS.get(tid)
        return dict(st) if st else None


@app.post("/api/books/{book_id}/spinoff")
async def spinoff_start(book_id: str, req: Request):
    """開始用參考書產生故事骨架（背景執行；用 GET …/spinoff/{task} 看進度）。"""
    d = book_dir(book_id)
    body = await req.json()
    source = (body.get("source") or "").strip()
    if not source:
        raise HTTPException(400, "請先選一本參考書")
    src = book_dir(source)
    if os.path.normpath(src) == os.path.normpath(d):
        raise HTTPException(400, "參考書不能是同一本")
    prov = get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "產生骨架要走 API 的執行者（Claude Code 不行），請在右側面板上方切換。")
    note = (body.get("note") or "").strip()
    apply = bool(body.get("apply"))
    fill_missing = bool(body.get("fill_missing"))
    if apply:
        # 「用骨架直接開書」只給還沒有 CLAUDE.md 的新書；已經有專案的書要走 fill_missing（只補缺、不覆蓋既有）。
        p = os.path.join(d, "CLAUDE.md")
        if os.path.isfile(p) and not fill_missing:
            try:
                old = project.read_text(p)
            except OSError:
                old = ""
            if "用參考書骨架直接開書" not in old:
                raise HTTPException(409, "這本書已經是專案，不能用『直接開書』覆蓋；重套骨架請帶 fill_missing（只補缺、不覆蓋）。")
        wrap(lambda: native_files.ensure_skeleton(d, PLUGIN_DIR))
    tid = secrets.token_hex(8)
    state = {"id": tid, "book": book_id, "status": "running", "stage": "排隊中…",
             "error": "", "result": None, "started": time.time()}
    _spinoff_put(tid, state)

    def run():
        try:
            lang = lang_mod.book_lang(d)
            prompts.set_lang(lang)
            data = spinoff.generate(prov, src, note, lang=lang, progress=lambda msg: state.update(stage=msg))
            rel = spinoff.save(d, data)
            applied = (spinoff.apply_new(d, data, title=book_id, lang=lang, source=source, fill_missing=fill_missing)
                       if apply else None)
            state.update(status="done", stage="完成",
                         result={"draft": rel, "preview": spinoff.show(data),
                                 "guard": data.get("guard") or {}, "applied": applied})
        except SystemExit as e:
            state.update(status="error", error=str(e))
        except providers.ProviderError as e:
            state.update(status="error", error="模型回覆有問題：%s" % e)
        except project.ProjectError as e:
            state.update(status="error", error="套用失敗：%s" % e)
        except Exception as e:      # 背景執行緒：不要讓例外默默消失
            state.update(status="error", error="產生失敗：%s" % e)
        finally:
            prompts.set_lang(lang_mod.book_lang(d))

    threading.Thread(target=run, daemon=True).start()
    return {"task": tid, "stage": state["stage"]}


@app.get("/api/books/{book_id}/spinoff/{task_id}")
def spinoff_status(book_id: str, task_id: str):
    st = _spinoff_get(task_id)
    if not st or st.get("book") != book_id:
        raise HTTPException(404, "找不到這個骨架任務")
    st["elapsed"] = round(time.time() - float(st.get("started") or time.time()), 1)
    st.pop("started", None)
    return st


@app.get("/api/books/{book_id}/drift")
def drift_report(book_id: str, from_: int = Query(None, alias="from"), to: int = None, lang: str = "zh-TW"):
    """卷末體檢：本機計算的漂移報告（不呼叫模型）。lang：介面語言（報告只在頁面上給作者看）。"""
    d = book_dir(book_id)
    prompts.set_lang(lang_mod.book_lang(d))
    info = drift.drift(d, from_, to)
    ui = lang if lang in drift.T else "zh-TW"
    fs = drift.findings(info, ui)
    return {"report": drift.report_md(d, info, lang=ui), "findings": fs,
            "range": info["range"], "count": len(fs)}


@app.post("/api/books/{book_id}/drift/plan")
async def drift_plan(book_id: str, req: Request):
    """用模型產生「卷綱更新」草稿（只送摘要與卷綱，約 1 次呼叫）。"""
    d = book_dir(book_id)
    body = await req.json()
    a, b = int(body.get("from") or 1), int(body.get("to") or 1)
    prov = get_provider(body.get("provider"))
    if prov.get("type") == "claude_code":
        raise HTTPException(400, "產生卷綱草稿要走 API 的執行者（Claude Code 不行）。")
    prompts.set_lang(lang_mod.book_lang(d))
    info = await run_in_threadpool(drift.drift, d, a, b)
    res = await run_in_threadpool(drift.llm_pass, prov, d, info)
    if res.get("error"):        # 失敗不存草稿：不然「附加」會把失敗訊息寫進卷綱
        return {"plan_md": "", "draft": "", "volume_file": drift.volume_rel(d, b),
                "error": res["error"]}
    text = drift.plan_md(res, a, b)
    notes = []
    rel = drift.save_plan(d, a, b, text, notes=notes)
    return {"plan_md": text, "draft": rel, "volume_file": drift.volume_rel(d, b), "error": "",
            "warnings": notes}


@app.post("/api/books/{book_id}/drift/apply")
async def drift_apply(book_id: str, req: Request):
    """把草稿附加到卷綱（原檔先備份；只附加、不覆蓋）。"""
    d = book_dir(book_id)
    body = await req.json()
    a, b = int(body.get("from") or 1), int(body.get("to") or 1)
    draft = (body.get("draft") or "").strip()
    if not draft:
        raise HTTPException(400, "沒有草稿可以附加")
    p = wrap(lambda: project.safe_path(d, draft))
    if not os.path.isfile(p) or not draft.startswith((layout.CANDIDATES + "/", layout.VOLUME_DRAFTS + "/")):
        raise HTTPException(400, "草稿路徑不對：%s" % draft)
    notes = []
    rel, bak = wrap(lambda: drift.apply_plan(d, b, project.read_text(p), a, b, notes))
    return {"volume_file": rel, "backup": os.path.basename(bak or ""), "warnings": notes}


# ---------------------------------------------------------------------------
# 各語言的示範書：語言 → (demo/ 底下的資料夾, 放進書庫後的名稱)
DEMO_BOOKS = {
    "zh-TW": ("退婚之後", "退婚之後（示範）"),
    "en": ("en_TheLanternRoad", "The Lantern Road (Demo)"),
    "ja": ("ja_辺境の薬師と竜の約束", "辺境の薬師と竜の約束（サンプル）"),
}


@app.post("/api/demo")
async def add_demo(req: Request):
    import shutil
    try:
        body = await req.json()
    except Exception:
        body = {}          # 舊版前端不送內容：維持繁中示範書
    lang = lang_mod.normalize((body or {}).get("lang"))
    lib = CONFIG.get("library")
    if not lib:
        raise HTTPException(400, "請先設定書庫資料夾")
    try:
        os.makedirs(lib, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, "書庫資料夾建不起來（%s）：%s。請確認這個路徑存在、而且工作台有寫入權限。"
                            % (lib, e.strerror or e))
    src_name, dst_name = DEMO_BOOKS[lang]
    src = os.path.join(HERE, "demo", src_name)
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


@app.get("/api/books/{book_id}/overview")
def book_overview(book_id: str):
    d = book_dir(book_id)
    ov = project.overview(d, int(CONFIG.get("stale_foreshadow", project.STALE_FORESHADOW_CHAPTERS)), int(CONFIG.get("stale_character", 15)))
    ov["is_book"] = project.is_book(d)
    ov["lang"] = lang_mod.book_lang(d)
    ov["unit"] = lang_mod.count_unit(ov["lang"])      # chars＝字（中日文）、words＝詞（英文）
    wb = wb_check.alerts(d, ov.get("latest") or 0)   # 回寫檢查放在追蹤落後後面、其他提醒前面
    lag = 1 if ov["alerts"] and ov["alerts"][0]["kind"] == "追蹤落後" else 0
    ov["alerts"][lag:lag] = [a for a in wb if a["kind"] == "回寫檢查"]
    ov["alerts"] += [a for a in wb if a["kind"] != "回寫檢查"]
    rv_drafts = sum(len(v) for v in reverse.draft_groups(d).values())
    if rv_drafts and project.list_entries(d, layout.CHARACTERS):
        ov["alerts"].insert(0, {"level": "info", "kind": "設定草稿等你核對", "action": "reverse",
                                "text": "「從正文建立設定」或「整理名詞表」產生了 %d 份草稿，還沒採用或捨棄。" % rv_drafts})
    elif ov.get("latest") and not project.list_entries(d, layout.CHARACTERS) and not project.read_table(d, layout.FORESHADOWING)["rows"]:
        st = reverse.state(d)
        ov["alerts"].insert(0, {"level": "info", "kind": "從正文建立設定", "action": "reverse",
                                "text": ("正文有 %d 章，但還沒有角色與追蹤資料。可以讓 AI 從正文反推設定、大綱與追蹤（先存成草稿）。" % ov["latest"])
                                if not st.get("processed") else "已從正文抽取到第 %d 章%s。" % (
                                    max(st["processed"]), "，草稿等你核對" if any(st["drafts"].values()) else "，還沒跑完")})
    recs = recovery.list_all(d)
    if recs:
        ov["alerts"].insert(0, {"level": "warn", "kind": "恢復稿",
                                "text": "有 %d 份中斷的輸出被保留下來，可以接著寫或捨棄。" % len(recs), "action": "recoveries"})
    rdir = layout.path(d, layout.STUDIO_REVISIONS)
    if os.path.isdir(rdir):
        for f in sorted(os.listdir(rdir)):
            m = __import__("re").match(r"第0*(\d+)章\.json$", f)
            if m:
                ov["alerts"].insert(0, {"level": "info", "kind": "待確認修訂",
                                        "text": "第%s章有修訂等你逐段確認。" % m.group(1), "chapter": int(m.group(1)), "tab": "revision"})
    run = RUNNER.running_for(book_id)
    ov["running"] = run.to_dict() if run else None
    # 開書前段與卷層：六步進度、下一步、卷進度、初始設定、訪談狀態
    # （判定在 studio/setup_flow.py，總覽與面板共用）
    ov["steps"] = setup_flow.steps(d)
    ov["next_step"] = setup_flow.next_step(d)
    ov["volume"] = setup_flow.volume_state(d)
    ov["initial_setup"] = setup_flow.settings_state(d)
    ov["setup"] = setup_flow.interview_state(d, run)
    return ov


@app.get("/api/books/{book_id}/setup_report")
def setup_report(book_id: str, job: str = ""):
    """開書報告：三份核心檔案是程式實際檢查的結果，不是模型自述。"""
    d = book_dir(book_id)
    meta = {}
    if job:
        found = RUNNER.get(job) or runner_mod.load_job_file(d, job)
        if found is not None:
            meta = (found.get("meta") if isinstance(found, dict) else found.meta) or {}
    rep = setup_flow.report(d, meta)
    rep["claude_mode"] = ((meta.get("provider_type") or "") == "claude_code")
    rep["job"] = job
    return rep


@app.post("/api/books/{book_id}/lang")
async def set_book_language(book_id: str, req: Request):
    d = book_dir(book_id)
    _guard_book(book_id)
    body = await req.json()
    lang = lang_mod.set_book_lang(d, body.get("lang"))
    return {"lang": lang, "unit": lang_mod.count_unit(lang)}


@app.post("/api/books/{book_id}/setup-answers/clear")
def book_setup_answers_clear(book_id: str):
    """重新開始訪談：清掉上次訪談存下來、供中斷續答重用的答案。"""
    d = book_dir(book_id)
    native_files.clear_setup_answers(d)
    return {"ok": True}


@app.get("/api/books/{book_id}/chapters")
def book_chapters(book_id: str):
    d = book_dir(book_id)
    rows = project.scan_chapters(d)
    covers = illust.chapter_covers(d)
    if covers:
        for r in rows:
            c = covers.get(r["no"])
            if c:
                r["cover"] = c
    return rows


@app.get("/api/books/{book_id}/bible")
def book_bible(book_id: str):
    d = book_dir(book_id)
    data = project.bible(d)
    # 反推草稿不併進「bible/drafts」清單（語意不同），只給張數讓草稿分頁顯示提示卡。
    data["reverse_drafts"] = sum(len(v) for v in reverse.draft_groups(d).values())
    return data


@app.get("/api/books/{book_id}/drafts")
def book_drafts(book_id: str):
    """草稿轉正式（程式化）：每份草稿的目標路徑與同名衝突。"""
    d = book_dir(book_id)
    return JSONResponse({"drafts": promote.plan(d)}, headers={"Cache-Control": "no-store"})


@app.post("/api/books/{book_id}/drafts/promote")
async def book_drafts_promote(book_id: str, req: Request):
    """把勾選的草稿搬到正式資料夾（程式寫 status: canon）；同名衝突不覆蓋，除非 overwrite=true。"""
    d = book_dir(book_id)
    body = await req.json()
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再轉正式。")
    files = body.get("files")
    if files is not None and not isinstance(files, (list, str)):
        raise HTTPException(400, "files 要是清單")
    res = wrap(lambda: promote.promote(d, files, bool(body.get("overwrite"))))
    try:
        bible_index.rebuild(d)
    except Exception:
        pass
    return res


@app.get("/api/books/{book_id}/backups")
def book_backups(book_id: str):
    """.studio/backup 的備份清單（新→舊）＋子資料夾（illust、反推備份等）。"""
    d = book_dir(book_id)
    return JSONResponse(wrap(lambda: backups.list_backups(d)), headers={"Cache-Control": "no-store"})


@app.get("/api/books/{book_id}/backups/detail")
def book_backup_detail(book_id: str, name: str):
    """一份備份的內容與（對目前目標檔的）逐段差異。"""
    d = book_dir(book_id)
    return wrap(lambda: backups.detail(d, name))


@app.post("/api/books/{book_id}/backups/restore")
async def book_backup_restore(book_id: str, req: Request):
    """還原一份備份：先備份目前的目標檔，再原子寫回。"""
    d = book_dir(book_id)
    body = await req.json()
    name = str(body.get("name") or "")
    target = str(body.get("target") or "")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再還原。")
    return wrap(lambda: backups.restore(d, name, target))


@app.post("/api/books/{book_id}/bible/delete")
async def book_bible_delete(book_id: str, req: Request):
    """刪除設定集的一個檔案：不永久刪除，移到 .studio/trash/，再重建索引。"""
    d = book_dir(book_id)
    body = await req.json()
    rel = str(body.get("path") or "").strip().replace("\\", "/")
    allowed = (layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/", layout.BIBLE_DRAFTS + "/")
    if not rel or ".." in rel.split("/") or not any(rel.startswith(p) for p in allowed):
        raise HTTPException(400, "只能刪除設定集裡的角色、勢力、世界觀或草稿。")
    p = wrap(lambda: project.safe_path(d, rel))
    if not os.path.isfile(p):
        raise HTTPException(404, "找不到這個設定檔")
    trash = layout.path(d, layout.STUDIO_TRASH)
    os.makedirs(trash, exist_ok=True)
    cat = rel.split("/")[1] if len(rel.split("/")) > 2 else "設定"  # literal-ok: 顯示用分類名
    base = "%s_%s_%s" % (time.strftime("%Y%m%d-%H%M%S"), cat, os.path.basename(p))
    dst = os.path.join(trash, base)
    i = 2
    while os.path.exists(dst):
        dst = os.path.join(trash, "%s_%d.md" % (os.path.splitext(base)[0], i))
        i += 1
    try:
        os.replace(p, dst)
    except OSError as e:
        raise HTTPException(400, "刪除失敗：%s" % e)
    warn = ""
    try:
        bible_index.rebuild(d)
    except Exception as e:  # 索引是產生物，重建失敗不影響刪除
        warn = "索引重建失敗：%s" % e
    return {"deleted": rel, "moved_to": project.rel_of(d, dst), "warning": warn}


@app.get("/api/books/{book_id}/outline")
def book_outline(book_id: str):
    return JSONResponse(project.outline_files(book_dir(book_id)), headers={"Cache-Control": "no-store"})


@app.get("/api/books/{book_id}/volumes")
def book_volumes(book_id: str):
    """卷先行的狀態：正式卷綱、草稿、下一個卷號與建議起始章。"""
    d = book_dir(book_id)
    vols = volume.list_volumes(d)
    _idx = upstream.Index(d)
    for _v in vols:
        _c = _idx.check(_v["rel"])
        _v["stale"] = bool(_c and _c["stale"])
    data = {"volumes": vols, "drafts": volume.drafts(d),
            "plans": volume.plan_drafts(d), "revisions": volume.revisions(d),
            "next": volume.next_no(d), "from": volume.next_start(d)}
    # 草稿一產生就要看得到：不要讓瀏覽器拿舊的卷況
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@app.post("/api/books/{book_id}/volumes/adopt")
async def book_volume_adopt(book_id: str, req: Request):
    """採用卷綱草稿：搬到正式卷綱、狀態改「已確認」。"""
    _guard_book(book_id)
    d = book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    res = wrap(lambda: volume.adopt(d, no))
    return {"rel": res["rel"], "warnings": res["warnings"],
            "volumes": volume.list_volumes(d), "drafts": volume.drafts(d)}


@app.get("/api/books/{book_id}/volumes/revision/{no}")
def book_volume_revision(book_id: str, no: int):
    """修訂草稿與正式卷綱的 diff（給作者看過再套用）。"""
    d = book_dir(book_id)
    info = wrap(lambda: volume.revision_info(d, no))
    if not info:
        raise HTTPException(404, "找不到這一卷的修訂草稿")
    return info


@app.post("/api/books/{book_id}/volumes/revision/apply")
async def book_volume_revision_apply(book_id: str, req: Request):
    """套用修訂草稿：備份正式卷綱、狀態改「已確認」、同步全書大綱，刪掉草稿。"""
    d = book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    choices = body.get("choices") if isinstance(body.get("choices"), dict) else None
    res = wrap(lambda: volume.apply_revision(d, no, choices))
    return {"rel": res["rel"], "warnings": res["warnings"],
            "volumes": volume.list_volumes(d), "revisions": volume.revisions(d)}


@app.post("/api/books/{book_id}/volumes/outline-sync")
async def book_volume_outline_sync(book_id: str, req: Request):
    """把已採用的卷綱重新同步進全書大綱（補卷契約；只補不覆蓋）。"""
    d = book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("volume"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少卷號")
    warnings = wrap(lambda: volume.sync_outline(d, no))
    return {"warnings": warnings, "volumes": volume.list_volumes(d)}


@app.get("/api/books/{book_id}/card-check")
def book_card_check(book_id: str, from_: int = Query(None, alias="from"), to: int = None):
    """章綱體檢：拿角色設定回頭對章綱（正文還沒寫就先抓劇透）。"""
    d = book_dir(book_id)
    a, b = int(from_ or 1), int(to or from_ or 1)
    a, b = min(a, b), max(a, b)
    rows = wrap(lambda: upcheck.findings(d, a, b, cards=True))
    return {"range": [a, b], "findings": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# Block 1：上游 stale、章綱核可、孤兒章綱、通用文件修訂
# ---------------------------------------------------------------------------
@app.get("/api/books/{book_id}/stale")
def book_stale(book_id: str):
    d = book_dir(book_id)
    idx = upstream.Index(d)
    out = []
    for rel in upstream.all_rels(d):
        chk = idx.check(rel)
        if chk:
            out.append({k: chk[k] for k in ("rel", "kind", "stale", "recorded", "current")})
    return JSONResponse({"items": out}, headers={"Cache-Control": "no-store"})


@app.post("/api/books/{book_id}/stale/ack")
async def book_stale_ack(book_id: str, req: Request):
    """作者按「維持現狀」：把目前的上游雜湊記成新基準（先備份原檔）。"""
    d = book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    if not upstream.kind_of(rel):
        raise HTTPException(400, "這份文件不在上游雜湊追蹤範圍內")
    wrap(lambda: project.safe_path(d, rel))
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再改。")
    return wrap(lambda: upstream.ack(d, rel))


@app.post("/api/books/{book_id}/cards/approve")
async def book_cards_approve(book_id: str, req: Request):
    """核可章綱：status → approved（省略 nos＝全部章綱）。"""
    d = book_dir(book_id)
    body = await req.json()
    nos = body.get("nos")
    if nos is not None and not isinstance(nos, list):
        raise HTTPException(400, "nos 要是章號清單")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再改章綱狀態。")
    return wrap(lambda: cards.approve(d, nos))


@app.post("/api/books/{book_id}/cards/orphan/remove")
async def book_orphan_card_remove(book_id: str, req: Request):
    """孤兒章綱一鍵移到備份（先備份、再移除正式檔）。"""
    d = book_dir(book_id)
    body = await req.json()
    try:
        no = int(body.get("no"))
    except (TypeError, ValueError):
        raise HTTPException(400, "缺少章號")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再移章綱。")
    if not any(x["no"] == no for x in cards.orphans(d)):
        raise HTTPException(400, "第%d章的章綱不在孤兒章綱清單裡" % no)
    return wrap(lambda: cards.move_to_backup(d, no))


@app.get("/api/books/{book_id}/doc-revision")
def book_doc_revision(book_id: str, rel: str = ""):
    d = book_dir(book_id)
    if not rel:
        return {"pending": revision.pending_doc_revisions(d)}
    rel = rel.replace("\\", "/").lstrip("/")
    rec = revision.load_doc_revision(d, rel)
    if not rec:
        return {"revision": None}
    for k in ("base_text", "new_text"):
        rec.pop(k, None)
    return {"revision": rec}


@app.post("/api/books/{book_id}/doc-revision/apply")
async def book_doc_revision_apply(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    choices = body.get("choices") or {}
    if not isinstance(choices, dict):
        raise HTTPException(400, "choices 格式錯誤")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等任務結束再套用。")
    return wrap(lambda: revision.apply_doc_revision(d, rel, choices))


@app.post("/api/books/{book_id}/doc-revision/discard")
async def book_doc_revision_discard(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    rel = str(body.get("rel") or "").replace("\\", "/").lstrip("/")
    wrap(lambda: revision.discard_doc_revision(d, rel))
    return {"ok": True}


@app.get("/api/books/{book_id}/tracking")
def book_tracking(book_id: str):
    d = book_dir(book_id)
    cs_dir = layout.path(d, layout.CHARACTER_STATES)
    chars = project.list_entries(d, layout.CHARACTER_STATES) if os.path.isdir(cs_dir) else []
    for c in chars:
        fm, _ = project.split_frontmatter(project.read_text(os.path.join(d, c["file"])))
        c["last"] = fmkeys.ch_disp(fm.get("last_appearance"))
        c["updated_to"] = fmkeys.ch_disp(fm.get("updated_through"))
    ov = project.overview(d)
    return {
        "foreshadow": tables.read(d, "foreshadow", layout.FORESHADOWING),
        "timeline": tables.read(d, "timeline", layout.TIMELINE),
        "glossary": tables.read(d, "glossary", layout.GLOSSARY),
        "reader": tables.read(d, "reader", tracking.RP_FILE),
        "reader_draft": tables.read(d, "reader", tracking.RP_DRAFT),
        "relations": tables.read(d, "relations", relations.FILE),
        "relations_draft": tables.read(d, "relations", relations.DRAFT),
        "relations_graph": relations.graph_data(d),
        "characters": chars,
        "latest": ov["latest"],
        "stale_foreshadow": int(CONFIG.get("stale_foreshadow", project.STALE_FORESHADOW_CHAPTERS)),
    }


@app.get("/api/books/{book_id}/reverse")
def reverse_info(book_id: str, provider: str = None, upto: int = 0):
    """從正文建立設定：目前進度、草稿、費用估算。"""
    d = book_dir(book_id)
    prov = get_provider(provider)
    st = reverse.state(d)
    return {"state": st, "estimate": reverse.estimate(d, prov, upto or None),
            "has_settings": bool(project.list_entries(d, layout.CHARACTERS)) or bool(project.read_table(d, layout.FORESHADOWING)["rows"])}


@app.get("/api/books/{book_id}/reverse/diff")
def reverse_diff(book_id: str, group: str = "", rel: str = ""):
    """一份反推草稿和它會動到的正式檔的逐段差異（採用前的對照視窗）。"""
    d = book_dir(book_id)
    return wrap(lambda: reverse.diff_group(d, group, rel))


@app.get("/api/books/{book_id}/reverse/cards")
def reverse_cards(book_id: str):
    """已採用的反推章綱清單（大綱頁唯讀對照用）。"""
    return {"cards": reverse.chapter_cards(book_dir(book_id))}


@app.post("/api/books/{book_id}/reverse/{op}")
async def reverse_op(book_id: str, op: str, req: Request):
    d = book_dir(book_id)
    body = await req.json() if (req.headers.get("content-type") or "").startswith("application/json") else {}
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束。")
    if op == "adopt":
        r = wrap(lambda: reverse.adopt(d, body.get("group"), body.get("mode"), body.get("files")))
        wrap(lambda: contract.ensure(d))      # 拆書採用之後就有資料可以立續寫合約了（已存在且章數沒變就不動）
        return r
    if op == "discard":
        return wrap(lambda: reverse.discard(d, body.get("group")))
    if op == "reset":
        reverse.reset(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


@app.get("/api/books/{book_id}/contract")
def contract_get(book_id: str):
    """續寫合約：這本書不能違背的事實（唯讀；要重產生用 POST）。"""
    d = book_dir(book_id)
    return {"path": contract.REL, "exists": os.path.isfile(contract.path(d)), "text": contract.text(d)}


@app.post("/api/books/{book_id}/contract")
async def contract_build(book_id: str, req: Request):
    d = book_dir(book_id)
    try:
        body = await req.json() if (req.headers.get("content-type") or "").startswith("application/json") else {}
    except ValueError:
        body = {}
    notes = []
    rel = wrap(lambda: contract.ensure(d, force=bool((body or {}).get("force")), notes=notes))
    return {"path": contract.REL, "changed": bool(rel), "text": contract.text(d), "warnings": notes}


@app.get("/api/books/{book_id}/search")
def book_search(book_id: str, q: str = "", scopes: str = ""):
    """前文全文搜尋（本機，不用模型）。scopes：manuscript,candidates,outline,bible,tracking（舊的中文 ID 也接受）。"""
    return search.search(book_dir(book_id), q, [s for s in scopes.split(",") if s] or None)


def _replace_args(body):
    return dict(find=str(body.get("find") or ""), repl=str(body.get("replace") or ""),
                scopes=[s for s in (body.get("scopes") or []) if s] or None,
                regex=bool(body.get("regex")), loose=bool(body.get("loose")), case=body.get("case", True) is not False)


@app.post("/api/books/{book_id}/replace/preview")
async def book_replace_preview(book_id: str, req: Request):
    """進階搜尋與取代：列出每一處會換成什麼（不寫檔）。"""
    body = await req.json()
    return wrap(lambda: search.replace_preview(book_dir(book_id), **_replace_args(body)))


@app.post("/api/books/{book_id}/replace/apply")
async def book_replace_apply(book_id: str, req: Request):
    """只換勾選的位置；預覽之後被改過的檔案會跳過。每次都留一份原檔，可以復原。"""
    body = await req.json()
    return wrap(lambda: search.replace_apply(book_dir(book_id), selected=body.get("selected") or {},
                                             hashes=body.get("hashes") or {}, **_replace_args(body)))


@app.get("/api/books/{book_id}/replace/history")
def book_replace_history(book_id: str):
    return {"items": search.replace_history(book_dir(book_id))}


@app.post("/api/books/{book_id}/replace/undo")
async def book_replace_undo(book_id: str, req: Request):
    body = await req.json()
    return wrap(lambda: search.replace_undo(book_dir(book_id), str(body.get("id") or "")))


# ---------------------------------------------------------------------------
# 本書外部參考知識庫（開同人／考據／掛載或 Clone Chat Studio 知識庫）
# ---------------------------------------------------------------------------
@app.get("/api/books/{book_id}/kb")
def book_kb_list(book_id: str):
    d = book_dir(book_id)
    return {
        "items": kb.list_all(d),
        "cs_kbs": kb.list_cs_kbs(),
        "supported_ext": sorted(kb.SUPPORTED),
    }


@app.post("/api/books/{book_id}/kb")
async def book_kb_create(book_id: str, req: Request):
    body = await req.json()
    try:
        item = kb.create(book_dir(book_id), body.get("name", ""), body.get("description", ""))
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


@app.put("/api/books/{book_id}/kb/{kb_id}")
async def book_kb_update(book_id: str, kb_id: str, req: Request):
    body = await req.json()
    try:
        item = kb.update(book_dir(book_id), kb_id, body or {})
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


@app.delete("/api/books/{book_id}/kb/{kb_id}")
def book_kb_delete(book_id: str, kb_id: str):
    try:
        kb.delete(book_dir(book_id), kb_id)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/books/{book_id}/kb/{kb_id}/upload")
async def book_kb_upload(book_id: str, kb_id: str, req: Request):
    filename = req.headers.get("X-Filename") or "upload.txt"
    data = await req.body()
    try:
        name = kb.add_upload(book_dir(book_id), kb_id, filename, data)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"name": name, "size": len(data)}


@app.delete("/api/books/{book_id}/kb/{kb_id}/files/{name}")
def book_kb_remove_file(book_id: str, kb_id: str, name: str):
    try:
        kb.remove_upload(book_dir(book_id), kb_id, name)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/books/{book_id}/kb/{kb_id}/index")
async def book_kb_index(book_id: str, kb_id: str, req: Request):
    full = False
    try:
        raw = await req.body()
        if raw:
            full = bool((json.loads(raw) or {}).get("full"))
    except ValueError:
        pass
    try:
        stats = await run_in_threadpool(kb.build_index, book_dir(book_id), kb_id, full)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"stats": stats}


@app.post("/api/books/{book_id}/kb/{kb_id}/import-wiki")
async def book_kb_import_wiki(book_id: str, kb_id: str, req: Request):
    body = await req.json()
    raw_urls = (body or {}).get("urls")
    urls = [l.strip() for l in raw_urls.splitlines() if l.strip()] if isinstance(raw_urls, str) else list(raw_urls or [])
    max_pages = int((body or {}).get("max_pages") or 20)
    reindex = bool((body or {}).get("reindex", True))
    try:
        res = await run_in_threadpool(kb.import_wiki, book_dir(book_id), kb_id, urls, max_pages, reindex)
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return res


@app.get("/api/books/{book_id}/kb/search")
def book_kb_search(book_id: str, q: str = "", ids: str = "", k: int = 5):
    kb_ids = [x for x in ids.split(",") if x] or None
    return {"hits": kb.search(book_dir(book_id), q, top_k=k, kb_ids=kb_ids, only_enabled=False)}


@app.post("/api/books/{book_id}/kb/from-cs")
async def book_kb_from_cs(book_id: str, req: Request):
    body = await req.json()
    cs_id = str((body or {}).get("cs_kb_id") or "").strip()
    mode = str((body or {}).get("mode") or "mount").strip()
    try:
        item = (kb.clone_cs_kb(book_dir(book_id), cs_id) if mode == "clone"
                else kb.mount_cs_kb(book_dir(book_id), cs_id))
    except kb.KBError as e:
        raise HTTPException(400, str(e))
    return {"kb": item}


@app.post("/api/books/{book_id}/tracking/reader/{op}")
def reader_draft_op(book_id: str, op: str):
    d = book_dir(book_id)
    if op == "adopt":
        rel = wrap(lambda: tracking.adopt_reader_draft(d))
        tracking.git_commit(d, "採用讀者認知帳本")
        return {"ok": True, "file": rel}
    if op == "discard":
        tracking.discard_reader_draft(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


@app.post("/api/books/{book_id}/tracking/relations/{op}")
def relations_op(book_id: str, op: str):
    """角色關係表：build＝從角色檔的「## 關係」轉成草稿（不用模型）；adopt／discard＝採用或捨棄草稿。"""
    d = book_dir(book_id)
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束。")
    if op == "build":
        return {"ok": True, "message": wrap(lambda: relations.build_draft(d))}
    if op == "adopt":
        rel = wrap(lambda: relations.adopt_draft(d))
        tracking.git_commit(d, "採用角色關係表")
        return {"ok": True, "file": rel}
    if op == "discard":
        relations.discard_draft(d)
        return {"ok": True}
    raise HTTPException(404, "不支援的操作")


# ---------------------------------------------------------------------------
# 檔案
# ---------------------------------------------------------------------------
@app.get("/api/books/{book_id}/file")
def read_file(book_id: str, path: str):
    d = book_dir(book_id)
    p = wrap(lambda: project.safe_path(d, path))
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    text = project.read_text(p)
    fm, body = project.split_frontmatter(text)
    return {"path": project.rel_of(d, p), "text": text, "frontmatter": fm,
            "fm_view": fmkeys.view(project.split_frontmatter_raw(text)[0]),
            "mtime": os.path.getmtime(p), "chars": project.count_chars(text)}


@app.put("/api/books/{book_id}/file")
async def write_file(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    p = wrap(lambda: project.safe_path(d, body.get("path")))
    if not p.endswith(".md"):
        raise HTTPException(400, "只能編輯 .md 檔案")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再存檔，避免互相覆蓋。")
    if os.path.isfile(p) and body.get("mtime") and abs(os.path.getmtime(p) - float(body["mtime"])) > 0.001:
        raise HTTPException(409, "檔案在你編輯期間被修改過了。請複製你的修改，重新載入後再存。")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    project.write_atomic(p, body.get("text", ""))
    return {"ok": True, "mtime": os.path.getmtime(p)}


@app.get("/api/books/{book_id}/bible/index")
def bible_index_view(book_id: str):
    """設定索引（即時掃描，不寫檔）：設定檔、名詞表、疑似重複。"""
    return bible_index.build(book_dir(book_id))


@app.post("/api/books/{book_id}/bible/index/rebuild")
def bible_index_rebuild(book_id: str):
    """重新產生 bible/_index.md（給 novel-bible skill 先讀）。"""
    d = book_dir(book_id)
    return bible_index.rebuild(d)


@app.post("/api/books/{book_id}/bible/merge")
async def bible_merge(book_id: str, req: Request):
    """把勾選的疑似重複併入保留的那一份。舊檔移到 bible/_merged/，不刪除。"""
    d = book_dir(book_id)
    body = await req.json()
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再合併設定。")
    report = wrap(lambda: bible_index.merge(d, body.get("canonical"), body.get("duplicates") or []))
    bible_index.rebuild(d)
    return report


@app.post("/api/books/{book_id}/bible/category")
async def bible_set_category(book_id: str, req: Request):
    """批次改設定檔的「分類」（世界觀）、「定位」（角色）、「狀態」。先全部檢查，通過才寫入。"""
    d = book_dir(book_id)
    body = await req.json()
    cat = body.get("category")
    role = body.get("role")
    status = body.get("status")
    files = body.get("files") or []
    if cat is None and role is None and status is None:
        raise HTTPException(400, "沒有要改的內容")
    # 介面送中文顯示字或英文 ID 都收（fmkeys 換算），寫回時照檔案格式
    if cat is not None and fmkeys.value_en("category", cat) not in {e for e, _ in fmkeys.VALUES["category"]}:
        raise HTTPException(400, "分類不在固定清單內")
    if role is not None and fmkeys.value_en("role", role) not in {e for e, _ in fmkeys.VALUES["role"]}:
        raise HTTPException(400, "定位不在固定清單內")
    if status is not None and fmkeys.value_en("status", status) not in ("canon", "draft"):
        raise HTTPException(400, "狀態只能是 正式 或 草稿")
    if not isinstance(files, list) or not files:
        raise HTTPException(400, "沒有選取項目")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "Claude 正在處理這本書，請等任務結束再改分類。")
    targets = []
    for rel in files:
        if not isinstance(rel, str):
            raise HTTPException(400, "檔案路徑格式錯誤")
        norm = rel.replace("\\", "/").lstrip("/")
        p = wrap(lambda: project.safe_path(d, norm))
        allowed = (layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/")
        if not norm.startswith(allowed) or not p.endswith(".md") or not os.path.isfile(p):
            raise HTTPException(400, "只能改 bible/characters、bible/factions、bible/world 裡的 .md 檔：" + rel)
        if cat is not None and not norm.startswith(layout.WORLD + "/"):
            raise HTTPException(400, "只有世界觀可以改分類：" + rel)
        if role is not None and not norm.startswith(layout.CHARACTERS + "/"):
            raise HTTPException(400, "只有角色可以改定位：" + rel)
        targets.append(p)
    for p in targets:
        text = project.read_text(p)
        if cat is not None:
            text = project.set_frontmatter_field(text, "category", cat)
        if role is not None:
            text = project.set_frontmatter_field(text, "role", role)
        if status is not None:
            text = project.set_frontmatter_field(text, "status", status)
        native.tracking.backup(d, p, "改分類前")
        project.write_atomic(p, text)
    return {"ok": True, "updated": len(targets)}


@app.post("/api/books/{book_id}/check")
async def check_file(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    p = wrap(lambda: project.safe_path(d, body.get("path")))
    if not os.path.isfile(p):
        raise HTTPException(404, "檔案不存在")
    wl = check_text.load_whitelist(d)
    res = check_text.check_file(p, wl)
    rel = project.rel_of(d, p)
    if rel.startswith((layout.MANUSCRIPT, layout.CANDIDATES)):
        res["問題"] += shared.style_deviation_findings(d, project.read_text(p))
    return res


# ---------------------------------------------------------------------------
# 候選稿
# ---------------------------------------------------------------------------
@app.post("/api/books/{book_id}/candidate/{no}/accept")
def accept(book_id: str, no: int, provider: str = None):
    d = book_dir(book_id)
    _guard_pipeline(book_id)
    prov = get_provider(provider)
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請稍後再採用。")
    path = wrap(lambda: project.accept_candidate(d, no))
    webdav_mod.auto_sync_book_async(HERE, CONFIG, d)
    params = {"chapter": no, "path": path}
    title, prompt = actions.build("accept", params, book_id, lang=lang_mod.book_lang(d))
    job = RUNNER.start(attach_wb_check(runner_mod.Job(book_id, d, title, prompt, meta={"action": "accept", "params": params},
                                                      provider=prov), d, "accept", params, prov))
    return {"path": path, "job": job.to_dict()}


@app.post("/api/books/{book_id}/candidate/{no}/reject")
async def reject(book_id: str, no: int, req: Request):
    d = book_dir(book_id)
    _guard_pipeline(book_id)
    body = await req.json()
    params = {"chapter": no, "note": body.get("note", "")}
    title, prompt = actions.build("reject", params, book_id, lang=lang_mod.book_lang(d))
    try:
        job = RUNNER.start(runner_mod.Job(book_id, d, title, prompt, meta={"action": "reject", "params": params},
                                          provider=get_provider(body.get("provider"))))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"job": job.to_dict()}


@app.post("/api/books/{book_id}/candidate/{no}/discard")
def discard(book_id: str, no: int):
    d = book_dir(book_id)
    wrap(lambda: project.discard_candidate(d, no))
    return {"ok": True}


# ---------------------------------------------------------------------------
# 任務
# ---------------------------------------------------------------------------
def _attach_fidelity(job, d, params):
    """Claude Code 去 AI 味：先記下原稿，結束後做保真檢查（API 模型在 native.act_deslop 裡做）。"""
    try:
        no = int(params.get("chapter"))
    except (TypeError, ValueError):
        return job
    where = (layout.CANDIDATES,) if params.get("candidate") else (layout.MANUSCRIPT,)
    _, before = context.chapter_text(d, no, where)
    if not before:
        return job

    def after(j):
        rel, now = context.chapter_text(d, no, where)
        if now and now != before:
            j.result = (j.result or "") + fidelity.run(d, no, rel, before, now)
            j.emit("result", text=j.result)
    prev = job.after
    job.after = (lambda j: (prev(j), after(j))) if prev else after
    return job


def attach_wb_check(job, d, action, params, prov):
    """Claude Code 回寫追蹤（採用、補齊）結束後，跑本機的回寫檢查，結果接在任務結果後面。
    API 模型在 native._writeback 裡自己跑。"""
    if prov.get("type") != "claude_code" or action not in ("accept", "sync_tracking"):
        return job
    before = tracking.tracked_to(d)

    def after(j):
        if action == "accept":
            nos = [int(params.get("chapter"))]
        else:
            nos = [n for n in sorted(project._scan_dir(layout.path(d, layout.MANUSCRIPT))) if before < n <= tracking.tracked_to(d)]
        add = "".join(wb_check.run(d, n, revision=bool(before and n < before)) for n in nos)
        if add:
            j.result = (j.result or "") + add
            j.emit("result", text=j.result)
    prev = job.after
    job.after = (lambda j: (prev(j), after(j))) if prev else after
    return job


def launch_job(book_id, d, action, params, prov, resume=None, text=None):
    """建立並啟動一個任務（面板按鈕和整章自動流程共用）。失敗時丟 HTTPException。"""
    try:
        if action == "reply":
            title, prompt = "回覆", text or ""
        else:
            title, prompt = actions.build(action, params or {}, book_id, lang=lang_mod.book_lang(d))
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, "參數不完整：%s" % e)
    if not prompt.strip():
        raise HTTPException(400, "指令是空的")
    try:
        if action in CLAUDE_SPECIAL and prov.get("type") == "claude_code":
            return RUNNER.start(CLAUDE_SPECIAL[action](book_id, d, prov, params or {}))
        return RUNNER.start(attach_wb_check(runner_mod.Job(book_id, d, title, prompt, resume=resume, provider=prov,
                                                           meta={"action": action, "params": params or {},
                                                                 "provider_type": prov.get("type")}),
                                            d, action, params or {}, prov))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


def _guard_pipeline(book_id):
    if PIPES.active(book_id):
        raise HTTPException(409, "這本書正在跑整章自動流程，請等它結束或先停止流程。")


@app.post("/api/books/{book_id}/jobs")
async def start_job(book_id: str, req: Request):
    d = book_dir(book_id)
    _guard_pipeline(book_id)
    body = await req.json()
    action = body.get("action", "free")
    resume = body.get("resume")
    if resume not in (None, ""):
        if isinstance(resume, bool) or (isinstance(resume, int) and resume <= 0):
            raise HTTPException(400, "無效的接續任務編號")
        resume = str(resume)
        if not runner_mod.is_valid_job_id(resume):
            raise HTTPException(400, "無效的接續任務編號")
    else:
        resume = None
    prov = get_provider(body.get("provider"))
    if resume and body.get("resume_provider") and body["resume_provider"] != prov["id"]:
        prov = get_provider(body["resume_provider"])   # 接續對話一定用原本的執行者
    params = body.get("params") or {}
    if action in ("write", "chapter_cards") and not str(params.get("from") or "").strip():
        raise HTTPException(400, "請先填「從第幾章」；不要用空白送出，免得寫到第 1 章。")
    return launch_job(book_id, d, action, params, prov, resume=resume, text=params.get("text", "")).to_dict()


# ---------------------------------------------------------------------------
# 整章自動流程
# ---------------------------------------------------------------------------
def _pipe_hooks(book_id, d, prov_id):
    def launch(action, params, pid=None):
        return launch_job(book_id, d, action, params, get_provider(pid or prov_id))
    return {"launch": launch, "cancel": RUNNER.cancel, "checker": check_text,
            "busy": lambda: RUNNER.running_for(book_id) is not None,
            "style_check": lambda: bool(CONFIG.get("pipeline_style_check", True)),
            # 自動駕駛：每 K 章停下來驗「必須修」與「文風」（K=0 表示不檢查）
            "autopilot_every": int(CONFIG.get("autopilot_every") or 0)}


def _pipe_view(book_id, d):
    p = PIPES.get(book_id) or PIPES.restore(book_id, d, _pipe_hooks(book_id, d, CONFIG.get("default_provider")))
    return p.to_dict() if p else None


@app.get("/api/books/{book_id}/pipeline")
def pipeline_get(book_id: str):
    d = book_dir(book_id)
    return {"pipeline": _pipe_view(book_id, d), "steps": [{"key": k, "label": v} for k, v in pipeline.STEPS],
            "fast_steps": [{"key": k, "label": v} for k, v in pipeline.FAST_STEPS],
            "severities": revision.SEVERITIES,
            "defaults": {"severities": CONFIG.get("pipeline_severities") or pipeline.DEFAULT_SEVERITIES,
                         "mode": CONFIG.get("pipeline_mode") or "stop",
                         "profile": CONFIG.get("pipeline_profile") or "full",
                         "write_points_per_call": int(CONFIG.get("write_points_per_call") or 0),
                         "step_providers": CONFIG.get("pipeline_providers") or {}},
            "ai_steps": pipeline.AI_STEPS}


@app.post("/api/books/{book_id}/pipeline")
async def pipeline_start(book_id: str, req: Request):
    d = book_dir(book_id)
    body = await req.json()
    if PIPES.active(book_id):
        raise HTTPException(409, "這本書已經有整章自動流程在執行")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再開始。")
    try:
        a = int(body.get("from"))
        b = int(body.get("to") or a)
    except (TypeError, ValueError):
        raise HTTPException(400, "請輸入章號")
    a, b = min(a, b), max(a, b)
    if a < 1:
        raise HTTPException(400, "章號要從 1 開始")
    if b - a >= 50:
        raise HTTPException(400, "一次最多 50 章")
    raw_prof = body.get("profile")
    profile = raw_prof if raw_prof in ("full", "fast", "turbo") else "full"
    if profile in ("full", "fast") and CONFIG.get("pipeline_profile") != profile:
        CONFIG["pipeline_profile"] = profile
        save_config(CONFIG)
    texts = project._scan_dir(layout.path(d, layout.MANUSCRIPT))
    cands = project._scan_dir(layout.path(d, layout.CANDIDATES))
    if profile != "turbo":
        done = [n for n in range(a, b + 1) if n in texts and n not in cands]
        if done:
            raise HTTPException(400, "這些章節已經定稿了：%s。整章自動流程只處理還沒定稿的章節（已有候選稿的會從核對開始）。"
                                % "、".join("第%d章" % n for n in done))
    prov = get_provider(body.get("provider"))
    mode = body.get("mode") or CONFIG.get("pipeline_mode") or "stop"
    sev = body.get("severities")
    wrap(lambda: contract.ensure(d))     # 開始整章自動流程前，先把續寫合約補到最新章數
    if sev is None:
        sev = CONFIG.get("pipeline_severities") or pipeline.DEFAULT_SEVERITIES
    ids = provider_ids()
    sp = body.get("step_providers")
    if sp is None:
        # 超速文本模式只有單一執行者選單，不套用整章流程的各步驟覆寫，避免蓋掉使用者剛選的引擎
        sp = {} if profile == "turbo" else (CONFIG.get("pipeline_providers") or {})
    missing = [v for v in (sp or {}).values() if v and v not in ids]
    if missing:
        raise HTTPException(400, "步驟指定的執行者不存在：%s，請到設定修改。" % "、".join(missing))
    raw_ppc = body.get("points_per_call")
    ppc = None
    if raw_ppc not in (None, ""):
        try:
            ppc = max(0, int(raw_ppc))
        except (TypeError, ValueError):
            ppc = None
    try:
        p = pipeline.Pipeline.create(book_id, d, _pipe_hooks(book_id, d, prov["id"]), a, b, mode, sev, prov["id"], body.get("note"),
                                     pipeline.clean_step_providers(sp, ids), profile=profile, points_per_call=ppc)
        PIPES.put(p)
    except pipeline.PipelineError as e:
        raise HTTPException(409, str(e))
    p.start()
    return {"pipeline": p.to_dict()}


@app.post("/api/books/{book_id}/pipeline/rewind")
async def pipeline_rewind(book_id: str, req: Request):
    """從某一步重跑：還原到那一步開始前的候選稿，之後的紀錄先備份再清掉，然後開始跑。"""
    d = book_dir(book_id)
    body = await req.json()
    _pipe_view(book_id, d)
    p = PIPES.get(book_id)
    if not p:
        raise HTTPException(404, "沒有流程")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再重跑。")
    try:
        p.rewind(str(body.get("step") or ""), body.get("note") or "")
    except pipeline.PipelineError as e:
        raise HTTPException(400, str(e))
    if body.get("provider"):
        p.s["provider"] = get_provider(body["provider"])["id"]
        if p.s.get("profile") == "turbo":
            p.s["step_providers"] = {}
    p.h = _pipe_hooks(book_id, d, p.s["provider"])
    p.start()
    return {"pipeline": p.to_dict()}


@app.get("/api/books/{book_id}/pipeline/rewind_check")
def pipeline_rewind_check(book_id: str):
    """每一步能不能退回（給流程頁決定要不要顯示按鈕）。"""
    d = book_dir(book_id)
    _pipe_view(book_id, d)
    p = PIPES.get(book_id)
    if not p:
        return {"steps": {}}
    return {"steps": {k: dict(zip(("ok", "why"), p.can_rewind(k))) for k, _ in pipeline.steps_for(p.s.get("profile") or "full")},
            "note_steps": list(pipeline.NOTE_STEPS)}


@app.post("/api/books/{book_id}/pipeline/resume")
async def pipeline_resume(book_id: str, req: Request):
    """從停下來（失敗、停止）的那一步繼續；暫停（每章停）時開始下一章。"""
    d = book_dir(book_id)
    body = await req.json()
    _pipe_view(book_id, d)
    p = PIPES.get(book_id)
    if not p:
        raise HTTPException(404, "沒有可以繼續的流程")
    if p.s["status"] == "running":
        raise HTTPException(409, "流程正在執行")
    if p.s["status"] == "done":
        raise HTTPException(400, "流程已經全部完成")
    if RUNNER.running_for(book_id):
        raise HTTPException(409, "還有任務在執行，請等它結束再繼續。")
    if body.get("provider"):
        p.s["provider"] = get_provider(body["provider"])["id"]
        if p.s.get("profile") == "turbo":
            p.s["step_providers"] = {}
    if body.get("mode") in ("stop", "continue"):
        p.s["mode"] = body["mode"]
    if p.s["status"] == "paused" and p.s["chapter"] > p.s["to"]:
        p.s["to"] = p.s["chapter"]
    p.h = _pipe_hooks(book_id, d, p.s["provider"])
    p.start()
    return {"pipeline": p.to_dict()}


@app.post("/api/books/{book_id}/pipeline/stop")
def pipeline_stop(book_id: str):
    book_dir(book_id)
    p = PIPES.get(book_id)
    if not p or p.s["status"] != "running":
        raise HTTPException(400, "沒有執行中的流程")
    p.stop()
    return {"ok": True}


@app.post("/api/books/{book_id}/pipeline/clear")
def pipeline_clear(book_id: str):
    d = book_dir(book_id)
    p = PIPES.get(book_id)
    if p and p.s["status"] == "running":
        raise HTTPException(409, "流程正在執行，請先停止")
    PIPES.pipes.pop(book_id, None)
    sp = layout.path(d, layout.STUDIO_PIPELINE_CURRENT)
    if os.path.isfile(sp):
        os.remove(sp)
    return {"ok": True}


@app.get("/api/books/{book_id}/jobs")
def job_history(book_id: str):
    d = book_dir(book_id)
    hist = runner_mod.load_history(d)
    run = RUNNER.running_for(book_id)
    if run:
        hist = [run.to_dict()] + [h for h in hist if h["id"] != run.id]
    return hist


@app.get("/api/books/{book_id}/jobs/{job_id}")
def job_detail(book_id: str, job_id: str):
    if not runner_mod.is_valid_job_id(job_id):
        raise HTTPException(400, "無效的任務編號")
    j = RUNNER.get(job_id)
    if j:
        return j.to_dict(True)
    data = runner_mod.load_job_file(book_dir(book_id), job_id)
    if not data:
        raise HTTPException(404, "找不到任務")
    return data


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    return {"ok": RUNNER.cancel(job_id)}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request, since: int = 0):
    job = RUNNER.get(job_id)
    if not job:
        raise HTTPException(404, "任務不在執行中")

    async def gen():
        i = since
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            evs = job.events[i:]
            for ev in evs:
                yield "data: %s\n\n" % json.dumps(ev, ensure_ascii=False)
            i += len(evs)
            if job.status != "running" and i >= len(job.events) and job.ended:
                yield "event: close\ndata: {}\n\n"
                break
            if not evs:
                idle += 1
                if idle % 75 == 0:
                    yield ": ping\n\n"
            else:
                idle = 0
            await asyncio.sleep(0.2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# fekit 面板的任務端點（docs/02_API合約.md 第 4 節；轉接層在 ns_jobs.py）
# ---------------------------------------------------------------------------
def fe_launch_reply(book_id, job, text):
    """Fekit 面板的 reply：一般任務接續同一本書；文風設計接 _shared。"""
    if isinstance(job, dict):
        data = job
    else:
        data = job.to_dict(True)
    meta = data.get("meta") or {}
    if data.get("status") == "running":
        # 有提問在等回覆的狀況已經在 ns_jobs.fe_reply 處理掉了，走到這裡代表沒有 ask 在等
        raise HTTPException(409, "任務還在執行，但目前沒有提問在等回覆。")
    if meta.get("action") == "style_design":
        body = {
            "mode": "revise",
            "name": (meta.get("params") or {}).get("name"),
            "note": text,
            "provider": data.get("provider"),
            "lang": (meta.get("params") or {}).get("lang"),   # 少了它會用錯語言組提示詞
        }
        return start_shared_style(body)      # 把原本 /api/shared/styles/design 的內容抽成這支
    if book_id != data.get("book"):
        raise HTTPException(409, "這個任務不屬於這本書")
    prov = get_provider(data.get("provider"))
    return launch_job(book_id, book_dir(book_id), "reply", {"text": text}, prov,
                      resume=data.get("session_id"), text=text)


ns_jobs.install(app, RUNNER, book_dir, runner_mod.load_history, runner_mod.load_job_file, fe_launch_reply)

# 全站統一本機推論底座與 GPU/VRAM 資源監控中心
from studio import llama_hub as llama_hub_mod  # noqa: E402
llama_hub_mod.set_comfy_url_provider(lambda: illust_cfg().get("comfy_url") or "")
app.include_router(llama_hub_mod.build_router(HERE, lambda: CONFIG))

# 內建小說翻譯模組（獨立 APIRouter，不混入寫作書架與 manuscript/）
from ntrans.router import build_router as build_ntrans_router  # noqa: E402
app.include_router(build_ntrans_router(HERE, lambda: CONFIG.get("library") or "", book_dir))

# 內建看圖說故事模組（共用 llama_hub、主供應商與金鑰，工作區隔離於 <書庫>/_picwrite/）
from picwrite.router import build_router as build_picwrite_router  # noqa: E402
app.include_router(build_picwrite_router(
    HERE,
    lambda: CONFIG.get("library") or "",
    book_dir,
    get_shared_providers=lambda: CONFIG.get("providers") or [],
))

# fekit 的本機保護與頁面權杖（取代原本 app.py 自製的守門中介層）。
# fs=False：/api/fs/list 這支工作台已經有自己的實作，再讓 fekit 掛一次會撞路由。
# allowed_hosts：綁 0.0.0.0 給同一個區網的其他電腦用時，把它的 Host 名稱填進設定才進得來。
fe = fekit_install(app, app_name="novel-studio", fs=False,
                   allowed_hosts=())


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


# ---------------------------------------------------------------------------
# 靜態頁面
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

# fekit 的靜態檔案：只掛 css／fe／vendor 三個子資料夾，py/ 與 fekit.json 不公開
FEKIT_DIR = os.path.join(HERE, "vendor", "fekit")
for _sub in ("css", "fe", "vendor"):
    _dir = os.path.join(FEKIT_DIR, _sub)
    if os.path.isdir(_dir):
        app.mount("/fekit/" + _sub, StaticFiles(directory=_dir), name="fekit-" + _sub)


def layout_script():
    """給前端的兩份對照表（後端是唯一來源）：
    window.LAYOUT：studio/layout.py 的路徑常數（只含字串常數）
    window.NS_IDS：studio/ids.py 的識別值與舊 ID 別名（舊網址、瀏覽器存的舊值換成新 ID 用）"""
    data = {k: v for k, v in layout.all_constants().items() if isinstance(v, str)}
    id_data = {"aliases": ids.aliases_for_frontend(), "valid": {k: list(v) for k, v in ids.VALID.items()}}
    return ("<script>window.LAYOUT = Object.freeze(%s);\nwindow.NS_IDS = %s;</script>\n"
            % (json.dumps(data, ensure_ascii=True, sort_keys=True), json.dumps(id_data, ensure_ascii=True, sort_keys=True)))


@app.get("/")
def index():
    # 程式更新後瀏覽器常拿舊的 app.js：網址加上檔案修改時間，檔案一改就會重新下載
    st = os.path.join(HERE, "static")
    html = project.read_text(os.path.join(st, "index.html"))

    def stamp(m):
        # index.html 裡每個 /static/... 與 /fekit/... 的 src／href 都補上 mtime；找不到檔案就原樣放回。
        url = m.group(2)
        if url.startswith("/static/"):
            fp = os.path.join(st, url[len("/static/"):])
        elif url.startswith("/fekit/"):
            fp = os.path.join(FEKIT_DIR, url[len("/fekit/"):])
        else:
            return m.group(0)
        try:
            v = int(os.path.getmtime(fp))
        except OSError:
            return m.group(0)
        return '%s%s?v=%d"' % (m.group(1), url, v)

    html = re.sub(r'((?:src|href)=")(/(?:static|fekit)/[^"?]+)"', stamp, html)
    # 書的資料夾結構給前端用（studio/layout.py 是唯一來源；v3 結構英文化 P1）
    html = html.replace('<script src="/static/', layout_script() + '<script src="/static/', 1)
    # t2x-suite 傳入的預設介面語言（未設定時不注入，維持瀏覽器偏好或 zh-TW）
    t2x_lang = os.environ.get("T2X_LANG", "").strip()
    if t2x_lang in ("zh-TW", "en", "ja"):
        html = html.replace("<head>", '<head>\n<meta name="fe-default-lang" content="%s">' % t2x_lang, 1)
    # 一次性權杖由 fekit 注入（<meta name="fe-token">／<meta name="fe-app">，前端 fetch 自己帶）
    return HTMLResponse(fe.inject(html), headers={"Cache-Control": "no-cache"})


def serve():
    """實際執行伺服器。要求重新啟動時以 RESTART_CODE 結束，由外層再啟動一次。"""
    global SERVER, RUNNING_PORT
    host = _safe_host(CONFIG.get("host", "127.0.0.1"))
    port = int(CONFIG.get("port", 8765))
    url = "http://%s:%d" % (host, port)
    if "--open-browser" in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    preflight()
    print("小說工作台 %s 已啟動：%s（按 Ctrl+C 結束）" % (VERSION, url), flush=True)
    SERVER = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning",
                                           timeout_graceful_shutdown=3))
    RUNNING_PORT = port
    import signal
    if hasattr(signal, "SIGBREAK"):
        try:
            signal.signal(signal.SIGBREAK, lambda *_: (llama_hub_mod.stop(force_port=True), sys.exit(0)))
        except Exception:
            pass
    try:
        SERVER.run()
    except KeyboardInterrupt:
        return
    finally:
        llama_hub_mod.stop(force_port=True)
    if _restart["requested"]:
        print("重新啟動中……", flush=True)
        sys.exit(RESTART_CODE)


def preflight():
    """啟動時的自我檢查：書庫寫不寫得進去。寫不進去時給能動的解法，而不是等按下快照才炸。

    三種情況要分開講，混在一起會誤導：
    沒設書庫＝第一次啟動的正常狀態；權限不足才是 .venv／工作區限制；其他 OSError 是路徑本身有問題。
    """
    lib = CONFIG.get("library") or ""
    if not lib:
        print("書庫還沒指定：啟動後在書架頁選一個資料夾（第一次啟動的正常狀態）。")
        return False
    try:
        os.makedirs(lib, exist_ok=True)
        probe = os.path.join(lib, ".ns-write-test-%d" % os.getpid())
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except PermissionError as e:
        print("\n" + "=" * 70)
        print("警告：這個 python 沒有權限寫入書庫，寫稿／存設定會失敗。")
        print("  書庫：%s" % lib)
        print("  原因：%s" % e)
        print("  目前用的 python：%s" % sys.executable)
        print("  最常見的原因：用「專案資料夾裡的 .venv」啟動，而書庫在專案外。")
        print("  解法：改用外部虛擬環境啟動——")
        print("    set NS_VENV=C:\\Users\\你\\venvs\\novel-studio")
        print("    start.bat")
        print("=" * 70 + "\n")
        return False
    except OSError as e:
        print("\n" + "=" * 70)
        print("警告：書庫路徑不能用，寫稿／存設定會失敗。")
        print("  書庫：%s" % lib)
        print("  原因：%s" % e)
        print("  怎麼查：這個資料夾存不存在？磁碟機或網路磁碟有沒有連上？")
        print("  解法：在書架頁重新選一個資料夾，或直接改 config.json 的 library。")
        print("=" * 70 + "\n")
        return False


def main():
    if "--serve" in sys.argv:
        return serve()
    # 外層：啟動伺服器子程序；子程序以 RESTART_CODE 結束時再啟動一次
    args = [sys.executable, os.path.abspath(__file__), "--serve"]
    first = "--no-browser" not in sys.argv
    while True:
        proc = subprocess.Popen(args + (["--open-browser"] if first else []))
        first = False
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            try:
                code = proc.wait(timeout=10)
            except (KeyboardInterrupt, subprocess.TimeoutExpired):
                proc.kill()
            code = 0
            break
        if code != RESTART_CODE:
            break
    sys.exit(code if code not in (None, RESTART_CODE) else 0)


if __name__ == "__main__":
    main()
