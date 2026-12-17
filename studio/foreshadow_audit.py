# -*- coding: utf-8 -*-
"""伏筆回收的比對輔助（本機、零 token）。

問題：回寫時模型只列「有變動」的列，沒列到的伏筆永遠不會動；章末檢查又只看章綱點名的編號，不讀正文。
做法：
  「要追的伏筆」＝狀態不是已回收／廢棄、且「預計回收」填了第N章的列（作者打算兌現的承諾）；
  空白的（超長線、寫作記事）不列入候選、不催進度。
  1. candidates()：每章挑一小批「該問的」（章綱點名、到期／逾期、最近出現、快到期），上限 CAND_LIMIT。
  2. validate_checks()：驗模型回的 foreshadow_check 每條候選都有答、引文真的在正文裡，才採用。
  3. facts：狀態卡「不可變更事實」可選填有效期（例如「（至第12章）」），到期時本機提醒；
     到期那章要求模型在 facts_check 回答是否仍成立（只提醒，不改作者維護的段落）。
  4. 批次對帳（recon_packs／apply_recon）：只看「要追的伏筆」，拿後面的時間線與章節摘要找「回收／廢棄」
     （推進交給每章回寫）；引文選填，對得上正文才附進理由；結果寫成草稿 tracking/foreshadowing.draft.md，作者採用才生效。
"""
import os
import re

from . import layout, project, sections, tables

DONE = ("已回收", "廢棄")
CAND_LIMIT = 8          # 每章必答的候選上限（成本封頂）
RECENT_SEEN = 3         # 最近 N 章出現過 → 候選
UPCOMING_DUE = 5        # 預計回收在 N 章內 → 候選
RECON_BATCH = 25        # 批次對帳一次送幾條

ACTIONS = ("未動", "推進", "回收", "廢棄")
# 動作 → 寫回後的狀態（未動不寫）
NEXT_STATUS = {"推進": "推進中", "回收": "已回收", "廢棄": "廢棄"}

_ACTION_ALIASES = {
    "未動": ("未動", "未动", "不動", "沒動", "無", "none", "unchanged", "no change", "not moved", "no movement", "動かない", "変わらない"),
    "推進": ("推進", "推進中", "進展", "进展", "advance", "advancing", "develop", "developing", "progress", "in progress", "前進", "進める"),
    "回收": ("回收", "已回收", "回収", "回収済み", "payoff", "pay off", "paid off", "resolved", "resolve", "closed", "revealed"),
    "廢棄": ("廢棄", "废弃", "放棄", "放弃", "破棄", "廃棄", "dropped", "drop", "abandoned", "abandon", "discard", "discarded"),
}


def _key(s):
    """列舉值的寬鬆比對鍵：去掉空白與標點、不分大小寫。"""
    return re.sub(r"[\s_\-，。、；：「」『』！？,.;:!?（）()]", "", str(s or "")).lower()


_ACT = {_key(a): canon for canon, alts in _ACTION_ALIASES.items() for a in alts}


def norm_action(v):
    """模型寫的動作（中英日、同義詞）→ 未動／推進／回收／廢棄；認不得回 None。"""
    return _ACT.get(_key(v))


_PUNCT = re.compile(r"[\s，。、；：「」『』！？,.;:!?\"'“”‘’（）()\[\]【】《》〈〉—–\-…·]")


def norm_text(s):
    """引文比對用：去掉空白與標點、不分大小寫。"""
    return _PUNCT.sub("", str(s or "")).lower()


def chapter_label(no):
    return "第%03d章" % int(no)


def chapter_no(v):
    m = re.search(r"\d+", str(v or ""))
    return int(m.group(0)) if m else 0


def rows(book_dir):
    return tables.read(book_dir, "foreshadow", layout.FORESHADOWING)["rows"]


def open_rows(rows_):
    return [r for r in rows_ if str(r.get("status") or "").strip() not in DONE]


def payoff_planned(r):
    """有填「預計回收」章號＝要追蹤到回收的伏筆；空白的（超長線、寫作記事）不算。"""
    return project.due_chapter(r.get("planned_payoff")) is not None


def tracked_open_rows(rows_):
    return [r for r in open_rows(rows_) if payoff_planned(r)]


def card_text(book_dir, no):
    f = project._scan_dir(layout.path(book_dir, layout.CHAPTER_CARDS)).get(no)
    return project.read_text(layout.path(book_dir, layout.CHAPTER_CARDS, f)) if f else ""


_PRIO = {"高": 0, "中": 1, "低": 2}


def candidate_ids(rows_, no, card_text="", limit=CAND_LIMIT):
    """這一章該問的伏筆編號（排序後的清單，最多 limit 條）。
    只問有設定「預計回收」章號、還沒結束的（超長線／記事不問）。
    資格：章綱點名、預計回收已到或逾期、最近幾章出現過、預計回收在近期。
    排序：章綱點名 → 到期／逾期 → 最近出現 → 快到期，再依重要度與章號。"""
    named = set(re.findall(r"(?<![A-Za-z0-9])(F\d{2,})(?!\d)", str(card_text or "")))
    picks = []
    for r in tracked_open_rows(rows_):
        rid = str(r.get("id") or "").strip()
        if not rid:
            continue
        due = project.due_chapter(r.get("planned_payoff"))
        last = chapter_no(r.get("last_seen")) or chapter_no(r.get("planted_in"))
        hit_named = rid in named
        hit_due = due is not None and due <= no
        hit_soon = due is not None and no < due <= no + UPCOMING_DUE
        hit_recent = bool(last) and no - RECENT_SEEN <= last < no
        if not (hit_named or hit_due or hit_soon or hit_recent):
            continue
        rank = 0 if hit_named else (1 if hit_due else (2 if hit_recent else 3))
        prio = _PRIO.get(str(r.get("priority") or "").strip(), 3)
        picks.append(((rank, prio, due if due is not None else 99999, last, rid), rid))
    picks.sort(key=lambda t: t[0])
    return [rid for _, rid in picks[:limit]]


def candidates(book_dir, no, limit=CAND_LIMIT):
    """candidate_ids() 的列版本（給 context 組提示詞用）。"""
    rs = rows(book_dir)
    ids = candidate_ids(rs, no, card_text(book_dir, no), limit)
    by = {str(r.get("id") or ""): r for r in rs}
    return [by[i] for i in ids if i in by]


def validate_checks(checks, candidate_ids_, chapter_text, known_ids=None):
    """驗 foreshadow_check：候選每一條都要答；推進／回收／廢棄要有正文原文引文。
    回傳 (accepted, issues)。accepted 是 [{'id','action','quote','grounds'}]，action 已正規化、引文已驗證；
    issues 是給作者看的提醒（漏答、引文不在正文、動作看不懂）。"""
    cand = list(candidate_ids_ or [])
    known = set(known_ids) if known_ids is not None else None
    body = norm_text(chapter_text)
    by_id, issues = {}, []
    for it in (checks if isinstance(checks, list) else []):
        if not isinstance(it, dict):
            continue
        fid = str(it.get("id") or "").strip()
        if not fid or fid in by_id:
            continue
        if known is not None and fid not in known:
            issues.append("foreshadow_check 的 %s 不在伏筆表裡，忽略" % fid)
            by_id[fid] = None
            continue
        act = norm_action(it.get("action"))
        quote = str(it.get("quote") or "").strip()
        grounds = str(it.get("grounds") or "").strip()
        if not act:
            issues.append("%s 的動作「%s」看不懂（只能是 未動／推進／回收／廢棄），未採用" % (fid, it.get("action")))
            by_id[fid] = None
            continue
        if act != "未動":
            nq = norm_text(quote)
            if len(nq) < 4:
                issues.append("%s 說要%s，但沒有給正文原文引文，未採用" % (fid, act))
                by_id[fid] = None
                continue
            if nq not in body:
                issues.append("%s 說要%s，但引文不在本章正文裡：「%s」，未採用" % (fid, act, quote[:30]))
                by_id[fid] = None
                continue
        by_id[fid] = {"id": fid, "action": act, "quote": quote, "grounds": grounds}
    missing = [fid for fid in cand if fid not in by_id]
    if missing:
        issues.append("候選伏筆沒有回答（foreshadow_check 漏了）：%s" % "、".join(missing))
    return [v for v in by_id.values() if v], issues


def applied_items(accepted, no):
    """accepted 的檢查結果 → 給 tracking.upsert_table 的列（只回非未動的）。"""
    out = []
    for c in accepted or []:
        st = NEXT_STATUS.get(c.get("action"))
        if st:
            out.append({"id": c["id"], "status": st, "last_seen": chapter_label(no)})
    return out


# ---------------------------------------------------------------------------
# 不可變更事實的有效期（選填）
# ---------------------------------------------------------------------------
_FACT_UNTIL = re.compile(
    r"[（(]\s*(?:"
    r"(?:有效)?至\s*第?\s*0*(\d+)\s*章"
    r"|第\s*0*(\d+)\s*章\s*まで"
    r"|(?:valid\s+)?(?:through|until)\s*(?:chapter|ch\.?)?\s*0*(\d+)"
    r")\s*[)）]", re.I)


def fact_until(line):
    """不可變更事實的有效期（含當章）：例如「（至第12章）」「（第12章まで）」「(through ch. 12)」。"""
    m = _FACT_UNTIL.search(str(line or ""))
    if not m:
        return None
    return int(next(g for g in m.groups() if g))


def facts_lines(state_text):
    """狀態卡「不可變更事實」的條列（去掉開頭的「- 」）。沿用 tracking 的段落抽取。"""
    from . import tracking
    alts = "|".join(re.escape(x) for x in tracking.STATE_FACTS_HEAD.values())
    m = re.search(r"(?mi)^##[ \t]*(?:%s)[ \t]*$\n?(.*?)(?=^#{1,2}[ \t]|\Z)" % alts, str(state_text or ""), re.S)
    body = m.group(1) if m else sections.find(str(state_text or ""), "state-card", "long_term_constraints")
    out = []
    for ln in (body or "").split("\n"):
        s = ln.strip()
        if not s.startswith("- "):
            continue
        s = s[2:].strip()
        if not s or s in sections.NONE.values():
            continue
        out.append(s)
    return out


def expiring_facts(lines, tracked):
    """有效期已過的條目：[(line, until)]。寫「至第12章」＝第12章為止仍成立，第13章起過期。"""
    out = []
    for ln in lines or []:
        u = fact_until(ln)
        if u is not None and u < tracked:
            out.append((ln, u))
    return out


_FACT_STATUS = {
    "仍成立": ("仍成立", "成立", "不變", "未變", "still holds", "holds", "unchanged", "still true", "still valid"),
    "已變": ("已變", "變了", "改變", "已改變", "変更", "変化", "変わった", "改変", "changed", "no longer valid", "outdated"),
    "已失效": ("已失效", "失效", "不成立", "過期", "失効", "expired", "invalid"),
}
_FACT_NORM = {_key(a): canon for canon, alts in _FACT_STATUS.items() for a in alts}


def norm_fact_status(v):
    return _FACT_NORM.get(_key(v))


def validate_facts(checks, due_lines, chapter_text):
    """驗 facts_check：到期那一條事實要答；已變／已失效要有正文原文引文。只回報，不改作者維護的段落。
    回傳 (accepted, issues)。"""
    due = list(due_lines or [])
    nd = [(ln, norm_text(ln)) for ln in due]
    body = norm_text(chapter_text)
    seen, accepted, issues = set(), [], []
    for it in (checks if isinstance(checks, list) else []):
        if not isinstance(it, dict):
            continue
        ftext = str(it.get("fact") or "").strip()
        if not ftext:
            continue
        nf = norm_text(ftext)
        idx = next((i for i, (ln, nl) in enumerate(nd) if nf and (nf in nl or nl in nf)), None)
        if idx is None:
            issues.append("facts_check 的「%s」不在到期的不可變更事實裡，忽略" % ftext[:30])
            continue
        if idx in seen:
            continue
        seen.add(idx)
        st = norm_fact_status(it.get("status"))
        if not st:
            issues.append("不可變更事實「%s」的狀態「%s」看不懂（只能是 仍成立／已變／已失效）" % (due[idx][:24], it.get("status")))
            continue
        quote = str(it.get("quote") or "").strip()
        if st != "仍成立":
            nq = norm_text(quote)
            if len(nq) < 4 or nq not in body:
                issues.append("不可變更事實「%s」判為%s，但引文不在本章正文裡，未採用" % (due[idx][:24], st))
                continue
        accepted.append({"fact": due[idx], "status": st, "quote": quote, "grounds": str(it.get("grounds") or "").strip()})
    for i, ln in enumerate(due):
        if i not in seen:
            issues.append("到期的不可變更事實沒有回答（facts_check 漏了）：「%s」" % ln[:30])
    return accepted, issues


# ---------------------------------------------------------------------------
# 批次對帳：比照 reader_ledger 的回收比對
# ---------------------------------------------------------------------------
def _first_no(s):
    m = re.search(r"\d+", str(s or ""))
    return int(m.group(0)) if m else 0


def _timeline_after(book_dir, start):
    from . import prompts
    tl = tables.read(book_dir, "timeline", layout.TIMELINE)
    keep = [r for r in tl["rows"] if (_first_no(r.get("revealed_in")) or 0) >= start]
    line = prompts.cur()["rl_tl_line"]
    return "\n".join(line.format(id=r.get("id", ""), ch=r.get("revealed_in", ""), text=r.get("reader_knows_now", "")) for r in keep)


def _summaries_after(book_dir, start):
    from . import context, prompts
    sums = project._scan_dir(layout.path(book_dir, layout.SUMMARIES))
    line = prompts.cur()["rl_sum_line"]
    return "\n\n".join(line.format(n=k, text=context.body(context.read(book_dir, layout.SUMMARIES + "/" + sums[k])).strip())
                        for k in sorted(sums) if k >= start)


def _timeline_from(events, start):
    """反推累積資料（acc["events"]）版：只取該章以後的時間線列。"""
    from . import prompts
    line = prompts.cur()["rl_tl_line"]
    keep = [r for r in (events or []) if (_first_no(r.get("revealed_in")) or 0) >= start]
    return "\n".join(line.format(id=r.get("id", ""), ch=r.get("revealed_in", ""), text=r.get("reader_knows_now", "")) for r in keep)


def _summaries_from(sums, start):
    """反推累積資料（acc["summaries"]）版：把章節摘要排成一行一章。"""
    from . import prompts
    P = prompts.cur()
    line, sep = P["rl_sum_line"], P["list_sep"]
    out = []
    for k in sorted(sums or {}, key=lambda x: int(x)):
        if int(k) < start:
            continue
        s = sums[k] or {}
        if isinstance(s, dict):
            text = sep.join(str(s.get(x) or "").strip() for x in ("what_happened", "situation_change", "ends_on")
                            if str(s.get(x) or "").strip())
        else:
            text = str(s)
        if text:
            out.append(line.format(n=int(k), text=text))
    return "\n\n".join(out)


def recon_packs(book_dir, budget, upto=None, summaries=None, timeline=None):
    """回傳 [(標籤, 使用者訊息, 被略過的段落)]。把沒回收的伏筆分批，附上之後的時間線與章節摘要。
    summaries／timeline：反推流程用它自己的累積資料（dict／列清單）代替讀正式檔；upto：比對到第幾章（預設追蹤進度）。"""
    from . import context, prompts, tracking
    rs = rows(book_dir)
    opens = tracked_open_rows(rs)
    if not opens:
        raise project.ProjectError("沒有還沒回收的伏筆（只核對有設定「預計回收」章號的列；在伏筆表的「預計回收」欄填「第N章」才會列入）")
    to = int(upto) if upto else (tracking.tracked_to(book_dir) or 0)
    P = prompts.cur()
    out = []
    n = (len(opens) + RECON_BATCH - 1) // RECON_BATCH
    for i in range(0, len(opens), RECON_BATCH):
        part = opens[i:i + RECON_BATCH]
        starts = [_first_no(r.get("planted_in")) for r in part if _first_no(r.get("planted_in"))]
        start = min(starts) if starts else 1
        pk = context.Pack(budget)
        pk.add(0, "要判斷的伏筆（還沒回收）", tables.md("foreshadow", tables.keys("foreshadow"), part))
        pk.add(2, "時間線：各章讀者知道了什麼（第%d章以後）" % start,
               _timeline_from(timeline, start) if timeline is not None else _timeline_after(book_dir, start))
        pk.add(3, "章節摘要（第%d章以後）" % start,
               _summaries_from(summaries, start) if summaries is not None else _summaries_after(book_dir, start), keep="tail")
        text, used, dropped = pk.build()
        task = P["fs_recon_task"].format(n=to, rules=P["fs_recon_rules"], schema=P["fs_recon_schema"])
        out.append(("比對伏筆回收 %d／%d" % (i // RECON_BATCH + 1, n), text + P["task_h"] + task, dropped))
    return out


def recon_claude_prompt(book_dir):
    from . import prompts, tracking
    rs = rows(book_dir)
    if not tracked_open_rows(rs):
        raise project.ProjectError("沒有還沒回收的伏筆（只核對有設定「預計回收」章號的列；在伏筆表的「預計回收」欄填「第N章」才會列入）")
    to = tracking.tracked_to(book_dir) or 0
    P = prompts.cur()
    return P["fs_recon_claude"].format(rel=layout.FORESHADOWING, n=to, rules=P["fs_recon_rules"], schema=P["fs_recon_schema"])


def _chapter_text(book_dir, no):
    from . import context
    return context.body(context.chapter_text(book_dir, no, (layout.MANUSCRIPT,))[1] or "")


RECON_NOTE_HEAD = "回收比對紀錄"
DRAFT_SUFFIX = "（草稿：確認後按「採用」）"


def apply_recon(book_dir, results, upto=None):
    """驗證批次對帳結果（引文要在指到的章節正文裡）並寫成草稿，回傳匯報文字。
    upto：比對到第幾章（預設追蹤進度）；草稿的 updated_through 不會小於正式表。"""
    from . import lang as lang_mod
    from . import tracking
    rs = rows(book_dir)
    out_rows = [dict(r) for r in rs]
    by_id = {str(r.get("id") or ""): r for r in out_rows}
    open_ids = {str(r.get("id") or "") for r in tracked_open_rows(out_rows)}
    tracked = tracking.tracked_to(book_dir) or 0
    to = int(upto) if upto else tracked
    lines, issues, seen = [], [], set()
    for data in results or []:
        for ch in (data or {}).get("changes") or []:
            if not isinstance(ch, dict):
                continue
            fid = str(ch.get("id") or "").strip()
            if fid not in open_ids or fid in seen:
                continue
            # 批次對帳只找「回收／廢棄」；推進交給每章回寫（那裡有正文可以引）。
            act = norm_action(ch.get("action"))
            if act not in ("回收", "廢棄"):
                continue
            no = chapter_no(ch.get("chapter"))
            if not no or (to and no > to):
                issues.append("%s 的章號「%s」不合理，略過" % (fid, ch.get("chapter")))
                continue
            r = by_id[fid]
            r["status"] = NEXT_STATUS[act]
            r["last_seen"] = chapter_label(no)
            content = str(ch.get("content") or "").strip()
            if content and act != "廢棄":
                r["content"] = content
            seen.add(fid)
            # 引文是選填：對得上正文就附在理由後面；對不上也不丟掉判斷（模型看到的是摘要，不是正文）。
            quote = str(ch.get("quote") or "").strip()
            ok_q = bool(quote) and len(norm_text(quote)) >= 4 and norm_text(quote) in norm_text(_chapter_text(book_dir, no))
            lines.append("- %s %s（%s）：%s　理由：%s%s" % (
                fid, act, chapter_label(no), content or r.get("content", ""), str(ch.get("grounds") or "").strip(),
                ("　引文：「%s」" % quote) if ok_q else ""))
    if not lines:
        raise project.ProjectError("比對完成，沒有可採用的回收或廢棄" + ("：" + "；".join(issues) if issues else ""))
    lang = lang_mod.book_lang(book_dir)
    title = sections.title("foreshadowing", lang)
    keep_to = max(to, tracked)
    text = "---\ntype: foreshadowing\nstatus: draft\nupdated_through: %s\n---\n\n# %s%s\n\n" % (
        tracking.chapter_label(keep_to) if keep_to else "", title, DRAFT_SUFFIX)
    text += tables.md("foreshadow", tables.keys("foreshadow"), out_rows, lang=lang)
    text += "\n\n## %s\n\n%s\n" % (RECON_NOTE_HEAD, "\n".join(lines))
    p = layout.path(book_dir, layout.FORESHADOWING_DRAFT)
    if os.path.isfile(p):
        tracking.backup(book_dir, p, "伏筆草稿")
    tracking._write(p, text)
    return ("**伏筆回收比對完成**（%d 條，結果存成草稿 %s）\n\n%s%s\n\n請到「伏筆與時間線 → 伏筆」核對，確認後按「採用草稿」。"
            % (len(lines), layout.FORESHADOWING_DRAFT, "\n".join(lines),
               ("\n\n略過：\n" + "\n".join("- " + x for x in issues)) if issues else ""))
