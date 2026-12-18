# -*- coding: utf-8 -*-
"""冷讀審稿：先讓模型當「第一次讀的讀者」，再拿它讀到的東西和作者的安排比對。

一般審查會同時帶章綱、設定、時間線和伏筆，審稿的模型已經知道答案，很難發現「作者知道、讀者不知道」的落差。
所以分成兩次獨立呼叫：
  1. 冷讀：只給這一章正文與前情（前兩章正文、更早的章節摘要），不給任何作者資料，請它說讀到什麼、哪裡沒看懂。
  2. 比對：這時才帶章綱、讀者認知、時間線、伏筆，找出非刻意的落差，寫成審查意見。
結果併進同一份審查紀錄（revision.save_review），照原本的「勾選 → 依勾選意見修訂」處理。
"""
from . import context, layout, prompts, revision

CATEGORY = "冷讀"
MAX_ITEMS = 8
FULL_CHAPTERS = 2        # 前情帶幾章完整正文（放不下時留最靠近本章的部分）
OLD_SUMMARIES = 10       # 更早的章節帶幾章摘要


def story_so_far(book_dir, no, budget):
    """前情：只有讀者真的讀過的東西。回傳 (文字, 被略過的標題, 上一章正文是否存在)。"""
    pk = context.Pack(budget)
    first_full = max(1, no - FULL_CHAPTERS)
    pk.add(3, "前幾章摘要", context.recent_summaries(book_dir, first_full, OLD_SUMMARIES))
    has_prev = False
    for n in range(first_full, no):
        path, text = context.chapter_text(book_dir, n, (layout.MANUSCRIPT,))
        if text:
            pk.add(1 if n == no - 1 else 2, "第%d章正文（%s）" % (n, path), context.body(text), keep="tail")
            has_prev = has_prev or n == no - 1
    out, _, dropped = pk.build()
    return out, dropped, has_prev


def read_messages(no, so_far, text):
    """第一次呼叫的訊息。這裡不能放任何作者資料。"""
    P = prompts.cur()
    user = ((P["cold_before"] + so_far) if so_far else P["cold_no_before"]) + \
        P["cold_chapter"].format(n=no) + context.body(text) + P["cold_task"]
    return [{"role": "system", "content": P["cold_sys"]}, {"role": "user", "content": user}]


def _s(v):
    return str(v).strip() if isinstance(v, (str, int, float)) else ""


def normalize_report(data):
    data = data if isinstance(data, dict) else {}
    out = {k: _s(data.get(k)) for k in ("story", "ending", "feeling")}
    out["confusions"] = [{"quote": _s(x.get("quote")), "question": _s(x.get("question"))}
                         for x in (data.get("confusions") or []) if isinstance(x, dict) and _s(x.get("question"))]
    out["guesses"] = [_s(x) for x in (data.get("guesses") or []) if _s(x)]
    return out


def report_text(rep):
    """冷讀報告 → 給第二次呼叫看的文字。"""
    P = prompts.cur()
    none = P["cold_none"]
    conf = "\n".join("- %s%s" % (x["question"], P["cold_at"].format(quote=x["quote"]) if x["quote"] else "")
                     for x in rep["confusions"]) or none
    return P["cold_report"].format(story=rep["story"], confusions=conf,
                                   guesses="\n".join("- " + x for x in rep["guesses"]) or none,
                                   ending=rep["ending"] or none, feeling=rep["feeling"] or none)


def compare_messages(book_dir, no, rel, text, rep, system, budget):
    """第二次呼叫的訊息。回傳 (messages, 被略過的標題)。"""
    P = prompts.cur()
    _, card = context.card_text(book_dir, no)
    scope = text + "\n" + card
    pk = context.Pack(budget)
    pk.add(0, "第%d章章綱" % no, context.body(card))
    pk.add(1, context.READER_TITLE, context.reader_for(book_dir, scope, no, pk=pk))
    pk.add(2, "時間線", context.timeline_for(book_dir, scope, no, pk=pk))
    pk.add(2, "伏筆", context.foreshadow_for(book_dir, scope, no, pk=pk))
    ctx, _, dropped = pk.build()
    user = (ctx + P["ctx_review_target"].format(rel=rel) + context.body(text) + report_text(rep) + P["cold_compare"])
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], dropped


def to_review(data, text):
    """比對結果 → 審查意見。冷讀是單一讀者的反應，不是可驗證的矛盾，所以最高只到「建議修」。"""
    rv = revision.normalize_review(data, text)
    rv["items"] = rv["items"][:MAX_ITEMS]
    for x in rv["items"]:
        x["category"] = CATEGORY
        if x["severity"] == "必須修":
            x["severity"] = "建議修"
    return rv


def result_md(no, rec, count):
    cold = rec["cold"]
    rep = cold["report"]
    lines = ["**第%d章冷讀**：%s" % (no, cold.get("summary") or ""), "", "**這位讀者讀到的**：%s" % rep["story"]]
    if rep["confusions"]:
        lines += ["", "**沒看懂的地方**"] + ["- " + x["question"] for x in rep["confusions"]]
    if rep["ending"]:
        lines += ["", "**讀完最想知道的**：%s" % rep["ending"]]
    lines += ["", "和章綱、讀者認知比對後，有 %d 條非刻意的落差，已併入審查意見。" % count if count
              else "和章綱、讀者認知比對後，沒有發現非刻意的落差。"]
    return "\n".join(lines)
