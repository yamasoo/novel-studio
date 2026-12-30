# -*- coding: utf-8 -*-
"""
不靠 Claude Code 的寫作流程：工作台組裝上下文 → 模型只產出文字或 JSON → Python 寫檔。
適用於 DeepSeek、llama.cpp 等 OpenAI 相容的模型。
"""
import contextlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse

from . import lang as lang_mod, prompts, cold_read, context, contract, fidelity, foreshadow_audit, goals, illust, jsonkeys, native_files, textguard, project, providers, reader_ledger, recovery, reverse, revision, shared, style_design, style_loop, tracking, visual_card, wb_check
from . import layout

DELIM = "<<<匯報>>>"

SYSTEM = prompts.pack("zh-TW")["native_system"]   # 相容舊程式碼；實際使用 Ctx.sys()，依書的語言取自 studio/prompts/

NATIVE_ACTIONS = {"write", "reject", "revise", "deslop", "accept", "sync_tracking", "review", "free", "reply",
                  "setup_check", "review_all", "goal_check", "review_notes", "cold_read", "revise_notes",
                  "recover_continue", "illust_prompt", "visual_card", "style_design", "reader_init", "reader_reconcile", "foreshadow_reconcile", "reverse", "glossary_org", "consolidate_entry"} | set(native_files.SPECS)


class NativeError(Exception):
    pass


# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, job, prov, home, plugin_dir, checker, opts=None):
        self.job, self.prov, self.home, self.plugin_dir, self.checker = job, prov, home, plugin_dir, checker
        self.opts = opts or {}
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.truncated = False
        self.lang_issues = []     # 語言重試後仍不符的步驟（任務結果最後列出）

    @property
    def book(self):
        return self.job.book_dir

    @property
    def lang(self):
        return lang_mod.book_lang(self.job.book_dir)

    def sys(self, kind=None, lang=None):
        """系統提示詞（依書的語言；lang 可以另外指定，例如共用文風）。kind：json／json_short／discuss／style 會接上對應的補充句。"""
        P = prompts.pack(lang or self.lang)
        key = {"json": "sys_json", "json_short": "sys_json_short", "discuss": "sys_discuss", "style": "sys_style_design"}.get(kind)
        return P["native_system"] + (P[key] if key else "")

    def budget(self, reserve_output):
        total = int(self.prov.get("context_tokens") or (180000 if self.prov.get("type") == "claude_code" else 32768))
        return max(2000, total - int(reserve_output) - 1500)

    def call(self, messages, json_mode=False, max_tokens=None, label="", stage=None, recover=None, isolated=False):
        """recover={"chapter": N, "kind": "chapter", "prefix": 已有文字}：失敗或截斷時把已輸出的文字存成恢復稿。
        isolated：Claude Code 改在空資料夾執行，不會自動載入這本書的 CLAUDE.md（冷讀用；API 執行者本來就只看得到訊息）。"""
        job = self.job
        buf = {"s": "", "t": "", "last": time.time(), "all": []}

        def flush(force=False):
            if force or time.time() - buf["last"] > 0.25:
                if buf["t"]:
                    job.emit("thinking", text=buf["t"])
                    buf["t"] = ""
                if buf["s"]:
                    job.emit("stream", text=buf["s"])
                    buf["s"] = ""
                buf["last"] = time.time()

        def on_delta(t):
            buf["s"] += t
            buf["all"].append(t)
            flush()

        def on_think(t):
            buf["t"] += t
            flush()

        def ask_external(port, loaded_model, target_model):
            q = (
                "偵測到埠 %d 已有外部開啟的模型「%s」正在執行。\n"
                "是否直接使用這個模型，還是關閉它並切換為 NS 設定的「%s」？"
                % (port, loaded_model or "未知模型", target_model or "預設寫作模型")
            )
            ans = job.ask(
                q,
                options=[
                    {"label": "直接使用目前 %d 上的模型（本次）" % port, "value": "reuse"},
                    {"label": "一律直接使用外部模型（記住選擇）", "value": "always"},
                    {"label": "關閉外部模型並切換為設定的模型", "value": "replace"},
                ],
                allow_text=False,
            )
            if ans in ("reuse", "always", "replace"):
                return ans
            return "reuse"

        if self.prov.get("type") == "claude_code":
            return self._call_claude(messages, label, isolated)
        adapter, effort = providers.reasoning_for(self.prov, stage)
        tag = "" if adapter == "none" or not stage else "（思考：%s）" % ("關閉" if effort == "off" else effort)
        job.emit("stream_start", text=label + tag, json=json_mode)
        try:
            from . import llama_hub
            with llama_hub.with_ask_external(ask_external):
                text, usage = providers.chat(self.home, self.prov, messages, on_delta=on_delta, on_thinking=on_think,
                                             json_mode=json_mode, max_tokens=max_tokens, stage=stage,
                                             should_stop=lambda: job.status == "cancelled")
        except Exception as e:
            flush(True)
            job.emit("stream_end")
            if recover is not None:
                reason = "已停止" if isinstance(e, providers.Cancelled) else str(e)[:200]
                self._keep("".join(buf["all"]), label, reason, recover)
            raise
        flush(True)
        job.emit("stream_end")
        if recover is not None and usage.get("finish_reason") == "length":
            self._keep(text, label, "輸出達到長度上限被截斷", recover)
        for k in ("prompt_tokens", "completion_tokens"):
            self.usage[k] += int(usage.get(k) or 0)
        self.truncated = usage.get("finish_reason") == "length"
        if self.truncated:
            job.emit("log", text="提醒：輸出達到「最大輸出」%s tokens 的上限被截斷。推理模型的思考過程也算在輸出裡，"
                                 "請到設定把這個執行者的「最大輸出」調高（DeepSeek 建議 32768 以上）。" % (max_tokens or self.prov.get("max_output")))
        return text

    def _call_claude(self, messages, label, isolated=False):
        """Claude Code：一次 claude -p，不用工具（工作台自己分批的長任務用）。"""
        from . import runner
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        prompt = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
        self.job.emit("stream_start", text=label + "（Claude Code）", json=True)
        try:
            with tempfile.TemporaryDirectory(prefix="ns-cold-") if isolated else contextlib.nullcontext(self.book) as cwd:
                text, usage = runner.claude_print(self.opts or {}, prompt, system, cwd=cwd, model=self.prov.get("model"),
                                                  should_stop=lambda: self.job.status == "cancelled")
        except runner.ClaudeOnceError as e:
            self.job.emit("stream_end")
            if self.job.status == "cancelled":
                raise providers.Cancelled()
            raise NativeError(str(e))
        self.job.emit("stream", text=text[:2000] + ("……" if len(text) > 2000 else ""))
        self.job.emit("stream_end")
        for k in ("prompt_tokens", "completion_tokens"):
            self.usage[k] += int(usage.get(k) or 0)
        self.truncated = False
        return text

    def _keep(self, text, label, reason, recover):
        text = (text or "").split(DELIM)[0]
        if recover.get("prefix"):
            text = recovery.compose(recover["prefix"], text)
        rec = recovery.save(self.book, self.job.id, label, text, reason, chapter=recover.get("chapter"),
                            kind=recover.get("kind", "text"), provider=self.prov.get("id"))
        if rec:
            self.job.emit("log", text="已把中斷前寫出的 %d %s存成恢復稿，可以在章節頁或任務紀錄接著寫。"
                          % (rec["chars"], lang_mod.unit_zh(lang_mod.book_lang(self.book))))

    def save_messages(self, messages, extra=None):
        d = layout.path(self.book, layout.STUDIO, "jobs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, self.job.id + ".messages.json"), "w", encoding="utf-8") as f:
            json.dump({"messages": messages, "extra": extra or {}}, f, ensure_ascii=False)


def load_messages(book_dir, job_id):
    from . import runner as runner_mod
    if not runner_mod.is_valid_job_id(job_id):
        return None
    jobs_dir = os.path.realpath(layout.path(book_dir, layout.STUDIO, "jobs"))
    p = os.path.realpath(os.path.join(jobs_dir, job_id + ".messages.json"))
    try:
        if os.path.commonpath([jobs_dir, p]) != jobs_dir or p == jobs_dir:
            return None
    except ValueError:
        return None
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
_RANGE = re.compile(r"(\d[\d,]*)\s*[～~\-－–—到至]\s*(\d[\d,]*)")


def _core_target(book_dir):
    """bible/story-core.md 開頭資料區的「每章字數: 2500-3500」（或單一數字）；沒有或看不懂回傳 None。
    單位跟著書的語言：中日文是字數、英文是單詞數。"""
    core = context.read(book_dir, layout.STORY_CORE)
    v = project.split_frontmatter(core)[0].get("chapter_length") if core else None
    if v is None or v == "":
        return None
    s = str(v).replace("，", ",")
    m = _RANGE.search(s)
    try:
        if m:
            return (int(m.group(1).replace(",", "")) + int(m.group(2).replace(",", ""))) // 2
        m = re.search(r"\d[\d,]*", s)
        return int(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None


def _target_chars(book_dir, no):
    _, card = context.card_text(book_dir, no)
    fm, _ = project.split_frontmatter(card)
    try:
        if fm.get("target_length"):
            return int(fm["target_length"])
    except (TypeError, ValueError):
        pass
    t = _core_target(book_dir)          # 先看故事核心的「每章字數」，再退回 CLAUDE.md 的中文寫法
    if t:
        return t
    m = re.search(r"每章字數[：:]\s*(\d+)\s*[～~\-－到至]\s*(\d+)", context.read(book_dir, "CLAUDE.md"))
    if m:
        return (int(m.group(1)) + int(m.group(2))) // 2
    return _P()["default_target"]


def _card_title(book_dir, no):
    _, card = context.card_text(book_dir, no)
    fm, _ = project.split_frontmatter(card)
    return str(fm.get("title") or "").strip()


def _split_output(text, no, fallback_title):
    """把「正文＋<<<匯報>>>＋匯報」拆開，回傳 (章名, 正文 markdown, 匯報)。"""
    t = text.strip()
    t = re.sub(r"^```(?:markdown|md)?\s*", "", t)
    report = ""
    if DELIM in t:
        t, report = t.split(DELIM, 1)
    blocks = revision.scan_file_blocks(t)
    if blocks:                      # 模型誤用檔案區塊包住全文：只取區塊本體
        t = blocks[0][1]
    t = re.sub(r"^[ \t]*<<<[ \t]*(?:結束|结束)[ \t]*>>>[ \t]*\r?\n?", "", t, flags=re.M)
    t = t.strip().rstrip("`").strip()
    m = re.match(r"#\s*第\s*0*\d+\s*章\s*(.*)", t)
    title = (m.group(1).strip() if m else "") or fallback_title or "未命名"
    if not m:
        t = "# 第%d章 %s\n\n%s" % (no, title, t)
    title = re.sub(r'[\\/:*?"<>|]', "", title)
    return title, t.strip() + "\n", report.strip()


def _save_candidate(c, no, title, text):
    d = layout.path(c.book, layout.CANDIDATES)
    os.makedirs(d, exist_ok=True)
    old = project._scan_dir(d).get(no)
    if old:
        tracking.backup(c.book, os.path.join(d, old), layout.CANDIDATES)
        os.remove(os.path.join(d, old))
    fixed, n = c.checker.fix_punct(text)
    name = layout.chapter_md(no)            # 章名在正文的一級標題裡（_split_output 保證有）
    project.write_atomic(os.path.join(d, name), fixed)
    return layout.CANDIDATES + "/" + name, n


def _fix_simplified(c, rel, res):
    """把候選稿裡「被檢查器標成簡體字」的字逐一換成繁體，只換那幾個字、整篇不動。

    為什麼只換標記到的字：一簡對多繁（干／乾／幹）整篇轉會改錯意思；逐字對照
    （OpenCC s2t）在「已經被判定是簡體字」的範圍內是安全的，而且每一處都列進匯報。
    回傳 (新的檢查結果, 說明文字)。
    """
    chars = sorted({ch for f in res.get("問題") or [] if f.get("類型") == "簡體字"
                    for ch in (f.get("片段") or "")})
    if not chars:
        return res, ""
    from . import importer
    if not importer.has_opencc():
        return res, ""
    try:
        from opencc import OpenCC
        cc = OpenCC("s2t")
    except Exception:
        return res, ""
    mapping = {}
    for ch in chars:
        t = cc.convert(ch)
        if len(t) == 1 and t != ch:
            mapping[ch] = t
    if not mapping:
        return res, ""
    p = os.path.join(c.book, *rel.split("/"))
    text = project.read_text(p)
    hits = sum(text.count(k) for k in mapping)
    if not hits:
        return res, ""
    for k, v in mapping.items():
        text = text.replace(k, v)
    project.write_atomic(p, text)
    pairs = "、".join("%s→%s" % kv for kv in list(mapping.items())[:6])
    return c.checker.check_file(p, c.checker.load_whitelist(c.book)), "簡體字自動轉繁 %d 處（%s）" % (hits, pairs)


def _summary_of(res):
    """把檢查結果寫成一句給作者看的話：數量 ＋ 必須修／用語／錯字的具體建議（最多 5 條）。"""
    must = [f for f in res["問題"] if f["等級"] == "必須修"]
    sug = [f for f in res["問題"] if f["等級"] == "建議修"]
    tips = []
    for f in res["問題"]:
        if f["等級"] != "必須修" and f.get("類型") not in ("大陸用語", "錯字", "疑似誤字"):
            continue
        fix = (f.get("建議") or "").split("：")[-1].strip()
        fix = fix.split("（")[0].strip()
        tip = "%s→%s" % (f.get("片段") or "", fix) if fix and fix != f.get("片段") else (f.get("片段") or "")
        if tip and tip not in tips:
            tips.append(tip)
    more = ("（%s%s）" % ("、".join(tips[:5]), "…" if len(tips) > 5 else "")) if tips else ""
    return "中文字數約 %d；用語檢查：必須修 %d 項、建議修 %d 項。%s" % (
        res["中文字數"], len(must), len(sug), more)


def _check_summary(c, rel):
    res = c.checker.check_file(os.path.join(c.book, rel), c.checker.load_whitelist(c.book))
    return res, _summary_of(res)


def _out_tokens(c, chars=None):
    # 只是上限，實際用多少算多少；推理模型的思考也算在輸出裡，所以不要壓低
    return int(c.prov.get("max_output") or 8192)


FORMAT_RULE = prompts.pack("zh-TW")["format_rule"].replace("{delim}", DELIM)   # 相容舊程式碼；實際用 fmt_rule()


def _P():
    """目前任務（書）語言的提示詞包；run() 開頭用 prompts.set_lang 設定。"""
    return prompts.cur()


def fmt_rule(n):
    return _P()["format_rule"].format(n=n, delim=DELIM)


def _author_req(note):
    return _P()["author_req"] + note


# ---------------------------------------------------------------------------
def _better_style(old_ev, new_ev):
    """重寫版要不要採用：能量測、而且偏差不比原本多，才採用（文學本來就會波動，不強求更好）。"""
    if not new_ev.get("rows"):
        return False
    return (new_ev["obvious"], new_ev["slight"]) <= (old_ev["obvious"], old_ev["slight"])


def _style_len_ok(old_text, new_text, min_ratio=0.8):
    """文風重寫的字數保護：原稿 >= 400 字時，重寫若縮水低於八成就拒絕採用。"""
    old_len = project.count_chars(old_text)
    new_len = project.count_chars(new_text)
    if old_len < 400:
        return True, old_len, new_len
    return new_len >= int(old_len * min_ratio), old_len, new_len


def _is_compact(c):
    return (c.prov or {}).get("context_mode") == "compact"


def _extract_plot_points(card_text):
    """從章綱取出 ## 情節點 清單（只取情節點本身，不含章末鉤子），供分段寫作切分。"""
    from . import sections
    _, body = project.split_frontmatter(card_text or "")
    body = context.strip_comments(body)
    m = re.search(r"##\s*" + sections.head_rx("chapter-card", "plot_points") + r"\s*\n(.*?)(?=\n##\s|\Z)", body, re.S | re.I)
    if not m:
        return []
    pts = []
    for line in m.group(1).split("\n"):
        mm = re.match(r"\s*(?:\d+[.、．)]|[-*])\s*(.+)", line)
        if mm and mm.group(1).strip() and "待補" not in mm.group(1):
            pts.append(mm.group(1).strip())
    return pts


def _clean_chunk_text(raw, is_first, is_last):
    """清理分段生成的單段文字：剝除圍欄、非首段誤加的章標題，末段保留 <<<匯報>>>。"""
    t = (raw or "").strip()
    t = re.sub(r"^```(?:markdown|md)?\s*", "", t)
    report = ""
    if DELIM in t:
        t, rep = t.split(DELIM, 1)
        if is_last:
            report = rep.strip()
    t = t.strip().rstrip("`").strip()
    if not is_first:
        t = re.sub(r"^\s*#\s*(?:第\s*0*\d+\s*章|Chapter\s+\d+)[^\n]*\n+", "", t, flags=re.I).strip()
    return t, report


def _chunk_prompt(lang, n, k, total, pt_lines, chunk_target, written, note, fmt):
    is_first = (k == 0)
    is_last = (k == total - 1)
    if lang == "en":
        prev_block = ("\n\n[Chapter text written so far — continue seamlessly without repeating]\n" + written) if written else ""
        if is_first:
            head = (
                f"\n\n[Task] Write part {k + 1}/{total} of chapter {n} (~{chunk_target} words). "
                f"Start with `# Chapter {n} <Title>`, then dramatize ONLY the plot points below in order:\n{pt_lines}\n"
                "Expand concrete action, environment, and dialogue. Stop cleanly right after the last point above; "
                f"do NOT write later plot points and do NOT output `{DELIM}` yet."
            )
        elif is_last:
            head = (
                f"\n\n[Task] Continue seamlessly as the final part ({k + 1}/{total}) of chapter {n} (~{chunk_target} words). "
                f"Do NOT repeat the chapter title. Dramatize the remaining plot points in order:\n{pt_lines}\n"
                "End the chapter on the planned concrete image / hook, then append the report using the format rule below."
            )
        else:
            head = (
                f"\n\n[Task] Continue seamlessly as part {k + 1}/{total} of chapter {n} (~{chunk_target} words). "
                f"Do NOT repeat the chapter title. Dramatize ONLY the plot points below in order:\n{pt_lines}\n"
                f"Stop cleanly right after the last point above; do NOT write later plot points and do NOT output `{DELIM}` yet."
            )
        anti = '\nAvoid "not X, but Y" negation-contrast constructions; state concrete actions and facts directly.'
        return prev_block + head + anti + (("\n" + _author_req(note)) if note else "") + (("\n" + fmt) if is_last else "")
    if lang == "ja":
        prev_block = ("\n\n【ここまでに書いた本文（重複せず自然につなげて続けること）】\n" + written) if written else ""
        if is_first:
            head = (
                f"\n\n【任務】第{n}章の分割執筆（{k + 1}/{total}、約 {chunk_target} 文字）。"
                f"1行目に「# 第{n}章 題名」を書き、以下のプロットポイントだけを順に場面として丁寧に描写してください：\n{pt_lines}\n"
                f"上記の最後の点まで書いたら自然に区切り、後半のプロットポイントや「{DELIM}」はまだ書かないでください。"
            )
        elif is_last:
            head = (
                f"\n\n【任務】第{n}章の最終パート（{k + 1}/{total}、約 {chunk_target} 文字）として自然につなげて書いてください。"
                f"章見出しは繰り返さず、残りのプロットポイントを順に描写してください：\n{pt_lines}\n"
                "予定の引き・具体的な情景で章を締め、最後に以下の形式規則で報告を付けてください。"
            )
        else:
            head = (
                f"\n\n【任務】第{n}章の分割執筆（{k + 1}/{total}、約 {chunk_target} 文字）として自然につなげて書いてください。"
                f"章見出しは繰り返さず、以下のプロットポイントだけを順に描写してください：\n{pt_lines}\n"
                f"上記の最後の点まで書いたら自然に区切り、後半のプロットポイントや「{DELIM}」はまだ書かないでください。"
            )
        anti = "\n「Aではなく、B」型の否定反転構文は避け、具体的な事実や動作を直接書いてください。"
        return prev_block + head + anti + (("\n" + _author_req(note)) if note else "") + (("\n" + fmt) if is_last else "")
    prev_block = ("\n\n【本章目前已寫正文（請直接無縫接續，不要重複前文）】\n" + written) if written else ""
    if is_first:
        head = (
            f"\n\n【任務】這是第{n}章的分段寫作（第 {k + 1}/{total} 段，本段目標約 {chunk_target} 字）。"
            f"第一行先寫「# 第{n}章 章名」，接著**只寫以下這些情節點**，照順序展開成具體場景、動作與對白：\n{pt_lines}\n"
            f"寫完上面最後一點就自然收束本段，**不要提前寫後面還沒輪到的情節點，也不要輸出「{DELIM}」或匯報**。"
        )
    elif is_last:
        head = (
            f"\n\n【任務】請無縫接續上方正文，寫完第{n}章的最後一段（第 {k + 1}/{total} 段，本段目標約 {chunk_target} 字）。"
            f"**不要重複寫章標題**，照順序寫完以下剩餘情節點：\n{pt_lines}\n"
            "章尾停在章綱預定的具體畫面或鉤子，不寫感悟或預告；正文結束後再依下方格式補上匯報。"
        )
    else:
        head = (
            f"\n\n【任務】請無縫接續上方正文，寫第{n}章的第 {k + 1}/{total} 段（本段目標約 {chunk_target} 字）。"
            f"**不要重複寫章標題**，只寫以下這些情節點，照順序展開成具體場景、動作與對白：\n{pt_lines}\n"
            f"寫完上面最後一點就自然收束本段，**不要提前寫後面還沒輪到的情節點，也不要輸出「{DELIM}」或匯報**。"
        )
    anti = "\n避免使用「不是……而是……／這不是……這是……／不是……是……／並非……而是……」這類否定翻轉句式，直接正寫具體動作與事實。"
    return prev_block + head + anti + (("\n" + _author_req(note)) if note else "") + (("\n" + fmt) if is_last else "")


def _write_chunked(c, n, ctx_text, target, pts, pts_per_call, note, out_tok):
    """把章綱情節點按 pts_per_call 分批接力寫完，再組合成完整章節（含末段匯報）。"""
    lang = lang_mod.book_lang(c.book)
    unit = lang_mod.unit_zh(lang)
    groups = [pts[i:i + pts_per_call] for i in range(0, len(pts), pts_per_call)]
    total = len(groups)
    pieces = []
    final_report = ""
    last_msgs = None
    idx_base = 1
    for k, chunk in enumerate(groups):
        if c.job.status == "cancelled":
            return "", last_msgs
        chunk_target = max(350, int(round(target * len(chunk) / float(len(pts)) / 50.0) * 50))
        pt_lines = "\n".join("%d. %s" % (idx_base + j, pt) for j, pt in enumerate(chunk))
        c.job.emit("log", text="第%d章 分段寫作 %d/%d（情節點 %d～%d，目標約 %d %s）"
                   % (n, k + 1, total, idx_base, idx_base + len(chunk) - 1, chunk_target, unit))
        written = "\n\n".join(pieces)
        user = ctx_text + _chunk_prompt(lang, n, k, total, pt_lines, chunk_target, written, note, fmt_rule(n))
        msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
        raw = c.call(msgs, max_tokens=out_tok, label="寫第%d章（%d/%d）" % (n, k + 1, total), stage="draft",
                     recover={"chapter": n, "kind": "chapter"} if k == total - 1 else None)
        body, rep = _clean_chunk_text(raw, k == 0, k == total - 1)
        if body:
            pieces.append(body)
        if rep:
            final_report = rep
        last_msgs = msgs
        idx_base += len(chunk)
    combined = "\n\n".join(pieces)
    if final_report:
        combined = combined + "\n\n" + DELIM + "\n" + final_report
    return combined, last_msgs


def _ensure_contract(c):
    """寫章／改稿前檢查來源雜湊，必要時重建續寫合約（失敗只記錄日誌，不阻斷寫作）。"""
    try:
        contract.ensure(c.book)
    except Exception as e:
        c.job.emit("log", text="續寫合約更新失敗（沿用現有合約）：%s" % e)


def act_write(c, p):
    a = int(p.get("from") or 0)
    b = int(p.get("to") or a)
    if not a:
        raise NativeError("請指定要寫第幾章")
    a, b = min(a, b), max(a, b)
    b = min(b, a + 2)
    note = (p.get("note") or "").strip()
    raw_ppc = p.get("points_per_call")
    try:
        ppc = int(raw_ppc) if (raw_ppc not in (None, "")) else int(c.opts.get("write_points_per_call") or 0)
    except (TypeError, ValueError):
        ppc = 0
    reports = []
    _ensure_contract(c)
    for n in range(a, b + 1):
        if c.job.status == "cancelled":
            return
        _, card_text = context.card_text(c.book, n)
        if not card_text:
            raise NativeError("第%d章還沒有章綱，請先排章綱。" % n)
        target = _target_chars(c.book, n)
        out_tok = _out_tokens(c, target)
        ctx_text, used, dropped = context.for_chapter(c.book, c.plugin_dir, n, c.budget(out_tok),
                                                      prev_from_candidate=(n > a),
                                                      recall_on=bool(c.opts.get("recall", True)),
                                                      recall_k=int(c.opts.get("recall_paragraphs") or 6),
                                                      compact=_is_compact(c),
                                                      target_length=target)
        if dropped:
            c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
        c.job.emit("log", text="第%d章：上下文約 %d tokens，目標 %d %s"
                   % (n, used, target, lang_mod.unit_zh(lang_mod.book_lang(c.book))))
        c.job.emit("log", text=context.last_breakdown())
        fast = bool(p.get("fast"))
        rec = _reconcile(c, n, prev_from_candidate=(n > a)) if (not fast and c.opts.get("reconcile_before_write", True)) else None
        if rec:
            ctx_text += "\n\n" + goals.reconcile_block(rec)
        pts = _extract_plot_points(card_text) if ppc > 0 else []
        chunked = ppc > 0 and len(pts) > ppc
        if chunked:
            out, msgs = _write_chunked(c, n, ctx_text, target, pts, ppc, note, out_tok)
            if c.job.status == "cancelled":
                return
        else:
            user = ctx_text + _P()["task_write"].format(n=n, target=target, note=("\n" + _author_req(note)) if note else "", fmt=fmt_rule(n))
            msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
            out = c.call(msgs, max_tokens=out_tok, label="寫第%d章" % n, stage="draft",
                         recover={"chapter": n, "kind": "chapter"})
        title, text, report = _split_output(out, n, _card_title(c.book, n))
        # 文風閉環：偏離本書文風超過門檻就帶「數字目標＋作者原句」重寫一次（最多一次）
        ev, style_notes = style_loop.evaluate(c.book, text), []
        allow_style_retry = (not fast) and ev["verdict"] == "off" and c.opts.get("style_retry", True)
        if allow_style_retry and chunked and not c.opts.get("style_retry_chunked", False):
            c.job.emit("log", text="%s；分段寫作模式預設略過單次整章文風重寫（可在設定開啟）" % style_loop.summary(ev))
            style_notes.append("分段寫作模式已略過單次整章文風重寫（保留原稿篇幅）")
            allow_style_retry = False
        if allow_style_retry:
            c.job.emit("log", text="%s；帶數字與作者原句重寫一次" % style_loop.summary(ev))
            try:
                old_len = project.count_chars(text)
                fb = style_loop.feedback(c.book, ev, n=n, min_chars=old_len)
                if chunked:
                    retry_msgs = [
                        {"role": "system", "content": c.sys()},
                        {"role": "user", "content": ctx_text},
                        {"role": "assistant", "content": out},
                        {"role": "user", "content": fb},
                    ]
                else:
                    retry_msgs = msgs + [{"role": "assistant", "content": out}, {"role": "user", "content": fb}]
                out2 = c.call(retry_msgs, max_tokens=out_tok, label="寫第%d章（文風重寫）" % n, stage="draft")
                t2, x2, r2 = _split_output(out2, n, _card_title(c.book, n))
                ev2 = style_loop.evaluate(c.book, x2)
                len_ok, _ol, _nl = _style_len_ok(text, x2)
                if not len_ok:
                    style_notes.append("重寫後字數縮水（%d → %d），保留原稿" % (_ol, _nl))
                elif _better_style(ev, ev2):
                    title, text = t2, x2
                    report = (report + "\n" + r2).strip()
                    style_notes.append("重寫後：%s" % style_loop.summary(ev2))
                    ev = ev2
                elif ev2.get("rows"):
                    style_notes.append("重寫後更偏離（%s），保留原稿" % style_loop.summary(ev2))
                else:
                    style_notes.append("重寫那版量不出文風（%s），保留原稿" % ev2.get("verdict"))
            except Exception as e:
                style_notes.append("文風重寫失敗（%s），保留原稿" % e)
        if ev.get("rows"):
            style_notes.append(style_loop.summary(ev))
            if ev["verdict"] == "off":
                style_notes.append("仍偏離門檻；下面是 13 指標的目標／實際，可決定要不要手改。")
            c.job.emit("log", text=style_loop.summary(ev))
        rel, fixed = _save_candidate(c, n, title, text)
        res, chk = _check_summary(c, rel)
        # 簡體字是「必須修」等級的錯，而且 OpenCC 逐字對照是安全的 → 直接改掉並列出來
        res, fixnote = _fix_simplified(c, rel, res)
        if fixnote:
            chk = _summary_of(res)
        msgs.append({"role": "assistant", "content": out})
        c.save_messages(msgs, {"kind": "chapter", "chapter": n})
        parts = ["**第%d章《%s》候選稿已存到 %s**" % (n, title, rel), report or "（模型沒有附匯報）"]
        if rec:
            parts.append(goals.reconcile_md(rec))
        if (not fast) and c.opts.get("goal_check_after_write", True):
            g = _goal_check(c, n, rel)
            if g:
                parts.append(g)
        parts.append(chk + ("（已自動修正標點 %d 處）" % fixed if fixed else "")
                     + ("（%s）" % fixnote if fixnote else ""))
        if style_notes:
            parts.append("**文風**\n" + "\n".join(style_notes) + ("\n\n" + style_loop.table_md(ev) if ev.get("rows") else ""))
        reports.append("\n\n".join(parts))
    c.job.result = "\n\n---\n\n".join(reports) + "\n\n候選稿請在章節頁審閱，採用後會回寫追蹤資料。"


def _rewrite(c, no, src_text, instruction, label):
    _ensure_contract(c)
    target = max(project.count_chars(src_text), 500)
    out_tok = _out_tokens(c, target)
    ctx_text, used, dropped = context.for_chapter(c.book, c.plugin_dir, no, c.budget(out_tok + context.est_tokens(src_text)),
                                                  include_craft=False,
                                                  recall_on=bool(c.opts.get("recall", True)),
                                                  recall_k=int(c.opts.get("recall_paragraphs") or 6),
                                                  compact=_is_compact(c))
    user = ctx_text + _P()["ctx_draft"] + context.body(src_text) + _P()["task_rewrite"].format(instr=instruction, fmt=fmt_rule(no))
    msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=out_tok, label=label, stage="draft", recover={"chapter": no, "kind": "chapter"})
    msgs.append({"role": "assistant", "content": out})
    c.save_messages(msgs, {"kind": "chapter", "chapter": no})
    return _split_output(out, no, _card_title(c.book, no))


def act_reject(c, p):
    no = int(p.get("chapter"))
    path, src = context.chapter_text(c.book, no, (layout.CANDIDATES,))
    if not src:
        raise NativeError("第%d章沒有候選稿" % no)
    note = (p.get("note") or "").strip() or _P()["reject_default"]
    title, text, report = _rewrite(c, no, src, _P()["reject_instr"].format(note=note), "改寫第%d章候選稿" % no)
    rel, _ = _save_candidate(c, no, title, text)
    _, chk = _check_summary(c, rel)
    c.job.result = "**第%d章候選稿已改寫（%s）**\n\n%s\n\n%s" % (no, rel, report, chk)


def act_revise(c, p):
    no = int(p.get("chapter"))
    path, src = context.chapter_text(c.book, no, (layout.MANUSCRIPT,))
    if not src:
        raise NativeError("第%d章還沒有正文" % no)
    note = (p.get("note") or "").strip()
    if not note:
        raise NativeError("請說明要怎麼改")
    title, text, report = _rewrite(c, no, src, _P()["revise_instr"].format(note=note), "改第%d章" % no)
    rel, _ = _save_candidate(c, no, title, text)
    _, chk = _check_summary(c, rel)
    c.job.result = ("**改好的第%d章放在候選稿（%s）**，原本的正文沒有動。採用後會覆蓋正文並重新回寫追蹤。\n\n%s\n\n%s"
                    % (no, rel, report, chk))


def act_deslop(c, p):
    """去 AI 味：結果存成一份待確認的修訂（逐段對照、逐處列出原因），不直接覆蓋稿子。
    p["auto_apply"]（整章自動流程）：跑完直接全部套用。"""
    no = int(p.get("chapter"))
    where = layout.CANDIDATES if p.get("candidate") else layout.MANUSCRIPT
    path, src = context.chapter_text(c.book, no, (where,))
    if not src:
        raise NativeError("第%d章沒有%s" % (no, "候選稿" if where == layout.CANDIDATES else "正文"))  # literal-ok: 錯誤訊息文字
    pending = revision.load_revision(c.book, no)
    if pending and not p.get("auto_apply"):
        raise NativeError("第%d章還有一份待確認的修訂（%d 處變更）。請先到章節頁的「修訂對照」套用或捨棄，再去 AI 味。" % (no, pending["changes"]))
    res = c.checker.check_file(os.path.join(c.book, path), c.checker.load_whitelist(c.book))
    P = _P()
    finds = "\n".join(P["deslop_line"].format(line=f["行"] or P["whole_chapter"], level=f["等級"], kind=f["類型"], frag=f["片段"], fix=f["建議"])
                      for f in res["問題"][:60]) or P["deslop_none"]
    target = project.count_chars(src)
    out_tok = _out_tokens(c, target)
    ref, used, dropped = context.for_deslop(c.book, c.plugin_dir, c.budget(out_tok + context.est_tokens(src) + 2000))
    user = (ref + P["deslop_findings_head"] + finds + P["deslop_src_head"] + context.body(src) +
            P["task_deslop"]
            + revision.change_table_rule() + "\n" +
            ((_author_req(p["note"].strip()) + "\n") if (p.get("note") or "").strip() else "") + fmt_rule(no))
    msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=out_tok, label="去 AI 味：第%d章" % no, stage="draft")
    title, text, report = _split_output(out, no, _card_title(c.book, no))
    # 文風閉環：去 AI 味之後也可能把語感洗掉，偏離太多就重寫一次
    ev, style_notes = style_loop.evaluate(c.book, text), []
    if ev["verdict"] == "off" and c.opts.get("style_retry", True):
        c.job.emit("log", text="%s；帶數字與作者原句重寫一次" % style_loop.summary(ev))
        try:
            old_len = project.count_chars(text)
            retry_msgs = msgs + [{"role": "assistant", "content": out},
                                 {"role": "user", "content": style_loop.feedback(c.book, ev, n=no, min_chars=old_len)}]
            out2 = c.call(retry_msgs, max_tokens=out_tok, label="去 AI 味：第%d章（文風重寫）" % no, stage="draft")
            _t2, x2, r2 = _split_output(out2, no, _card_title(c.book, no))
            ev2 = style_loop.evaluate(c.book, x2)
            len_ok, _ol, _nl = _style_len_ok(text, x2)
            if not len_ok:
                style_notes.append("重寫後字數縮水（%d → %d），保留原本的去 AI 味結果" % (_ol, _nl))
            elif _better_style(ev, ev2):
                text = x2
                report = (report + "\n" + r2).strip()
                style_notes.append("重寫後：%s" % style_loop.summary(ev2))
                ev = ev2
            elif ev2.get("rows"):
                style_notes.append("重寫後更偏離（%s），保留原本的去 AI 味結果" % style_loop.summary(ev2))
            else:
                style_notes.append("重寫那版量不出文風（%s），保留原本的去 AI 味結果" % ev2.get("verdict"))
        except Exception as e:
            style_notes.append("文風重寫失敗（%s），保留原本結果" % e)
    if ev.get("rows"):
        style_notes.append(style_loop.summary(ev))
        c.job.emit("log", text=style_loop.summary(ev))
    fixed, _ = c.checker.fix_punct(text)
    if pending:
        revision.discard_revision(c.book, no)
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "deslop", "chapter": no, "path": path})
    c.job.result = deslop_result(c.book, c.job.book_id, no, path, src, title, fixed, report, c.prov.get("id"),
                                 auto_apply=bool(p.get("auto_apply")), checker=c.checker)
    if style_notes:
        c.job.result += "\n\n**文風**\n" + "\n".join(style_notes) + ("\n\n" + style_loop.table_md(ev) if ev.get("rows") else "")


def deslop_result(book, book_id, no, path, src, title, text, report, provider, auto_apply=False, checker=None):
    """把去 AI 味的結果存成待確認修訂（或直接全部套用），回傳匯報文字。Claude Code 與 API 模型共用。"""
    items = revision.parse_change_table(report)
    rec = revision.save_revision(book, no, path, src, title, text, "去 AI 味", report, provider, kind="deslop", items=items)
    n = sum(1 for b in revision.diff_blocks(src, text) if b["type"] == "change")
    if auto_apply:
        r = revision.apply_revision(book, no, {}, checker)
        return "**第%d章已去 AI 味（%s）**：%d 處段落變更，全部套用（整章自動流程）；原稿已備份到 %s\n\n%s%s" % (
            no, path, n, r["backup"], report, ("\n\n" + r["fidelity"]) if r.get("fidelity") else "")
    preview = fidelity.compare(book, src, text) if rec else []
    return ("**第%d章去 AI 味好了，等你逐段確認**（%s，%d 處段落變更、逐處清單 %d 條）。稿子還沒被改動；"
            "到 [第%d章的修訂對照](#/b/%s/ch/%d?tab=revision) 逐段選「修訂」或「原文」後按「套用」，會寫回 %s（原檔先備份）。\n\n%s%s" % (
                no, path, n, len(items), no, urllib.parse.quote(book_id), no, path, report,
                ("\n\n**保真檢查（全部套用的話）**\n" + "\n".join("- %s：%s" % (x["kind"], x["text"]) for x in preview)) if preview else ""))


def _writeback(c, no):
    path, text = context.chapter_text(c.book, no, (layout.MANUSCRIPT,))
    if not text:
        raise NativeError("第%d章沒有正文" % no)
    title = project.chapter_title(path, text) or _card_title(c.book, no)
    out_tok = _out_tokens(c)
    tracked = tracking.tracked_to(c.book)
    revision = bool(tracked and no < tracked)
    ctx_text, used, dropped = context.for_writeback(c.book, no, text, c.budget(out_tok))
    task = _P()["task_writeback"].format(n=no)
    if revision:
        task += tracking.revision_note(tracked, no)
    user = ctx_text + _P()["task_h"] + task + "\n" + tracking.writeback_schema()
    msgs = [{"role": "system", "content": c.sys("json_short")},
            {"role": "user", "content": user}]
    out = c.call(msgs, json_mode=True, max_tokens=out_tok, label="整理第%d章的追蹤資料" % no, stage="structured")
    try:
        data = providers.parse_json(out)
    except providers.ProviderError:
        if c.truncated:
            # 被截斷：不要把半截輸出接回去（模型會從頭再想一次），改成放寬上限重來
            more = min(out_tok * 2, 131072)
            c.job.emit("log", text="輸出被截斷，放寬上限到 %d tokens 重新產生……" % more)
            out = c.call(msgs, json_mode=True, max_tokens=more, label="重新產生 JSON", stage="structured")
        else:
            c.job.emit("log", text="JSON 格式有誤，請模型重新輸出一次……")
            msgs2 = msgs + [{"role": "assistant", "content": out},
                            {"role": "user", "content": _P()["json_retry"]}]
            out = c.call(msgs2, json_mode=True, max_tokens=out_tok, label="重新輸出 JSON", stage="structured")
        try:
            data = providers.parse_json(out)
        except providers.ProviderError as e:
            raise NativeError("%s。%s" % (e, "輸出仍被截斷，請到設定調高「最大輸出」後再試。" if c.truncated else "可以再試一次，或改用其他模型。"))
    data = _lang_check(c, msgs, out, _en(c, data, "整理第%d章的追蹤資料" % no), "整理第%d章的追蹤資料" % no, out_tok, conv=_en)
    log = tracking.apply_writeback(c.book, no, title, project.count_chars(text), data, revision=revision)
    if revision:
        log.append("（修訂舊章：狀態卡與角色狀態保留第%d章的版本）" % tracked)
    committed = tracking.git_commit(c.book, "第%03d章 %s" % (no, title))
    return "**第%d章《%s》追蹤已回寫**：%s%s\n\n%s%s" % (
        no, title, "、".join(log), "；已 git 提交" if committed else "", str(data.get("report") or "").strip(),
        wb_check.run(c.book, no, revision, data))


def act_accept(c, p):
    c.job.result = _writeback(c, int(p.get("chapter")))


def act_sync(c, p):
    fm, _ = project.split_frontmatter(context.read(c.book, layout.STATE_CARD))
    m = re.search(r"\d+", str(fm.get("updated_through") or ""))
    done = int(m.group(0)) if m else 0
    todo = sorted(n for n in project._scan_dir(layout.path(c.book, layout.MANUSCRIPT)) if n > done)
    if not todo:
        c.job.result = "追蹤資料已經是最新的（更新至第%d章）。" % done
        return
    outs = []
    for n in todo:
        if c.job.status == "cancelled":
            return
        outs.append(_writeback(c, n))
    c.job.result = "\n\n".join(outs)


def review_report_format(c):
    """審查報告的格式說明：繁中照 skill 的 fix-routing.md 第四節；其他語言用語言包裡內建的。"""
    built_in = _P()["review_report_format"]
    if built_in:
        return built_in
    fmt = context.skill_ref(c.plugin_dir, "novel-review/references/fix-routing.md")
    m = re.search(r"## 四、報告格式(.*)", fmt, re.S)
    return m.group(1) if m else ""


def act_review(c, p):
    a = int(p.get("from") or 1)
    b = int(p.get("to") or a)
    a, b = min(a, b), max(a, b)
    out_tok = _out_tokens(c)
    ctx_text, used, dropped = context.for_review(c.book, c.plugin_dir, a, b, c.budget(out_tok))
    if dropped:
        c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
        c.job.emit("log", text=context.last_breakdown())
    user = ctx_text + _P()["task_review"].format(a=a, b=b, fmt=review_report_format(c))
    msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=out_tok, label="審查第%d～%d章" % (a, b), stage="review")
    d = layout.path(c.book, layout.STUDIO_REVIEWS)
    os.makedirs(d, exist_ok=True)
    fn = layout.chapter_range_file(a, b, time.strftime("%Y%m%d-%H%M"))
    with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
        f.write(out)
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "chat"})
    c.job.result = out + "\n\n（報告已存到 .studio/reviews/%s）" % fn


def act_free(c, p):
    q = (p.get("text") or "").strip()
    if not q:
        raise NativeError("指令是空的")
    if native_files.is_design_request(q):
        # 設定設計：直接把產出存成草稿（bible/drafts/），不用再手動貼
        native_files.run_spec(c, {"text": q}, native_files.spec_design_draft, c.sys(), draft_only=True)
        return
    ctx_text, used, dropped = context.for_chat(c.book, c.budget(4000), query=q)
    msgs = [{"role": "system", "content": c.sys("discuss")},
            {"role": "user", "content": ctx_text + _P()["author_h"] + q}]
    out = c.call(msgs, max_tokens=_out_tokens(c), label="回答", stage="plan")
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "chat"})
    c.job.result = out


def act_reply(c, p):
    parent = c.job.resume
    data = load_messages(c.book, parent) if parent else None
    if not data:
        raise NativeError("找不到上一輪的對話紀錄，無法接續。")
    msgs = data["messages"]
    extra = data.get("extra") or {}
    user_text = p.get("text", "")
    msgs.append({"role": "user", "content": user_text})
    call_msgs = msgs
    if extra.get("kind") == "files":
        # 送給模型時附帶寫檔與路徑提醒（不疊進歷史，避免多輪膨脹）
        call_msgs = msgs[:-1] + [{"role": "user", "content": user_text + prompts.cur()["reply_files_hint"]}]
    out = c.call(call_msgs, max_tokens=_out_tokens(c), label="回覆", stage=extra.get("stage") or "plan")
    msgs.append({"role": "assistant", "content": out})
    c.save_messages(msgs, extra)
    if extra.get("kind") == "files":
        c.job.result = native_files.reply_files(c, out)
    elif extra.get("kind") == "chapter" and (DELIM in out or re.match(r"\s*#\s*第\s*\d+\s*章", out)):
        no = int(extra["chapter"])
        title, text, report = _split_output(out, no, _card_title(c.book, no))
        rel, _ = _save_candidate(c, no, title, text)
        _, chk = _check_summary(c, rel)
        c.job.result = "**第%d章候選稿已更新（%s）**\n\n%s\n\n%s" % (no, rel, report, chk)
    else:
        c.job.result = out


# ---------------------------------------------------------------------------
# 寫稿前定稿對帳
# ---------------------------------------------------------------------------
def _reconcile(c, no, prev_from_candidate=False):
    """比對章綱必須事件與已定稿事實。沒有任何已定稿資料（新書第一章）或解析失敗時回傳 None。"""
    has_facts = tracking.tracked_to(c.book) > 0 or bool(context.chapter_text(c.book, no - 1, (layout.MANUSCRIPT, layout.CANDIDATES))[1])
    if not has_facts:
        return None
    _, card = context.card_text(c.book, no)
    gl = goals.freeze_goals(card)
    if not gl:
        return None
    pk = context.Pack(c.budget(_out_tokens(c)))
    pk.add(0, "第%d章章綱必須事件" % no, "\n".join("- " + g["text"] for g in gl))
    pk.add(0, "第%d章章綱全文" % no, context.body(card))
    pk.add(1, "狀態卡（已定稿）", context.body(context.read(c.book, layout.STATE_CARD)))
    prev_path, prev = context.chapter_text(c.book, no - 1, (layout.CANDIDATES, layout.MANUSCRIPT) if prev_from_candidate else (layout.MANUSCRIPT, layout.CANDIDATES))
    if prev:
        pk.add(1, "上一章結尾", context.body(prev)[-1500:], keep="tail")
    for e in context.mentioned_entities(c.book, card):
        st = context.read(c.book, layout.entry(layout.CHARACTER_STATES, e["name"]))
        if st:
            pk.add(2, "角色目前狀態：%s" % e["name"], context.body(st))
    pk.add(2, "時間線（作者真相與讀者已知）",
           context.timeline_for(c.book, card + "\n" + (context.body(prev)[-1500:] if prev else ""), no, pk=pk))
    pk.add(2, context.READER_TITLE, context.reader_for(c.book, card, no, pk=pk))
    pk.add(3, context.RELATION_TITLE, context.relations_for(c.book, card, pk=pk))
    pk.add(3, "相關伏筆", context.foreshadow_for(c.book, card, no, pk=pk))
    pk.add(3, "前幾章摘要", context.recent_summaries(c.book, no))
    ctx_text, used, dropped = pk.build()
    msgs = [{"role": "system", "content": c.sys("json")},
            {"role": "user", "content": ctx_text + _P()["task_h"] + _P()["task_reconcile"].format(n=no, schema=goals.reconcile_schema())}]
    try:
        out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label="寫第%d章前對帳" % no, stage="structured")
        rec = goals.parse_reconcile(providers.parse_json(out))
    except (providers.ProviderError, ValueError) as e:
        c.job.emit("log", text="對帳失敗，略過這一步：%s" % e)
        return None
    if not rec:
        c.job.emit("log", text="對帳結果格式不符，略過這一步。")
    return rec


# ---------------------------------------------------------------------------
# 章綱目標逐項核對
# ---------------------------------------------------------------------------
def _goal_check(c, no, rel=None):
    """核對一章（預設候選稿優先）。回傳匯報文字；沒有章綱目標時回傳空字串。"""
    _, card = context.card_text(c.book, no)
    gl = goals.freeze_goals(card)
    if not gl:
        return ""
    if rel:
        text = context.read(c.book, rel)
    else:
        rel, text = goals.target(c.book, no, prefer_candidate=True)
    if not text:
        return ""
    user = goals.build_prompt(no, gl, context.body(text))
    msgs = [{"role": "system", "content": c.sys("json")}, {"role": "user", "content": user}]
    try:
        out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label="核對第%d章章綱" % no, stage="review")
        data = providers.parse_json(out)
    except providers.ProviderError as e:
        c.job.emit("log", text="章綱核對失敗：%s" % e)
        return ""
    items = goals.verify(gl, data, text)
    goals.save(c.book, no, rel, text, items, c.prov.get("id"))
    return goals.report_md(no, items)


def act_goal_check(c, p):
    no = int(p.get("chapter"))
    rel = None
    if p.get("candidate"):
        rel = context.chapter_text(c.book, no, (layout.CANDIDATES,))[0]
    r = _goal_check(c, no, rel)
    if not r:
        raise NativeError("第%d章沒有章綱情節點或沒有正文，無法核對。" % no)
    c.job.result = r


# ---------------------------------------------------------------------------
# 單章審查（逐條意見）→ 勾選 → 修訂（逐段對照）
# ---------------------------------------------------------------------------
def _review_target(c, no, p):
    if p.get("path"):
        return p["path"], context.read(c.book, p["path"])
    if p.get("candidate"):
        return context.chapter_text(c.book, no, (layout.CANDIDATES,))
    return goals.target(c.book, no, prefer_candidate=True)


def act_review_notes(c, p):
    no = int(p.get("chapter"))
    rel, text = _review_target(c, no, p)
    if not text:
        raise NativeError("第%d章沒有可以審查的稿子" % no)
    with context.filter_scope(compact=_is_compact(c)):
        pk = context.Pack(c.budget(_out_tokens(c) + context.est_tokens(text)))
        pk.add(0, "審查清單", context.skill_ref(c.plugin_dir, "novel-review/references/checklist.md"))
        pk.add(0, "本書規則", context.book_rules(c.book))
        pk.add(1, "本書文風（作者允許的寫法不算問題）", context.body(context.read(c.book, layout.STYLE)))
        pk.add(1, "共用作者偏好（「常犯的毛病」要特別檢查）", shared.prefs_for_context(c.book))
        _, card = context.card_text(c.book, no)
        pk.add(1, "第%d章章綱" % no, context.body(card))
        prev_path, prev = context.chapter_text(c.book, no - 1, (layout.MANUSCRIPT,))
        if prev:
            pk.add(1, "前一章結尾", context.body(prev)[-1200:], keep="tail")
        pk.add(2, "狀態卡", context.body(context.read(c.book, layout.STATE_CARD)))
        for e in context.mentioned_entities(c.book, text):
            pk.add(2, "設定：%s" % e["name"], context.body(context.read(c.book, e["file"])))
            st = context.read(c.book, layout.entry(layout.CHARACTER_STATES, e["name"]))
            if st:
                pk.add(2, "角色目前狀態：%s" % e["name"], context.body(st))
        pk.add(3, context.READER_TITLE, context.reader_for(c.book, text + "\n" + card, no, pk=pk))
        pk.add(3, context.RELATION_HISTORY_TITLE, context.relations_for(c.book, text + "\n" + card, pk=pk, history=True))
        pk.add(3, "時間線", context.timeline_for(c.book, text + "\n" + card, no, pk=pk))
        pk.add(3, "伏筆", context.foreshadow_for(c.book, text + "\n" + card, no, pk=pk))
        ctx_text, used, dropped = pk.build()
    user = (ctx_text + _P()["ctx_review_target"].format(rel=rel) + context.body(text) +
            _P()["task_review_notes"] +
            ((_author_req(p["note"].strip()) + "\n") if (p.get("note") or "").strip() else "") + revision.review_schema())
    msgs = [{"role": "system", "content": c.sys("json")}, {"role": "user", "content": user}]
    out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label="審查第%d章" % no, stage="review")
    rec = revision.normalize_review(providers.parse_json(out), text)
    rec = revision.merge_local_checks(rec, c.book, rel, c.checker)
    rec = revision.save_review(c.book, no, rel, text, rec, c.prov.get("id"))
    c.job.result = revision.review_md(no, rec)


def _cold_json(c, msgs, label, isolated=False):
    """冷讀的兩次呼叫：要思考，所以走 review 階段；JSON 壞掉時請模型重出一次。"""
    out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label=label, stage="review", isolated=isolated)
    try:
        return providers.parse_json(out)
    except providers.ProviderError:
        c.job.emit("log", text="JSON 格式有誤，請模型重新輸出一次……")
    out = c.call(msgs + [{"role": "assistant", "content": out}, {"role": "user", "content": _P()["json_retry_short"]}],
                 json_mode=True, max_tokens=_out_tokens(c), label=label + "（重試）", stage="review", isolated=isolated)
    return providers.parse_json(out)


def act_cold_read(c, p):
    """冷讀審稿：第一次只給正文與前情，第二次才拿作者資料比對（見 cold_read.py）。"""
    no = int(p.get("chapter"))
    rel, text = _review_target(c, no, p)
    if not text:
        raise NativeError("第%d章沒有可以審查的稿子" % no)
    room = c.budget(_out_tokens(c) + context.est_tokens(text))
    so_far, dropped, has_prev = cold_read.story_so_far(c.book, no, room)
    if no > 1 and not has_prev:
        c.job.emit("log", text="提醒：前一章還沒有採用的正文，冷讀會缺前情，「沒看懂」可能偏多。")
    if dropped:
        c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
    rep = cold_read.normalize_report(
        _cold_json(c, cold_read.read_messages(no, so_far, text), "冷讀第%d章" % no, isolated=True))
    if not rep["story"]:
        raise NativeError("模型沒有回傳冷讀結果，請再試一次或換一個執行者。")
    with context.filter_scope(compact=_is_compact(c)):
        msgs, dropped = cold_read.compare_messages(
            c.book, no, rel, text, rep, c.sys("json"),
            c.budget(_out_tokens(c) + context.est_tokens(text) + context.est_tokens(cold_read.report_text(rep))))
    if dropped:
        c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
    rv = cold_read.to_review(_cold_json(c, msgs, "比對第%d章的安排" % no), text)
    rec = revision.save_cold(c.book, no, rel, text, rv, rep, c.prov.get("id"))
    c.job.result = cold_read.result_md(no, rec, len(rv["items"]))


def act_revise_notes(c, p):
    no = int(p.get("chapter"))
    rv = revision.load_review(c.book, no)
    ids = p.get("ids") or []
    extra = (p.get("extra") or "").strip()
    notes = revision.notes_text(rv, ids, extra)
    if not notes:
        raise NativeError("請至少勾選一條審查意見，或寫下你自己的修改意見。")
    rel = (rv or {}).get("path") or goals.target(c.book, no, prefer_candidate=True)[0]
    text = context.read(c.book, rel) if rel else ""
    if not text:
        raise NativeError("第%d章沒有可以修訂的稿子" % no)
    _ensure_contract(c)
    out_tok = _out_tokens(c)
    ctx_text, used, dropped = context.for_chapter(c.book, c.plugin_dir, no, c.budget(out_tok + context.est_tokens(text)),
                                                  include_craft=False,
                                                  recall_on=bool(c.opts.get("recall", True)),
                                                  recall_k=int(c.opts.get("recall_paragraphs") or 6),
                                                  compact=_is_compact(c))
    ai_hint = _P()["task_revise_ai_hint"] if p.get("ai_cleanup") else ""
    user = (ctx_text + _P()["ctx_draft_rel"].format(rel=rel) + context.body(text) +
            _P()["ctx_notes"] + notes +
            _P()["task_revise_notes"].format(fmt=fmt_rule(no)) + ai_hint)
    msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=out_tok, label="修訂第%d章" % no, stage="draft", recover={"chapter": no, "kind": "chapter"})
    title, new_text, report = _split_output(out, no, _card_title(c.book, no))
    revision.save_revision(c.book, no, rel, text, title, new_text, notes, report, c.prov.get("id"))
    n = sum(1 for b in revision.diff_blocks(text, new_text) if b["type"] == "change")
    c.job.result = ("**第%d章修訂好了**：共 %d 處段落變更，原稿沒有被改動。請到章節頁逐段選擇要保留原文還是採用修訂，再按「套用」。\n\n%s"
                    % (no, n, report or ""))


def act_recover_continue(c, p):
    rec = recovery.load(c.book, p.get("id"))
    no = rec.get("chapter")
    if not no:
        raise NativeError("這份恢復稿不屬於任何章節，無法續寫；可以直接複製內容使用。")
    no = int(no)
    partial = rec["text"]
    _ensure_contract(c)
    out_tok = _out_tokens(c)
    ctx_text, used, dropped = context.for_chapter(c.book, c.plugin_dir, no, c.budget(out_tok + context.est_tokens(partial)),
                                                  include_craft=False, prev_from_candidate=True,
                                                  recall_on=bool(c.opts.get("recall", True)),
                                                  recall_k=int(c.opts.get("recall_paragraphs") or 6),
                                                  compact=_is_compact(c))
    target = _target_chars(c.book, no)
    user = (ctx_text + _P()["ctx_partial"] + partial +
            _P()["task_recover"].format(n=no, target=target, chars=rec.get("chars", 0), delim=DELIM))
    msgs = [{"role": "system", "content": c.sys()}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=out_tok, label="續寫第%d章" % no, stage="draft",
                 recover={"chapter": no, "kind": "chapter", "prefix": partial})
    addition, report = (out.split(DELIM, 1) + [""])[:2]
    full = recovery.compose(partial, addition)
    title, text, _ = _split_output(full, no, _card_title(c.book, no))
    rel, fixed = _save_candidate(c, no, title, text)
    recovery.discard(c.book, rec["id"])
    _, chk = _check_summary(c, rel)
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "chapter", "chapter": no})
    c.job.result = "**第%d章已接著寫完，存成候選稿（%s）**\n\n%s\n\n%s" % (no, rel, report.strip(), chk)


# ---------------------------------------------------------------------------
# 插圖：場景描述、視覺卡（只要一小段 JSON，提示詞由工作台組裝）
# ---------------------------------------------------------------------------
def illust_inputs(book, p):
    """回傳 (kind, passage, 角色項目, 地點項目)。"""
    target = p.get("target") or ""
    kind = "cover" if target == "cover" else "entity" if target.startswith("entity:") else "chapter"
    ents = illust.entity_cards(book)
    by = {e["name"]: e for e in ents}
    chars = [by[n] for n in p.get("chars") or [] if n in by and by[n]["kind"] == "角色"]
    places = [by[n] for n in p.get("places") or [] if n in by and by[n]["kind"] != "角色"]
    passage = p.get("passage") or ""
    if kind == "entity":
        f = target.split(":", 1)[1]
        passage = project.read_text(os.path.join(book, f))
        own = next((e for e in ents if e["file"] == f), None)
        if own and own["kind"] == "角色" and own not in chars:
            chars.insert(0, own)
        elif own and own["kind"] != "角色" and own not in places:
            places.insert(0, own)
    if kind == "chapter" and not passage.strip():
        raise NativeError("請先挑一段要畫的片段")
    return kind, passage, chars, places


def save_illust_result(book, p, data, prov_id):
    kind, passage, chars, places = illust_inputs(book, p)
    target = p.get("target")
    idx = illust.load_index(book, target)
    draft = dict(idx.get("draft") or {})
    draft["passage"] = passage if kind == "chapter" else draft.get("passage", "")
    draft["places"] = [{"name": e["name"], "file": e["file"], "tags": (e.get("card") or {}).get("tags", ""),
                        "description": (e.get("card") or {}).get("description", "")} for e in places]
    draft = illust.merge_scene(draft, data, chars)
    draft["provider"] = prov_id
    illust.save_draft(book, target, draft)
    lines = ["**插圖提示詞草稿已更新**（%s）" % illust.target_dir(book, target)[2]]
    for c in draft.get("chars") or []:
        lines.append("- %s（%s）：%s" % (c["name"], c.get("position") or "—", c.get("action") or ""))
    for k, label in (("action_tags", "動作"), ("scene_tags", "場景"), ("composition", "構圖")):
        if draft.get(k):
            lines.append("- %s：%s" % (label, draft[k]))
    if draft.get("sentences"):
        lines.append("\n" + draft["sentences"])
    missing = [e["name"] for e in chars if not e.get("card")]
    if missing:
        lines.append("\n提醒：%s 還沒有視覺卡，外觀會不穩定。可以在設定集幫他們產生視覺卡。" % "、".join(missing))
    lines.append("\n到插圖區塊檢查、修改後按「送 Forge 出圖」。")
    return "\n".join(lines)


def act_illust_prompt(c, p):
    kind, passage, chars, places = illust_inputs(c.book, p)
    system, user = illust.ai_scene_prompt(c.book, p.get("target"), passage, chars, places, kind)
    out = c.call([{"role": "system", "content": system}, {"role": "user", "content": user}], json_mode=True,
                 max_tokens=_out_tokens(c), label="插圖提示詞", stage="structured")
    c.job.result = save_illust_result(c.book, p, providers.parse_json(out), c.prov.get("id"))


def save_card_result(book, p, data):
    f = (p.get("file") or "").replace("\\", "/")
    path = project.safe_path(book, f)
    text = project.read_text(path)
    tracking.backup(book, path, "視覺卡")
    kind = f.split("/")[1] if f.count("/") >= 2 else ""

    # 角色結構化視覺卡（含漫畫 sections/outfits 與 VN 頭像／立繪／7 表情）
    if f.startswith(layout.CHARACTERS + "/") and isinstance(data, dict) and isinstance(data.get("sections"), dict):
        fm, _ = project.split_frontmatter(text)
        char_name = str(fm.get("name") or os.path.splitext(os.path.basename(f))[0]).strip()
        aliases = fm.get("aliases") if isinstance(fm.get("aliases"), list) else []
        notes = str(data.get("notes") or "").strip()
        body_note = notes or ("由角色設定 %s 產生，請核對後將 status 改為 confirmed。" % f)
        card = visual_card.normalize_card(
            data, name=char_name, aliases=aliases, source=f, body=body_note, fill_vn_defaults=True
        )
        vrel, card, chk = visual_card.save_card(book, card, backup_tag="視覺卡")
        # 同步摘要寫回原角色檔的「## 繪圖提示」，讓既有插圖流程自動吃到最新外觀
        legacy = illust.sanitize_card(visual_card.to_legacy_card(card), kind)
        body, note = textguard.guard_text(book, illust.write_card(text, legacy))
        project.write_atomic(path, body)
        lines = [
            "**結構化視覺卡已寫入 %s**（並同步摘要至 %s）%s" % (vrel, f, ("（%s）" % note) if note else ""),
            "- 角色 ID：`%s`｜狀態：`%s`" % (card["id"], card["status"]),
            "- 頭部（head）：%s" % (", ".join(card["sections"]["head"]) or "（空）"),
            "- 預設服裝：%s" % (visual_card.look_en(card, "default") or "（空）"),
        ]
        if chk["errors"]:
            lines.append("- ⚠ 規格錯誤（請修正）：\n  - " + "\n  - ".join(chk["errors"]))
        if chk["warnings"]:
            lines.append("- 提醒：\n  - " + "\n  - ".join(chk["warnings"]))
        return "\n".join(lines)

    card = {"tags": str((data or {}).get("tags") or ""), "description": str((data or {}).get("description") or "")}
    if not card["tags"] and not card["description"]:
        raise NativeError("模型沒有回傳視覺卡內容")
    card = illust.sanitize_card(card, kind)
    body, note = textguard.guard_text(book, illust.write_card(text, card))
    project.write_atomic(path, body)
    return "**視覺卡已寫入 %s**%s\n- 標籤：%s\n- 描述：%s" % (f, ("（%s）" % note) if note else "",
                                                        illust.normalize_tags(card["tags"]), card["description"])


def act_visual_card(c, p):
    f = p.get("file") or ""
    if not f.startswith((layout.CHARACTERS + "/", layout.FACTIONS + "/", layout.WORLD + "/")):
        raise NativeError("只有角色、勢力、世界觀的設定檔可以產生視覺卡")
    text = context.read(c.book, f)
    if not text:
        raise NativeError("找不到 %s" % f)
    kind = f.split("/")[1]
    system, user = illust.ai_card_prompt(text, os.path.splitext(os.path.basename(f))[0], kind)
    out = c.call([{"role": "system", "content": system}, {"role": "user", "content": user}], json_mode=True,
                 max_tokens=_out_tokens(c), label="視覺卡", stage="structured")
    c.job.result = save_card_result(c.book, p, providers.parse_json(out))


def act_style_design(c, p):
    """共用庫的文風設計／調整／試寫。c.book 是 書庫/_shared。"""
    library = os.path.dirname(c.book)
    if p.get("lang"):           # 共用庫沒有「書的語言」：用作者在介面上選的語言（繁中維持原樣）
        prompts.set_lang(lang_mod.normalize(p["lang"]))
    try:
        info = style_design.prepare(library, p)
    except (style_design.DesignError, shared.SharedError) as e:
        raise NativeError(str(e))
    out_tok = _out_tokens(c)
    ctx_text, used, dropped = style_design.reference_pack(info, c.plugin_dir, c.budget(out_tok)).build()
    if dropped:
        c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
    system = c.sys("style", lang=prompts.cur_lang())
    out = c.call([{"role": "system", "content": system},
                  {"role": "user", "content": ctx_text + _P()["task_mark"] + style_design.task_text(info, p)}],
                 max_tokens=out_tok, label=style_design.MODES[info["mode"]], stage="plan")
    try:
        c.job.result = style_design.finish(library, info, out, c.truncated)
    except style_design.DesignError as e:
        raise NativeError(str(e))


def act_reader_init(c, p):
    """舊書：把時間線轉換成讀者認知帳本草稿（分批）。"""
    try:
        batches = reader_ledger.prompts(c.book)
    except project.ProjectError as e:
        raise NativeError(str(e))
    results = []
    for label, user in batches:
        msgs = [{"role": "system", "content": c.sys("json")}, {"role": "user", "content": user}]
        out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label=label, stage="structured")
        try:
            results.append(_lang_check(c, msgs, out, _en(c, providers.parse_json(out), label), label, conv=_en))
        except providers.ProviderError:
            c.job.emit("log", text="JSON 格式有誤，請模型重新輸出一次……")
            out = c.call(msgs + [{"role": "assistant", "content": out},
                                 {"role": "user", "content": _P()["json_retry_short"]}],
                         json_mode=True, max_tokens=_out_tokens(c), label=label + "（重試）", stage="structured")
            try:
                results.append(_en(c, providers.parse_json(out), label))
            except providers.ProviderError as e:
                raise NativeError("%s：%s" % (label, e))
    try:
        c.job.result = reader_ledger.save_draft(c.book, reader_ledger.merge(results))
    except project.ProjectError as e:
        raise NativeError(str(e))


def _en(c, data, label):
    """模型資料 → 程式內部的英文鍵（v3）：英文、中文、大小寫不同的鍵都認；英文、日文書的列舉值換回固定詞，
    認不得的列舉值在任務紀錄提醒一次。"""
    unknown = []
    data = jsonkeys.to_keys(data, unknown)
    if unknown and c.lang != "zh-TW":
        seen = list(dict.fromkeys("%s=%s" % (k, v) for k, v in unknown))
        c.job.emit("log", text="%s：有認不得的選項值，照原樣寫入：%s" % (label, "、".join(seen[:8])))
    return data


def _lang_check(c, msgs, out, data, label, max_tokens=None, conv=None):
    """自由文字的語言不對時（英文、日文書寫成中文；繁體書寫成簡體），請模型重寫一次；還是不符就照寫，但標上待核對。"""
    bad, n, total = textguard.lang_mismatch(data, c.lang)
    if not bad:
        return data
    c.job.emit("log", text="%s：輸出的文字語言不對（%d／%d 段不是這本書的語言），請模型重寫一次……" % (label, n, total))
    retry = msgs + [{"role": "assistant", "content": out}, {"role": "user", "content": _P()["lang_retry"]}]
    try:
        out2 = c.call(retry, json_mode=True, max_tokens=max_tokens or _out_tokens(c), label=label + "（語言重試）", stage="structured")
        data2 = (conv or _en)(c, providers.parse_json(out2), label)
    except providers.ProviderError as e:
        c.job.emit("log", text="%s：語言重試失敗（%s），沿用第一次的結果並標上待核對。" % (label, e))
        data2 = None
    if data2 is not None and not textguard.lang_mismatch(data2, c.lang)[0]:
        return data2
    c.job.emit("log", text="%s：重試後仍不是書的語言，照寫並在備註標上「%s」。" % (label, _P()["lang_flag_note"]))
    c.lang_issues.append(label)
    return textguard.flag_mismatch(data2 if data2 is not None else data)


def _json_call(c, msgs, label, conv=None):
    """conv：模型資料的鍵名換算，預設 _en（程式內部用英文鍵）。"""
    conv = conv or _en
    out = c.call(msgs, json_mode=True, max_tokens=_out_tokens(c), label=label, stage="structured")
    try:
        return _lang_check(c, msgs, out, conv(c, providers.parse_json(out), label), label, conv=conv)
    except providers.ProviderError:
        c.job.emit("log", text="JSON 格式有誤，請模型重新輸出一次……")
        out = c.call(msgs + [{"role": "assistant", "content": out},
                             {"role": "user", "content": _P()["json_retry_short"]}],
                     json_mode=True, max_tokens=_out_tokens(c), label=label + "（重試）", stage="structured")
        try:
            data = conv(c, providers.parse_json(out), label)
        except providers.ProviderError as e:
            raise NativeError("%s：%s" % (label, e))
        return _lang_check(c, msgs, out, data, label, conv=conv)


def act_reader_reconcile(c, p):
    """讀者認知：拿後面的時間線與章節摘要比對，找出已經回收、部分揭曉、重複的條目。"""
    try:
        packs = reader_ledger.recon_packs(c.book, c.budget(_out_tokens(c)))
    except project.ProjectError as e:
        raise NativeError(str(e))
    results = []
    for label, user, dropped in packs:
        if dropped:
            c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
        msgs = [{"role": "system", "content": c.sys("json")}, {"role": "user", "content": user}]
        results.append(_json_call(c, msgs, label, conv=_en))
    try:
        c.job.result = reader_ledger.apply_recon(c.book, results)
    except project.ProjectError as e:
        raise NativeError(str(e))


def act_foreshadow_reconcile(c, p):
    """伏筆回收：拿後面的時間線與章節摘要比對，找出已經回收、推進、廢棄的伏筆（結果存成草稿）。"""
    try:
        packs = foreshadow_audit.recon_packs(c.book, c.budget(_out_tokens(c)))
    except project.ProjectError as e:
        raise NativeError(str(e))
    results = []
    for label, user, dropped in packs:
        if dropped:
            c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
        msgs = [{"role": "system", "content": c.sys("json")}, {"role": "user", "content": user}]
        results.append(_json_call(c, msgs, label, conv=_en))
    try:
        c.job.result = foreshadow_audit.apply_recon(c.book, results)
    except project.ProjectError as e:
        raise NativeError(str(e))


def act_reverse(c, p):
    """從成稿反推設定：逐章抽取 → 本機累積 → 整理 → 產生四組草稿。中斷了下次從斷的地方接。"""
    out_tok = _out_tokens(c)
    msgs0 = c.sys("json_short")

    def call(label, user):
        return _json_call(c, [{"role": "system", "content": msgs0}, {"role": "user", "content": user}], label, conv=_en)
    try:
        upto = int(p.get("upto") or 0) or None
    except (TypeError, ValueError):
        upto = None
    res = reverse.run(c.book, call, lambda t: c.job.emit("log", text=t), upto=upto,
                      should_stop=lambda: c.job.status == "cancelled",
                      budget=c.budget(out_tok) + out_tok + 1500, out_reserve=out_tok, title=os.path.basename(c.book))
    c.job.result = res or "已停止。下次按「繼續」會從斷的地方接著跑（已完成的章節不會重跑）。"


def act_glossary_org(c, p):
    """把現有的名詞表整理進設定集（細分類、主題檔、重要條目、勢力合併），寫成「設定」組草稿。"""
    from . import glossary_org
    rows = glossary_org.parse_rows(c.book)
    if not rows:
        raise NativeError("名詞表是空的")
    sysm = c.sys("json_short")

    def call(label, user):
        return _json_call(c, [{"role": "system", "content": sysm}, {"role": "user", "content": user}], label, conv=_en)
    for sub in (layout.parts(layout.WORLD), layout.parts(layout.FACTIONS), layout.parts(layout.GLOSSARY)):   # 清掉上次留下的同類草稿
        old = os.path.join(c.book, reverse.DIR, layout.REVERSE_DRAFTS, *sub)
        if os.path.isdir(old):
            shutil.rmtree(old)
        elif os.path.isfile(old):
            os.remove(old)
    summary = glossary_org.organize(c.book, rows, call, lambda rel, t: reverse._write_draft(c.book, rel, t),
                                    log=lambda t: c.job.emit("log", text=t))
    c.job.result = ("**名詞表整理完成**（草稿）\n\n%s\n\n請到 [從正文建立設定](#/b/%s/reverse) 頁的「設定」組核對後按「採用」"
                    "（同名檔案會先備份）。勢力檔裡「需要作者確認」的合併判斷請特別看一下。"
                    "這一頁也可以從「設定集」右上角的「從正文建立設定」進去。" % (summary, urllib.parse.quote(c.job.book_id)))


def _strip_md_fence(text):
    t = str(text or "").strip()
    m = re.match(r"^```(?:markdown|md)?\s*\r?\n(.*?)\r?\n```\s*$", t, flags=re.S | re.I)
    return m.group(1).strip() if m else t


def consolidate_prompt(book, f):
    rel = (f or "").replace("\\", "/")
    allowed = (layout.BIBLE + "/", layout.OUTLINE + "/")
    if not rel.startswith(allowed) or rel.startswith(layout.REVERSE_CARDS + "/") or not rel.endswith(".md"):
        raise NativeError("只能對設定集或大綱的 .md 檔執行 AI 整併")
    text = context.read(book, rel)
    if not text:
        raise NativeError("找不到 %s" % rel)
    p = prompts.cur()
    return p["consolidate_sys"], p["consolidate_user"].format(file=rel, text=text)


def save_consolidate_result(book, f, raw_text):
    from . import sections
    rel = (f or "").replace("\\", "/")
    path = project.safe_path(book, rel)
    old_text = project.read_text(path)
    cleaned = _strip_md_fence(raw_text)
    if not cleaned:
        raise NativeError("模型沒有回傳整併後的內容")
    # 若原檔有 frontmatter 但模型漏掉，自動補回原 frontmatter
    if old_text.lstrip("\ufeff").startswith("---\n") and not cleaned.startswith("---"):
        m = re.match(r"^---\s*\r?\n.*?\r?\n---\s*\r?\n", old_text.lstrip("\ufeff"), flags=re.S)
        if m:
            cleaned = m.group(0).rstrip("\n") + "\n\n" + cleaned
    tracking.backup(book, path, "AI整併前")
    book_lang = lang_mod.book_lang(book)
    localized = sections.localize_doc(cleaned, book_lang)
    body, note = textguard.guard_text(book, localized)
    project.write_atomic(path, body.rstrip("\n") + "\n")
    return "**已完成 AI 整併：%s**%s（原檔已備份至 .studio/backup/）" % (rel, ("（%s）" % note) if note else "")


def act_consolidate_entry(c, p):
    f = p.get("file") or ""
    system, user = consolidate_prompt(c.book, f)
    out = c.call([{"role": "system", "content": system}, {"role": "user", "content": user}],
                 max_tokens=_out_tokens(c), label="AI 整併重複段落", stage="plan")
    c.job.result = save_consolidate_result(c.book, f, out)


HANDLERS = {"write": act_write, "reject": act_reject, "revise": act_revise, "deslop": act_deslop,
            "accept": act_accept, "sync_tracking": act_sync, "review": act_review, "free": act_free,
            "reply": act_reply, "setup_check": native_files.act_setup_check,
            "review_all": lambda c, p: native_files.act_review_all(c, p, c.sys()),
            "goal_check": lambda c, p: act_goal_check(c, p),
            "review_notes": lambda c, p: act_review_notes(c, p),
            "cold_read": lambda c, p: act_cold_read(c, p),
            "revise_notes": lambda c, p: act_revise_notes(c, p),
            "recover_continue": lambda c, p: act_recover_continue(c, p),
            "illust_prompt": lambda c, p: act_illust_prompt(c, p),
            "visual_card": lambda c, p: act_visual_card(c, p),
            "style_design": lambda c, p: act_style_design(c, p),
            "reader_init": lambda c, p: act_reader_init(c, p),
            "reader_reconcile": lambda c, p: act_reader_reconcile(c, p),
            "foreshadow_reconcile": lambda c, p: act_foreshadow_reconcile(c, p),
            "reverse": lambda c, p: act_reverse(c, p),
            "glossary_org": lambda c, p: act_glossary_org(c, p),
            "consolidate_entry": lambda c, p: act_consolidate_entry(c, p)}
for _k, _spec in native_files.SPECS.items():
    if _k in ("setup_new", "chapter_cards"):
        continue          # 開書訪談要先問答；排章綱支援長範圍自動分批與截斷補排
    HANDLERS[_k] = (lambda s: (lambda c, p: native_files.run_spec(c, p, s, c.sys())))(_spec)
HANDLERS["setup_new"] = lambda c, p: native_files.run_setup_new(c, p, c.sys())
HANDLERS["chapter_cards"] = lambda c, p: native_files.run_chapter_cards(c, p, c.sys())
HANDLERS["doc_revise"] = lambda c, p: native_files.run_doc_revise(c, p, c.sys())
HANDLERS["doc_revise_batch"] = lambda c, p: native_files.run_doc_revise_batch(c, p, c.sys())


def run(job, prov, home, plugin_dir, checker, opts=None):
    from . import runner as runner_mod
    c = Ctx(job, prov, home, plugin_dir, checker, opts)
    context.set_ratio(providers.cjk_ratio(prov))   # 這個任務的執行緒裡，估 token 用這個供應商的比例
    prompts.set_lang(c.lang)                        # 這個任務的執行緒裡，提示詞用這本書的語言
    action = job.meta.get("action")
    job.session_id = job.id  # 讓前端可以用 resume=job.id 接續
    job.emit("init", session_id=job.id, model="%s %s" % (prov.get("name"), prov.get("model") or ""))
    job.emit("start", text="開始執行（%s）" % prov.get("name"))
    try:
        h = HANDLERS.get(action)
        if not h:
            raise NativeError("「%s」目前只支援 Claude Code，請在面板上方把執行者切換成 Claude Code。" % (job.title))
        h(c, job.meta.get("params") or {})
        if job.status == "cancelled":
            job.emit("cancelled", text="已停止")
        else:
            job.status = "done"
            if c.lang_issues:
                job.result = (job.result or "") + "\n\n" + _P()["lang_issue_report"].format(
                    steps=_P()["list_sep"].join(dict.fromkeys(c.lang_issues)), note=_P()["lang_flag_note"])
            job.cost = providers.cost_of(prov, c.usage)
            job.emit("result", text=job.result, cost=job.cost,
                     usage=c.usage, turns=None)
    except providers.Cancelled:
        job.status = "cancelled"
        job.emit("cancelled", text="已停止")
    except runner_mod.JobStopped:
        # 停在「等作者回覆」的步驟被停止：不是錯誤
        job.status = "cancelled"
        job.emit("cancelled", text="已停止")
    except (NativeError, providers.ProviderError, project.ProjectError) as e:
        job.status = "error"
        job.emit("error", text=str(e))
    except Exception as e:  # noqa
        job.status = "error"
        job.emit("error", text="%s：%s" % (type(e).__name__, e))
