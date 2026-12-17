"""回寫追蹤後的本機檢查：只看「有沒有寫到」，不判斷寫得對不對，不花 token。

結果存在 .studio/writeback-check/ch-NNNN.json；總覽「需要注意」會列出還有問題的章。重跑回寫通過後就會消失。
"""
import json
import os
import re
import time

from . import context, project, relations, tracking
from . import fmkeys, layout, sections
from . import tables

MIN_MENTIONS = 3        # 正文提到幾次以上的角色，才要求角色狀態更新
STALE_SUSPENSE = project.STALE_FORESHADOW_CHAPTERS     # 懸念、誤認種下超過幾章還沒回收就提醒（與總覽統一）
CHECK_DIR = os.path.join(*layout.parts(layout.STUDIO_WRITEBACK_CHECK))
_DONE_FS = ("已回收", "廢棄")
_DONE_CARD = ("已寫", "定稿", "完成")
_PAYOFF_RX = re.compile(r"回收|收線|收尾|揭曉|pay\s*off|payoff|resolv|reveal|回収", re.I)


def _ids(text, prefix):
    return list(dict.fromkeys(re.findall(r"(?<![A-Za-z0-9])(%s\d{2,})(?!\d)" % prefix, text or "")))


def _ch(s):
    n = re.findall(r"\d+", str(s or ""))
    return int(n[0]) if n else 0


def _count(text, names):
    return max((text.count(n) for n in names if n and len(n) >= 2), default=0)


def check(book_dir, no, revision=False, data=None):
    """回傳問題清單（每項一句話）。data 是回寫用的 JSON（有的話多檢查新增物）。"""
    issues = []
    _, text = context.chapter_text(book_dir, no, (layout.MANUSCRIPT,))
    text = context.body(text)
    _, card = context.card_text(book_dir, no)

    # 章節摘要
    sp = layout.path(book_dir, layout.SUMMARIES, layout.chapter_md(no))
    if not os.path.isfile(sp):
        issues.append("沒有產生章節摘要")
    else:
        blank = sum(project.read_text(sp).count(x) for x in sections.NONE.values())     # 三語的「（無）」
        if blank >= 2:
            issues.append("章節摘要有 %d 段空白" % blank)

    # 狀態卡
    if not revision and tracking.tracked_to(book_dir) < no:
        issues.append("狀態卡沒有更新到本章")

    # 角色狀態
    if not revision and text:
        miss = []
        for e in project.list_entries(book_dir, layout.CHARACTERS):
            names = [e["name"]] + [str(a) for a in (e.get("aliases") or [])]
            n = _count(text, names)
            if n < MIN_MENTIONS:
                continue
            p = layout.path(book_dir, layout.CHARACTER_STATES, e["name"] + ".md")
            if not os.path.isfile(p):
                continue
            fm, _ = project.split_frontmatter(project.read_text(p))
            if _ch(fm.get("last_appearance")) < no:
                miss.append("%s（出現 %d 次）" % (e["name"], n))
        if miss:
            issues.append("正文有出場、角色狀態沒更新：" + "、".join(miss))

    # 角色關係：角色狀態寫了「關係變化」、關係表卻沒有更新（有關係表才檢查）
    if data and not revision and relations.exists(book_dir):
        if relations.has_relation_change(data.get("characters")) and not data.get("relations"):
            issues.append("角色狀態寫了「關係變化」，但角色關係表沒有更新")

    # 伏筆：章綱點名的
    fs = {r.get("id"): r for r in tables.read(book_dir, "foreshadow", layout.FORESHADOWING)["rows"]}
    for fid in _ids(card, "F"):
        r = fs.get(fid)
        if not r:
            issues.append("章綱提到 %s，伏筆表沒有這一條" % fid)
        elif (r.get("status") not in _DONE_FS and _ch(r.get("last_seen")) < no
              and project.due_chapter(r.get("planned_payoff")) is not None):
            # 只有排了「預計回收」章號、要追到回收的伏筆才要求推進；超長線／記事不算
            issues.append("章綱提到 %s，伏筆表的「最後出現」沒有推進到本章" % fid)

    # 伏筆：章綱寫了要回收，表卻還沒結案（那一行提到更後面的章號，當遠期備註不算）
    from . import foreshadow_audit as audit
    for line in (card or "").split("\n"):
        if not _PAYOFF_RX.search(line):
            continue
        fids = _ids(line, "F")
        if not fids:
            continue
        rest = re.sub(r"(?<![A-Za-z0-9])[A-Z]{1,2}\d{2,}(?!\d)", " ", line)
        if any(int(x) > no for x in re.findall(r"\d+", rest)):
            continue
        for fid in fids:
            r = fs.get(fid)
            if r and str(r.get("status") or "").strip() not in _DONE_FS and project.due_chapter(r.get("planned_payoff")) is not None:
                issues.append("章綱寫到 %s 要回收，但伏筆表狀態還是「%s」" % (fid, r.get("status") or "空白"))

    # 狀態卡的活躍伏筆 vs 伏筆表（新格式 ###、舊格式 ## 都找）
    sc_path = layout.path(book_dir, layout.STATE_CARD)
    sc_text = project.read_text(sc_path) if os.path.isfile(sc_path) else ""
    af = sections.find(sc_text, "state-card", "active_foreshadowing", level=3) or sections.find(sc_text, "state-card", "active_foreshadowing", level=2) if sc_text else ""
    for fid in _ids(af, "F"):
        r = fs.get(fid)
        if not r:
            issues.append("狀態卡的活躍伏筆列了 %s，伏筆表沒有這一條" % fid)
        elif str(r.get("status") or "").strip() in _DONE_FS:
            issues.append("狀態卡的活躍伏筆還列著 %s，但伏筆表已經是「%s」" % (fid, r.get("status")))

    # 回寫列自相矛盾：改成已回收／廢棄卻沒把「最後出現」更新到本章；或最後出現有動、狀態還停在已埋
    for it in ((data or {}).get("foreshadow") or []) if data else []:
        if not isinstance(it, dict):
            continue
        fid = str(it.get("id") or "").strip()
        if fid not in fs:
            continue
        st = tables.internal("foreshadow", "status", it.get("status"))
        ls = _ch(it.get("last_seen"))
        if st in _DONE_FS and ls != no:
            issues.append("%s 的狀態是「%s」，但「最後出現」沒有填本章（第%d章）" % (fid, st, no))
        if st == "已埋" and ls == no:
            issues.append("%s 的「最後出現」更新到本章，狀態還是「已埋」（是不是漏了推進？）" % fid)

    # 不可變更事實：有效期（選填）過了要提醒；到期那一章要求 facts_check 回答（只提醒，不改檔案）
    flines = audit.facts_lines(sc_text) if sc_text else []
    exp = audit.expiring_facts(flines, max(no, tracking.tracked_to(book_dir)))
    for ln, until in exp:
        issues.append("不可變更事實已過有效期（至第%d章）：「%s」── 請改寫、刪除，或把變動寫進時間線" % (until, ln[:40]))
    if data is not None and exp and not revision:
        accepted_facts, f_issues = audit.validate_facts(data.get("facts_check"), [ln for ln, _u in exp], text)
        issues.extend(f_issues)
        for f in accepted_facts:
            if f["status"] != "仍成立":
                issues.append("不可變更事實「%s」這章判為「%s」：%s%s" % (
                    f["fact"][:30], f["status"], f["grounds"] or "",
                    ("（引文：%s）" % f["quote"]) if f["quote"] else ""))

    # 時間線
    tl = tables.read(book_dir, "timeline", layout.TIMELINE)["rows"]
    if tl and not any(no in [int(x) for x in re.findall(r"\d+", str(r.get("revealed_in") or ""))] for r in tl):
        issues.append("時間線沒有任何一列的揭示章是本章")

    # 讀者認知：章綱點名的
    rp = {r.get("id"): r for r in tables.read(book_dir, "reader", tracking.RP_FILE)["rows"]}
    if rp:
        for rid in _ids(card, "R"):
            r = rp.get(rid)
            if not r:
                issues.append("章綱提到 %s，讀者認知帳本沒有這一條" % rid)
            elif r.get("type") != "已知" and not str(r.get("resolved_in") or "").strip():
                issues.append("章綱提到 %s，回收章還空著（如果本章要揭曉，回寫漏了）" % rid)

    # 章綱狀態
    if card:
        fm, _ = project.split_frontmatter(card)
        st = str(fmkeys.disp("status", fm.get("status")) or "")
        if not any(w in st for w in _DONE_CARD):
            issues.append("章綱狀態還是「%s」" % (st or "空白"))

    # 新增物：登記了但正文沒出現
    if data and text:
        ghost = []
        for it in data.get("new_entities") or []:
            name = str((it or {}).get("name") or (it or {}).get("term") or "").strip() if isinstance(it, dict) else str(it).strip()
            if name and len(name) >= 2 and name not in text:
                ghost.append(name)
        if ghost:
            issues.append("登記成新增物、但正文找不到：" + "、".join(ghost))
    return issues


def save(book_dir, no, issues):
    d = os.path.join(book_dir, CHECK_DIR)
    p = os.path.join(d, layout.chapter_json(no))
    if not issues:
        if os.path.isfile(p):
            os.remove(p)
        return
    os.makedirs(d, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"chapter": no, "time": time.time(), "issues": issues}, f, ensure_ascii=False, indent=1)


def run(book_dir, no, revision=False, data=None):
    """檢查、存檔，回傳附在任務結果後面的文字。"""
    try:
        issues = check(book_dir, no, revision, data)
    except Exception as e:   # 檢查失敗不能讓回寫跟著失敗
        return "\n\n回寫檢查沒有跑完：%s" % e
    save(book_dir, no, issues)
    if not issues:
        return "\n\n**回寫檢查**：全部正常。"
    return "\n\n**回寫檢查：第%d章有 %d 項可能沒寫到**\n%s\n\n可以到總覽按「重跑回寫」，或自己補。" % (
        no, len(issues), "\n".join("- " + x for x in issues))


def alerts(book_dir, latest):
    """總覽「需要注意」用。"""
    out = []
    d = os.path.join(book_dir, CHECK_DIR)
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            try:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    rec = json.load(fh)
            except (OSError, ValueError):
                continue
            no, iss = int(rec.get("chapter") or 0), rec.get("issues") or []
            if not no or not iss:
                continue
            path, _ = context.chapter_text(book_dir, no, (layout.MANUSCRIPT,))
            out.append({"level": "warn", "kind": "回寫檢查", "action": "rewriteback", "chapter_no": no, "path": path,
                        "text": "第%d章回寫有 %d 項可能沒寫到：%s%s" % (no, len(iss), iss[0], "……" if len(iss) > 1 else ""),
                        "details": iss})
    rows = tables.read(book_dir, "reader", tracking.RP_FILE)["rows"]
    stale = [r for r in rows if r.get("type") != "已知" and not str(r.get("resolved_in") or "").strip()
             and _ch(r.get("planted_chapter")) and latest - _ch(r.get("planted_chapter")) > STALE_SUSPENSE]
    if stale:
        stale.sort(key=lambda r: _ch(r.get("planted_chapter")))
        out.append({"level": "info", "kind": "懸念久未回收",
                    "text": "%d 條懸念或誤認種下超過 %d 章還沒回收（最久：%s 第%d章）。" % (
                        len(stale), STALE_SUSPENSE, stale[0].get("id", ""), _ch(stale[0].get("planted_chapter"))),
                    "details": ["%s（第%d章）%s" % (r.get("id", ""), _ch(r.get("planted_chapter")), r.get("content", "")) for r in stale]})
    return out
