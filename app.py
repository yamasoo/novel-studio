# -*- coding: utf-8 -*-
"""
小說工作台 Novel Studio
本機網頁介面：管理小說專案，並透過 Claude Code 呼叫 novel-* skills。

啟動：python app.py   （或雙擊 start.bat）
預設網址：http://127.0.0.1:8765
"""
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
import threading
import traceback
import urllib.parse
import webbrowser

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from studio import app_ctx, ids, layout, migrate

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from studio import actions, context, fidelity, forge, illust, lang as lang_mod, project, providers, pipeline, runner as runner_mod, self_update, textguard, tracking, wb_check
from studio.version import VERSION
# vendor/fekit/py 不是 site-packages，先加進 sys.path；要在 from fekit 之前
sys.path.insert(0, os.path.join(HERE, "vendor", "fekit", "py"))
from fekit import install as fekit_install
import ns_jobs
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
    "pipeline_cold_read": False,        # 整章自動流程：審查後加跑「冷讀審稿」（每章多 2 次 AI 呼叫）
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
    "update_channel": "stable",          # 更新通道：stable（Releases）／dev（dev 分支）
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
log = logging.getLogger("novel-studio")

RESOURCE_LOCKS = app_ctx.ResourceLockManager()


def _book_lock_for(book_id):
    """相容舊呼叫端：回傳指定書籍的變更鎖。"""
    return RESOURCE_LOCKS.get("book:" + str(book_id))


def _lock_key_for_path(path):
    """依 API 路徑決定資源鎖鍵，避免同資源並發寫入互相覆蓋。"""
    parts = path.split("/")
    if path.startswith("/api/books/") and len(parts) > 3 and parts[2] == "books" and parts[3]:
        return "book:" + urllib.parse.unquote(parts[3])
    if path.startswith("/api/shared/"):
        return "shared"
    if path.startswith("/api/ntrans/books/") and len(parts) > 4 and parts[4]:
        return "ntrans:" + urllib.parse.unquote(parts[4])
    if path.startswith("/api/picwrite/projects/") and len(parts) > 4 and parts[4]:
        return "picwrite:" + urllib.parse.unquote(parts[4])
    return None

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
# 重新啟動
# ---------------------------------------------------------------------------
SERVER = None          # 由 serve() 設定的 uvicorn.Server
RUNNING_PORT = None
RESTART_CODE = 75
UPDATE_CODE = 42
_restart = {"requested": False, "update": False}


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


def _guard_book(book_id):
    if RUNNER.running_for(book_id) or PIPES.active(book_id):
        raise HTTPException(409, "這本書有任務或自動流程在執行，請等它結束再套用。")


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


# ---------------------------------------------------------------------------
# 路由模組（依原本 app.py 的定義順序 include，確保路由匹配順序不變）
# ---------------------------------------------------------------------------
from studio.routers import (  # noqa: E402
    system as system_router,
    chapters as chapters_router,
    export as export_router,
    promo as promo_router,
    shared as shared_router,
    books as books_router,
    illust as illust_router,
    cards as cards_router,
    outline as outline_router,
    bible as bible_router,
    kb as kb_router,
    files as files_router,
    jobs as jobs_router,
)

_APP = sys.modules[__name__]
APP_CTX = app_ctx.AppContext.from_module(_APP)
app.state.ctx = APP_CTX
app.include_router(system_router.build_router(APP_CTX))
app.include_router(chapters_router.build_review_router(APP_CTX))
app.include_router(export_router.build_router(APP_CTX))
app.include_router(promo_router.build_router(APP_CTX))
app.include_router(system_router.build_restart_router(APP_CTX))
app.include_router(shared_router.build_router(APP_CTX))
app.include_router(books_router.build_import_router(APP_CTX))
app.include_router(illust_router.build_router(APP_CTX))
app.include_router(cards_router.build_router(APP_CTX))
app.include_router(illust_router.build_tags_router(APP_CTX))
app.include_router(system_router.build_actions_router(APP_CTX))
app.include_router(books_router.build_router(APP_CTX))
app.include_router(system_router.build_fs_router(APP_CTX))
app.include_router(books_router.build_create_router(APP_CTX))
app.include_router(books_router.build_spinoff_router(APP_CTX))
app.include_router(books_router.build_drift_router(APP_CTX))
app.include_router(system_router.build_demo_router(APP_CTX))
app.include_router(books_router.build_status_router(APP_CTX))
app.include_router(chapters_router.build_router(APP_CTX))
app.include_router(bible_router.build_router(APP_CTX))
app.include_router(chapters_router.build_drafts_router(APP_CTX))
app.include_router(outline_router.build_backups_router(APP_CTX))
app.include_router(bible_router.build_delete_router(APP_CTX))
app.include_router(outline_router.build_router(APP_CTX))
app.include_router(cards_router.build_manage_router(APP_CTX))
app.include_router(outline_router.build_doc_revision_router(APP_CTX))
app.include_router(bible_router.build_tracking_router(APP_CTX))
app.include_router(kb_router.build_router(APP_CTX))
app.include_router(bible_router.build_relations_router(APP_CTX))
app.include_router(files_router.build_router(APP_CTX))
app.include_router(bible_router.build_index_router(APP_CTX))
app.include_router(chapters_router.build_candidate_router(APP_CTX))
app.include_router(jobs_router.build_router(APP_CTX))

# 對外仍掛在 app 上的名稱（測試與既有呼叫端會直接用 app.<名稱>）
get_config = system_router.get_config
start_shared_style = shared_router.start_shared_style
claude_reader_job = jobs_router.claude_reader_job
claude_reader_recon_job = jobs_router.claude_reader_recon_job
CLAUDE_SPECIAL.update(jobs_router.CLAUDE_SPECIAL_JOBS)
ns_jobs.install(app, RUNNER, book_dir, runner_mod.load_history, runner_mod.load_job_file, fe_launch_reply)


# 全站統一本機推論底座與 GPU/VRAM 資源監控中心
from studio import llama_hub as llama_hub_mod
llama_hub_mod.set_comfy_url_provider(lambda: illust_cfg().get("comfy_url") or "")
app.include_router(llama_hub_mod.build_router(HERE, lambda: CONFIG))

# 內建小說翻譯模組（獨立 APIRouter，不混入寫作書架與 manuscript/）
from ntrans.router import build_router as build_ntrans_router
app.include_router(build_ntrans_router(HERE, lambda: CONFIG.get("library") or "", book_dir))

# 內建看圖說故事模組（共用 llama_hub、主供應商與金鑰，工作區隔離於 <書庫>/_picwrite/）
from picwrite.router import build_router as build_picwrite_router
app.include_router(build_picwrite_router(
    HERE,
    lambda: CONFIG.get("library") or "",
    book_dir,
    get_shared_providers=lambda: CONFIG.get("providers") or [],
))

# 內建場景沙盒模組（獨立 APIRouter，工作區隔離於 <書庫>/_sandbox/，不混入主區 manuscript/）
from sandbox.router import build_router as build_sandbox_router
app.include_router(build_sandbox_router(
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
async def _book_write_lock(request: Request, call_next):
    """同一資源（書籍／共用庫／譯書／圖文專案）的變更請求一次只跑一個，避免並發寫檔互相蓋掉。"""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        key = _lock_key_for_path(request.url.path)
        if key:
            lk = RESOURCE_LOCKS.get(key)
            if not lk.acquire(blocking=False):
                return JSONResponse({"error": "這份資源正在處理另一個變更請求，請稍後再試。", "code": "book_busy"},
                                    status_code=409)
            try:
                return await call_next(request)
            finally:
                lk.release()
    return await call_next(request)


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    """所有回應（含未捕捉的 500 與 409）都補安全標頭。"""
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("未處理的例外：%s %s", request.method, request.url.path)
        resp = JSONResponse({"error": "伺服器發生錯誤，請稍後再試一次。", "code": "server_error"}, status_code=500)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    if request.url.path.startswith(("/static/", "/fekit/")):
        resp.headers.setdefault("Cache-Control", "no-cache")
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


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "version": VERSION,
        "commit": self_update.current_commit(HERE),
    }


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
    if _restart.get("update"):
        print("準備執行更新……", flush=True)
        sys.exit(UPDATE_CODE)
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
