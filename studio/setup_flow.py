# -*- coding: utf-8 -*-
"""開書前段與卷層的狀態判定：開書進度六步、卷層進度、下一步、以及「開書報告」的檔案檢查。

三個地方共用同一份判定，所以「報告卡的下一步」與「總覽的 primary」永遠是同一個動作：
- app.py 的 GET /api/books/{book}/overview（ov["setup"]／ov["steps"]／ov["next_step"]）
- app.py 的 GET /api/books/{book}/setup_report（面板的開書報告卡）
- studio/native_files.py 的 setup_new 收尾敘述

判定一律看實際檔案（存在、內容、frontmatter），不看模型自述。

卷層（第二卷之後）：範圍一律以正式卷綱 frontmatter 的「章節範圍」為準（`volume.find`），
沒有卷綱就當單卷、開放到最後一章；「卷末體檢做過了嗎」只看卷綱檔尾的更新草稿或
`outline/drafts/volume-update_ch-aaaa-bbbb.md`，不另外存狀態檔。
"""
import json
import os
import re

from . import fmkeys, project, volume
from . import layout

CORE = layout.STORY_CORE
STYLE = layout.STYLE
MASTER = layout.BOOK_OUTLINE
VOLUME_FILES = (layout.OUTLINE_VOLUME_ONE,)
CARD_DIR = layout.CHAPTER_CARDS
CHAR_DIR = layout.CHARACTERS
FACTION_DIR = layout.FACTIONS
WORLD_DIR = layout.WORLD
BIBLE_DRAFT_DIR = layout.BIBLE_DRAFTS
MIN_CHARACTERS = 3          # 初始設定過關的角色正式檔門檻
DEFAULT_VOLUME_LEN = 10     # 第一卷與無前卷參考時的預設卷長（4A）
PROGRESS_FILE = layout.STUDIO + "/setup-progress.json"

_APPROVED_STATUSES = {"approved", "locked", "已確認", "正式", "已鎖定", "定稿", "完成"}
_DRAFT_STATUSES = {"draft", "草稿"}

# 六步（1A：先初始設定再排章綱）：id 給前端當 key，action／prefill 給 Panel.openForm 用（go 給換頁型步驟用）
STEPS = [
    {"id": "setup", "label": "開書訪談", "action": "setup_new", "prefill": {},
     "desc": "三份核心檔案要先有內容：CLAUDE.md、故事核心、文風。"},
    {"id": "concept", "label": "故事核心", "action": "concept", "prefill": {},
     "desc": "一句話說清楚主角要什麼、被什麼擋住，大約 1 分鐘。"},
    {"id": "master", "label": "全書大綱", "action": "master_outline", "prefill": {},
     "desc": "全書分成幾個大段、主角怎麼被推到終局，大約 3–5 分鐘。"},
    {"id": "volume", "label": "第一卷卷綱", "action": "volume_draft",
     "prefill": {"volume": 1, "from": 1, "to": DEFAULT_VOLUME_LEN},
     "desc": "第一卷的對手、卷末變化與劇情單元。"},
    {"id": "settings", "label": "初始設定", "action": "bible_from_outline", "prefill": {},
     "desc": "角色至少 3 個正式檔、勢力或世界觀至少一個：先從大綱長設定草稿，再把草稿轉正式。"},
    {"id": "cards", "label": "前 10 章章綱", "action": "chapter_cards",
     "prefill": {"from": 1, "to": DEFAULT_VOLUME_LEN},
     "desc": "排第 1–10 章的章綱，排完就能開始寫。"},
]

WRITE_STEP = {"id": "write", "label": "寫第 1 章", "action": "write", "prefill": {"from": 1, "to": 1},
              "desc": "前六步都完成了，可以開始寫正文。"}


def _read(book_dir, rel):
    p = os.path.join(book_dir, *rel.split("/"))
    if not os.path.isfile(p):
        return None
    try:
        return project.read_text(p) or ""
    except OSError:
        return None


_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_HEADING_RE = re.compile(r"^\s*#+.*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|[-:\s|]+\|\s*$")
_PLACEHOLDER_LINE_RE = re.compile(
    r"^\s*(?:[-*+]|\d+\.)?\s*(?:[^：:\n]{0,20}[：:])?\s*"
    r"(?:待補|待填|待定|未填|未定|TBD|TODO|N/A|（待補）|（未填）|\(TBD\)|\(TODO\)|\.{2,}|…+)?\s*$",
    re.I,
)


def _real_chars(body):
    """扣除範本註解、純標題、表格分隔線與純佔位符（「待補」/TBD）後的實質字數。"""
    if not body:
        return 0
    clean = _HTML_COMMENT_RE.sub("", body)
    kept = []
    for line in clean.splitlines():
        s = line.strip()
        if not s or _HEADING_RE.match(s) or _TABLE_SEP_RE.match(s) or _PLACEHOLDER_LINE_RE.match(s):
            continue
        kept.append(s)
    return project.count_chars("\n".join(kept))


def _status_kind(fm):
    raw = str((fm or {}).get("status") or "").strip()
    if not raw:
        return ""
    disp = str(fmkeys.disp("status", raw) or "").strip().lower()
    low = raw.lower()
    if disp in _APPROVED_STATUSES or low in _APPROVED_STATUSES:
        return "approved"
    if disp in _DRAFT_STATUSES or low in _DRAFT_STATUSES:
        return "draft"
    return low


def _load_progress(book_dir):
    p = layout.path(book_dir, PROGRESS_FILE)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("setup-progress is not a JSON object")
        raw_done = data.get("done")
        done = {str(x) for x in raw_done if x} if isinstance(raw_done, list) else set()
        return {"done": done}
    except (OSError, ValueError):
        # 壞檔先備份一份（不覆蓋已有備份），並退回 None 讓舊書走安全 fallback（P2-3）
        bak = p + ".corrupt"
        if not os.path.exists(bak):
            try:
                import shutil
                shutil.copy2(p, bak)
            except OSError:
                pass
        return None


def _progress_done(book_dir):
    prog = _load_progress(book_dir)
    return prog["done"] if prog is not None else set()


def record_done(book_dir, step_id):
    """記錄已完成的開書步驟（只由寫入／採用動作呼叫，維持單調不倒退）。

    若為既有舊書（尚無進度檔但已有正文），首次建立進度檔時只把「當下已達標的舊步驟」
    收進 done 清單，不寫全書永久豁免旗標，避免日後新寫的 draft 被誤放行（P2-2）。
    """
    p = layout.path(book_dir, PROGRESS_FILE)
    prog = _load_progress(book_dir)
    if prog is None:
        done = set()
        if _has_text(book_dir):
            for sid, rel, lmin in (("concept", CORE, 120), ("master", MASTER, 500)):
                if _filled(_read(book_dir, rel), lmin):
                    done.add(sid)
            if any(_filled(_read(book_dir, v["rel"]), 120) for v in volume.list_volumes(book_dir)):
                done.add("volume")
    else:
        done = set(prog["done"])
    if step_id in done and prog is not None:
        return
    done.add(step_id)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    project.write_atomic(p, json.dumps({"done": sorted(done)}, ensure_ascii=False, indent=2) + "\n")


def _filled(text, min_chars):
    """有實質內容：先剝除範本註解與純佔位符再算字數。"""
    if text is None:
        return False
    _, body = project.split_frontmatter(text)
    return _real_chars(body) >= min_chars


def _doc_done(book_dir, rel, legacy_min, step_id=None, chs=None):
    """文件步驟完成判定（2A）：明確 status 優先，不以字數倒退；舊書相容過渡。"""
    text = _read(book_dir, rel)
    if text is None:
        return False
    fm, body = project.split_frontmatter(text)
    chars = _real_chars(body)
    prog = _load_progress(book_dir)
    if prog is not None and step_id and step_id in prog["done"] and chars >= 10:
        return True
    st = _status_kind(fm)
    if st == "approved":
        return chars >= 10
    if st == "draft":
        if prog is None and _has_text(book_dir, chs):
            return chars >= legacy_min
        return False
    return chars >= legacy_min


def _entries(book_dir, rel):
    """資料夾裡的正式檔（.md）；資料夾不存在就回空清單。"""
    d = os.path.join(book_dir, *rel.split("/"))
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.endswith(".md"))


def _formal_entries(book_dir, rel):
    """有效正式設定檔：排除 status: draft 與純空／純佔位符檔案。"""
    out = []
    for f in _entries(book_dir, rel):
        text = _read(book_dir, "%s/%s" % (rel, f))
        if not text:
            continue
        fm, body = project.split_frontmatter(text)
        if _status_kind(fm) == "draft":
            continue
        if _real_chars(body) < 1:
            continue
        out.append(f)
    return out


def settings_state(book_dir):
    """初始設定：角色正式檔 ≥ 3，且勢力或世界觀至少一個非空檔。

    草稿（bible/drafts/）不算完成——要按「草稿轉正式」才會變成角色／勢力／世界觀；
    這裡同時回草稿數，讓下一步卡可以說「N 份草稿等你轉正式」。
    """
    chars = _formal_entries(book_dir, CHAR_DIR)
    factions = _formal_entries(book_dir, FACTION_DIR)
    worlds = _formal_entries(book_dir, WORLD_DIR)
    return {
        "characters": len(chars),
        "factions": len(factions),
        "worlds": len(worlds),
        "drafts": len(_entries(book_dir, BIBLE_DRAFT_DIR)),
        "min_characters": MIN_CHARACTERS,
        "done": len(chars) >= MIN_CHARACTERS and bool(factions or worlds),
    }


def _volume_step_done(book_dir, chs=None):
    """正式卷綱完成判定：支援自命名卷綱（透過 volume.list_volumes）與明確狀態。"""
    for v in volume.list_volumes(book_dir):
        if _doc_done(book_dir, v["rel"], 120, step_id="volume", chs=chs):
            return True
    return False


def _cards_step_done(book_dir, chs=None):
    """前 10 章章綱：≥ 10 個章綱檔，或**第一卷的章節範圍已經排滿章綱**。

    第二個條件是給「第一卷不到 10 章」的書：不然 6 章一卷的書永遠過不了這一步，
    卡在「排第 1–10 章章綱」而寫不了第 1 章。
    """
    d = os.path.join(book_dir, *CARD_DIR.split("/"))
    chs = project.scan_chapters(book_dir) if chs is None else chs
    have = {c["no"] for c in chs if c.get("card_file")}
    if os.path.isdir(d) and len([f for f in os.listdir(d) if f.endswith(".md")]) >= DEFAULT_VOLUME_LEN:
        return True
    if not have:
        return False
    vol = volume.find(book_dir, 1) or volume.find(book_dir, min(have))
    if vol and vol.get("lo") and vol.get("hi") and vol["lo"] <= 1 <= vol["hi"]:
        return all(n in have for n in range(vol["lo"], vol["hi"] + 1))
    return False


def _step_done(book_dir, step_id, chs=None):
    if step_id == "setup":
        return project.is_book(book_dir)
    if step_id == "concept":
        return _doc_done(book_dir, CORE, 120, step_id="concept", chs=chs)
    if step_id == "master":
        return _doc_done(book_dir, MASTER, 500, step_id="master", chs=chs)
    if step_id == "volume":
        return _volume_step_done(book_dir, chs)
    if step_id == "settings":
        return settings_state(book_dir)["done"]
    if step_id == "cards":
        return _cards_step_done(book_dir, chs)
    return False


def steps(book_dir, chs=None):
    """六步的完成狀態；current＝第一個還沒完成的步驟。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    out = []
    current = None
    for s in STEPS:
        done = _step_done(book_dir, s["id"], chs)
        if not done and current is None:
            current = s["id"]
        out.append({"id": s["id"], "label": s["label"], "done": done})
    for row in out:
        row["current"] = row["id"] == current
    return out


def _has_text(book_dir, chs=None):
    """這本書有沒有正文了（有的話初始設定不擋寫作）。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    return any(c.get("text_file") for c in chs)


def volume_state(book_dir, chs=None):
    """這一卷的範圍與進度：範圍來自正式卷綱的「章節範圍」，沒有卷綱就是單卷。

    回傳 lo/hi（章節範圍）、total（這一卷幾章）、written（已寫幾章）、planned（有章綱幾章）、
    missing_cards（還缺幾章章綱）、full（寫滿了沒）、no/name/rel（卷號、卷名、卷綱相對路徑）。
    單卷模式 no=0、rel=""、name=""，full 一律 False（沒有界線就沒有「寫滿」）。
    """
    chs = project.scan_chapters(book_dir) if chs is None else chs
    written = sorted(c["no"] for c in chs if c.get("text_file"))
    planned = sorted(c["no"] for c in chs if c.get("card_file"))
    next_no = (written[-1] + 1) if written else ((planned[-1] + 1) if planned else 1)
    # 先看下一個要寫的章（它可能已經屬於下一卷），再退回來看最後一章／最後一張章綱，
    # 這樣「章綱排到第 12 章、還沒開始寫」的書也會落在第一卷，而不是掉進單卷模式。
    vol = None
    for probe in (next_no, next_no - 1, written[-1] if written else None, planned[-1] if planned else None):
        if probe:
            vol = volume.find(book_dir, probe)
            if vol:
                break
    if vol and vol.get("lo") and vol.get("hi"):
        lo, hi = int(vol["lo"]), int(vol["hi"])
        no, name, rel, mode = int(vol.get("no") or 0), str(vol.get("name") or ""), str(vol["rel"]), "卷綱"
    else:
        lo = min(planned) if planned else next_no
        hi = max(planned) if planned else next_no
        no, name, rel, mode = 0, "", "", "單卷"
    total = hi - lo + 1
    w = len([n for n in written if lo <= n <= hi])
    p = len([n for n in planned if lo <= n <= hi])
    return {
        "mode": mode, "no": no, "name": name, "rel": rel, "lo": lo, "hi": hi,
        "total": total, "written": w, "planned": p,
        "missing_cards": max(0, total - p),
        "full": bool(mode == "卷綱" and total > 0 and w >= total),
        "next_no": next_no,
    }


_DRIFT_HEAD_RE = re.compile(
    r"(?m)^#{1,3}\s*(?:卷綱更新草稿|卷綱更新（|Volume outline update \(|巻プロットの更新（)"
)


def _volume_checked(book_dir, vol):
    """這一卷做過卷末體檢了嗎：語言中立 frontmatter `volume_checked`、三語行首更新標題，或範圍重疊的體檢草稿。"""
    text = _read(book_dir, vol["rel"]) if vol.get("rel") else None
    if text:
        fm, _ = project.split_frontmatter(text)
        vc = str((fm or {}).get("volume_checked") or "").strip().lower()
        if vc in ("true", "yes", "1") or _DRIFT_HEAD_RE.search(text):
            return True
    lo, hi = vol.get("lo"), vol.get("hi")
    if lo and hi:
        if _read(book_dir, layout.volume_update_draft(lo, hi)) is not None:
            return True
        for pd in volume.plan_drafts(book_dir):
            plo, phi = pd.get("lo"), pd.get("hi")
            if plo and phi and max(lo, plo) <= min(hi, phi):
                return True
    return False


def _pending_candidate_step(book_dir, chs=None):
    """若已有未採用候選稿（candidates/），優先引導作者審閱，避免主按鈕直接重寫覆蓋（P0-1）。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    unwritten = sorted(c["no"] for c in chs if c.get("candidate_file") and not c.get("text_file"))
    any_cand = unwritten or sorted(c["no"] for c in chs if c.get("candidate_file"))
    if not any_cand:
        return None
    no = any_cand[0]
    return {
        "id": "review_candidate",
        "label": "審閱第 %d 章候選稿" % no,
        "action": None,
        "go": "/ch/%d?tab=candidate" % no,
        "cta": "審閱第 %d 章候選稿" % no,
        "prefill": {"chapter": no},
        "desc": "第 %d 章已有候選稿，先審閱並決定採用或改寫，避免直接重寫覆蓋。" % no,
    }


def _volume_adopt_step(draft):
    no = draft.get("no") or 1
    return {
        "id": "volume_adopt",
        "label": "採用第%d卷卷綱草稿" % no,
        "action": None,
        "go": "/outline",
        "cta": "採用第%d卷卷綱草稿" % no,
        "prefill": {"volume": no},
        "desc": "已有第%d卷卷綱草稿（%s），確認內容後按下「採用」就會成為正式卷綱。" % (no, draft["rel"]),
    }


def _plain_write_next(book_dir, chs=None):
    """舊書（已經有正文）而且沒有正式卷綱：先認候選稿，沒有再沿用「寫第 N 章」。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    cand = _pending_candidate_step(book_dir, chs)
    if cand:
        return cand
    nxt = dict(WRITE_STEP)
    written = [c["no"] for c in chs if c.get("text_file")]
    if written:
        nxt["prefill"] = {"from": max(written) + 1, "to": max(written) + 1}
        nxt["label"] = "寫第 %d 章" % (max(written) + 1)
    return nxt


def _volume_next(book_dir, chs=None):
    """六步之後的下一步：候選稿 → 卷末體檢 → 下一卷卷綱（含草稿採用）→ 排章綱 → 寫第 N 章。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    cand = _pending_candidate_step(book_dir, chs)
    if cand:
        return cand
    vol = volume_state(book_dir, chs)
    if vol["mode"] != "卷綱" and _has_text(book_dir, chs):
        return _plain_write_next(book_dir, chs)
    if vol["full"] and not _volume_checked(book_dir, vol):
        return {"id": "volume_end", "label": "卷末體檢（第%d–%d章）" % (vol["lo"], vol["hi"]),
                "action": None, "go": "/drift?from=%d&to=%d" % (vol["lo"], vol["hi"]),
                "prefill": {}, "cta": "開始卷末體檢",
                "desc": "這一卷寫滿了。先看漂移與伏筆，需要時再用更新草稿改卷綱。"}
    if vol["full"]:
        no, start = (vol["no"] or 0) + 1, vol["hi"] + 1
        for d in volume.drafts(book_dir):
            if (d.get("no") or 0) == no:
                return _volume_adopt_step(d)
        span = max(1, vol["hi"] - vol["lo"] + 1) if (vol.get("lo") and vol.get("hi")) else DEFAULT_VOLUME_LEN
        return {"id": "volume_next", "label": "第%d卷卷綱" % no,
                "action": "volume_draft", "prefill": {"volume": no, "from": start, "to": start + span - 1},
                "desc": "上一卷寫滿了。先把第%d卷的卷綱定下來（第%d 章起），再排這一卷的章綱。" % (no, start)}
    have = {c["no"] for c in chs if c.get("card_file") or c.get("text_file")}
    written = {c["no"] for c in chs if c.get("text_file")}
    gap = [n for n in range(vol["lo"], vol["hi"] + 1) if n not in have]
    if gap:
        a = gap[0]
        b = min(vol["hi"], a + DEFAULT_VOLUME_LEN - 1)
        return {"id": "cards", "label": "排第%d–%d章的章綱" % (a, b),
                "action": "chapter_cards", "prefill": {"from": a, "to": b},
                "desc": "這一卷（第%d–%d章）還有 %d 章沒有章綱。" % (vol["lo"], vol["hi"], len(gap))}
    # 下一個要寫的章：這一卷裡第一張沒寫的（不是「最後一章 + 1」，中間跳章也不會跳過）
    need = [n for n in range(vol["lo"], vol["hi"] + 1) if n not in written]
    no = need[0] if need else max(vol["hi"] + 1, vol["next_no"])
    nxt = dict(WRITE_STEP)
    nxt["label"] = "寫第 %d 章" % no
    nxt["prefill"] = {"from": no, "to": no}
    return nxt


def next_step(book_dir, chs=None):
    """下一步：第一個沒完成的步驟（含待採用的卷綱／設定草稿）；六步完成後交給卷層（含候選稿審閱）。

    已經有正文的書（舊書）不讓「初始設定」擋路：那一步只在還沒開始寫的書上排隊。
    """
    chs = project.scan_chapters(book_dir) if chs is None else chs
    writing = _has_text(book_dir, chs)
    for s in STEPS:
        if s["id"] == "settings" and writing:
            continue
        if not _step_done(book_dir, s["id"], chs):
            if s["id"] == "volume":
                v_drafts = volume.drafts(book_dir)
                if v_drafts:
                    return _volume_adopt_step(v_drafts[0])
            if s["id"] == "settings":
                st = settings_state(book_dir)
                if st["drafts"] > 0:
                    return {
                        "id": "settings_promote",
                        "label": "設定草稿轉正式",
                        "action": "promote_drafts",
                        "cta": "草稿轉正式（%d 份草稿）" % st["drafts"],
                        "prefill": {},
                        "desc": "已有 %d 份設定草稿等你確認；轉為正式後就能依正式角色排章綱。" % st["drafts"],
                    }
            return dict(s)
    return _volume_next(book_dir, chs)


def _had_setup_job(book_dir):
    """這本書以前有沒有跑過開書訪談（.studio/jobs 裡有 setup_new 的紀錄）。"""
    d = layout.path(book_dir, layout.STUDIO, "jobs")
    if not os.path.isdir(d):
        return False
    for f in os.listdir(d):
        if not f.endswith(".json") or f.endswith(".messages.json"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                meta = (json.load(fh) or {}).get("meta") or {}
        except (OSError, ValueError):
            continue
        if meta.get("action") == "setup_new":
            return True
    return False


def interview_state(book_dir, running_job=None):
    """開書訪談的狀態：interviewing（有任務在跑）／interrupted（沒有 CLAUDE.md 也沒在跑）／none。"""
    meta = {}
    params = {}
    if running_job is not None:
        meta = (running_job.meta or {}) if hasattr(running_job, "meta") else (running_job.get("meta") or {})
        params = meta.get("params") or {}
    answers = params.get("answers") or {}
    if not answers:
        try:
            from . import native_files
            answers = native_files.load_setup_answers(book_dir)
        except Exception:
            answers = {}
    if running_job is not None and meta.get("action") == "setup_new":
        state = "interviewing"
    elif answers and not project.is_book(book_dir):
        state = "interrupted"
    elif not project.is_book(book_dir):
        # 開始過訪談（有答案或有任務紀錄）但沒有 CLAUDE.md → 中斷，不是「還沒開始」
        state = "interrupted" if (answers or _had_setup_job(book_dir)) else "none"
    else:
        state = "none"
    return {
        "state": state,
        "job_id": (getattr(running_job, "id", None) if running_job is not None else None),
        "provider_type": ((running_job.provider or {}).get("type")
                          if running_job is not None and hasattr(running_job, "provider") else ""),
        "answered": len([k for k, v in answers.items() if v]),
        "answers": answers,
    }


def _file_row(book_dir, rel, label):
    text = _read(book_dir, rel)
    if text is None:
        return {"path": rel, "label": label, "exists": False, "ok": False, "chars": 0, "note": "待補（檔案不存在）"}
    _, body = project.split_frontmatter(text)
    chars = project.count_chars(text)
    pending = "<!--" in body
    ok = bool(chars) and not pending
    note = ""
    if "<!--" in body:
        note = "待補（範本註解還沒填完）"
    elif not chars:
        note = "待補（只有標題，沒有內容）"
    return {"path": rel, "label": label, "exists": True, "ok": ok, "chars": chars, "note": note}


def report(book_dir, meta=None, chs=None):
    """開書報告：程式檢查的三份檔案 ＋ 作者選擇「跳過，你決定」的題目 ＋ 下一步。"""
    chs = project.scan_chapters(book_dir) if chs is None else chs
    params = (meta or {}).get("params") or {}
    answers = params.get("answers") or {}
    files = [_file_row(book_dir, "CLAUDE.md", "本書規則"),
             _file_row(book_dir, CORE, "故事核心"),
             _file_row(book_dir, STYLE, "文風")]  # literal-ok: 顯示標籤
    defaults = [{"q": v.get("q") or k, "key": k} for k, v in answers.items() if isinstance(v, dict) and v.get("default")]
    pending = [f["label"] for f in files if not f["ok"]]
    return {
        "files": files,
        "created": [f["path"] for f in files if f["ok"]],
        "pending": pending,
        "defaults": defaults,
        "next": next_step(book_dir, chs),
        "steps": steps(book_dir, chs),
    }


def report_md(book_dir, meta=None):
    """同一份報告的文字版（放進任務結果，面板收合時也看得到）。"""
    r = report(book_dir, meta)
    lines = ["**開書報告（程式檢查檔案）**"]
    lines.append("已建立：" + ("、".join(p for p in r["created"]) if r["created"] else "（沒有）"))
    if r["pending"]:
        lines.append("待補：" + "、".join(r["pending"]))
    if r["defaults"]:
        lines.append("（預設）由模型決定：" + "、".join(d["q"] for d in r["defaults"]))
    nxt = r["next"]
    lines.append("下一步：%s%s" % (nxt["label"], ("——" + nxt["desc"]) if nxt.get("desc") else ""))
    return "\n".join(lines)
