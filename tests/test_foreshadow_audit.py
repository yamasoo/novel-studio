# -*- coding: utf-8 -*-
"""伏筆核對（foreshadow_audit）：候選清單、引文驗證、有時效事實、批次對帳。"""
import os
import shutil
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from studio import foreshadow_audit as fsa, layout, project, prompts, tracking, wb_check

DEMO = os.path.join(ROOT, "demo", "退婚之後")


def _row(rid, status="已埋", due="", last="", prio="中"):
    return {"id": rid, "content": "某條伏筆", "planted_in": "第001章", "planned_payoff": due,
            "last_seen": last, "status": status, "priority": prio}


def _state_card(facts, active):
    lines = ["---", "type: state-card", "updated_through: 3", "---", "", "# 狀態卡", "", "## 不可變更事實"]
    lines += ["- " + x for x in facts]
    lines += ["", "## 本章快照", "", "### 目前位置", "- 第3章", "", "### 活躍伏筆"]
    lines += ["- " + x for x in active]
    return "\n".join(lines) + "\n"


class CandidateTest(unittest.TestCase):
    def test_named_due_recent_soon(self):
        rows = [
            _row("F001", last="第009章", due="第020章"),        # 最近出現（預計回收還遠，但有排）
            _row("F002", due="第010章"),                        # 本章到期
            _row("F003", due="第004章"),                        # 逾期
            _row("F004", due="第014章"),                        # 快到期（+5 內）
            _row("F005", due="第030章", last="第001章"),        # 沒資格
            _row("F006", last="第002章", status="已回收"),      # 已結束，不問
            _row("F007", due="第010章起推進"),                  # 不是回收章，且沒其他資格
        ]
        ids = fsa.candidate_ids(rows, 10, card_text="本章重點放在 F009 的秘密")
        self.assertIn("F001", ids)
        self.assertIn("F002", ids)
        self.assertIn("F003", ids)
        self.assertIn("F004", ids)
        self.assertNotIn("F005", ids)
        self.assertNotIn("F006", ids)
        self.assertNotIn("F007", ids)

    def test_named_first_and_limit(self):
        rows = [_row("F%03d" % i, due="第010章") for i in range(1, 12)]
        rows.append(_row("F099", due="第030章", prio="低"))
        ids = fsa.candidate_ids(rows, 10, card_text="這章要寫 F099", limit=fsa.CAND_LIMIT)
        self.assertEqual(fsa.CAND_LIMIT, len(ids))
        self.assertEqual("F099", ids[0])

    def test_done_rows_excluded_and_priority_order(self):
        rows = [_row("F001", due="第010章", prio="低"), _row("F002", due="第010章", prio="高")]
        ids = fsa.candidate_ids(rows, 10)
        self.assertEqual(["F002", "F001"], ids)

    def test_only_rows_with_planned_payoff_are_tracked(self):
        rows = [_row("F001", last="第009章"), _row("F002", due="第010章"), _row("F003", due="第010章起推進")]
        self.assertEqual(["F002"], fsa.candidate_ids(rows, 10))
        self.assertEqual(["F002"], [r["id"] for r in fsa.tracked_open_rows(rows)])


class ValidateChecksTest(unittest.TestCase):
    TEXT = "林晚把玉珮收進貼身的荷包，明天一早跟我去鋪子。"

    def test_quote_must_be_in_text(self):
        ok, issues = fsa.validate_checks(
            [{"id": "F001", "action": "回收", "quote": "林晚把玉珮收進貼身的荷包", "grounds": "收起來了"}], ["F001"], self.TEXT)
        self.assertEqual(1, len(ok))
        self.assertEqual("回收", ok[0]["action"])
        self.assertEqual([], issues)

        bad, issues = fsa.validate_checks(
            [{"id": "F001", "action": "回收", "quote": "正文根本沒有這一句", "grounds": "x"}], ["F001"], self.TEXT)
        self.assertEqual([], bad)
        self.assertTrue(any("引文不在本章正文" in x for x in issues), issues)

    def test_missing_candidate_is_reported(self):
        ok, issues = fsa.validate_checks([], ["F001", "F002"], self.TEXT)
        self.assertEqual([], ok)
        self.assertTrue(any("F001" in x and "漏了" in x for x in issues), issues)

    def test_unchanged_needs_no_quote(self):
        ok, issues = fsa.validate_checks([{"id": "F001", "action": "未動", "action_alias": "none"}], ["F001"], self.TEXT)
        self.assertEqual(1, len(ok))
        self.assertEqual("未動", ok[0]["action"])
        self.assertEqual([], issues)

    def test_unknown_action_and_unknown_id(self):
        ok, issues = fsa.validate_checks(
            [{"id": "F001", "action": "亂寫", "quote": "x"},
             {"id": "F999", "action": "回收", "quote": "林晚把玉珮收進貼身的荷包"}],
            ["F001"], self.TEXT, known_ids={"F001"})
        self.assertEqual([], ok)
        self.assertTrue(any("看不懂" in x for x in issues), issues)
        self.assertTrue(any("F999" in x and "不在伏筆表" in x for x in issues), issues)

    def test_applied_items(self):
        items = fsa.applied_items([{"id": "F001", "action": "回收"}, {"id": "F002", "action": "推進"},
                                   {"id": "F003", "action": "未動"}, {"id": "F004", "action": "廢棄"}], 12)
        self.assertEqual({"id": "F001", "status": "已回收", "last_seen": "第012章"}, items[0])
        self.assertEqual("推進中", items[1]["status"])
        self.assertEqual(3, len(items))


class FactsTest(unittest.TestCase):
    def test_fact_until_three_languages(self):
        self.assertEqual(12, fsa.fact_until("- 林晚不會武功（至第12章）"))
        self.assertEqual(12, fsa.fact_until("- Rule A (through ch. 12)"))
        self.assertEqual(7, fsa.fact_until("- ルール（第7章まで）"))
        self.assertIsNone(fsa.fact_until("- 這條永遠成立"))

    def test_expiring_only_after_until(self):
        lines = ["林晚不會武功（至第12章）", "玉珮只浮字"]
        self.assertEqual([], fsa.expiring_facts(lines, 12))
        exp = fsa.expiring_facts(lines, 13)
        self.assertEqual(1, len(exp))
        self.assertEqual(12, exp[0][1])

    def test_facts_lines_skips_none(self):
        text = _state_card(["規則A", "（無）", "規則B（至第5章）"], ["F001"])
        self.assertEqual(["規則A", "規則B（至第5章）"], fsa.facts_lines(text))

    def test_validate_facts(self):
        due = ["林晚不會武功（至第2章）"]
        text = "林晚忽然一掌劈斷了桌子。"
        ok, issues = fsa.validate_facts(
            [{"fact": "林晚不會武功", "status": "已變", "quote": "林晚忽然一掌劈斷了桌子", "grounds": "她會武功了"}], due, text)
        self.assertEqual(1, len(ok))
        self.assertEqual("已變", ok[0]["status"])
        self.assertEqual([], issues)

        bad, issues = fsa.validate_facts(
            [{"fact": "林晚不會武功", "status": "已變", "quote": "不存在的句子", "grounds": "x"}], due, text)
        self.assertEqual([], bad)
        self.assertTrue(any("引文不在本章正文" in x for x in issues), issues)

        _, issues = fsa.validate_facts([], due, text)
        self.assertTrue(any("facts_check 漏了" in x for x in issues), issues)

        ok2, issues2 = fsa.validate_facts([{"fact": "林晚不會武功", "status": "仍成立"}], due, text)
        self.assertEqual(1, len(ok2))
        self.assertEqual([], issues2)


class _BookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.book = os.path.join(self.tmp.name, "book")
        shutil.copytree(DEMO, self.book)
        prompts.set_lang("zh-TW")

    def _write(self, rel, text):
        p = layout.path(self.book, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


class WritebackCheckApplyTest(_BookCase):
    def test_verified_check_moves_row(self):
        self._write(layout.MANUSCRIPT + "/" + layout.chapter_md(3), "# 第3章\n\n林晚把玉珮收進貼身的荷包。\n")
        data = {"foreshadow_check": [{"id": "F003", "action": "回收", "quote": "林晚把玉珮收進貼身的荷包", "grounds": "收起來了"}]}
        log = tracking.apply_writeback(self.book, 3, "試章", 100, data)
        rows = {r["id"]: r for r in fsa.rows(self.book)}
        self.assertEqual("已回收", rows["F003"]["status"])
        self.assertEqual("第003章", rows["F003"]["last_seen"])
        self.assertTrue(any("伏筆核對" in x for x in log), log)
        # 其餘候選沒回答 → 要提醒
        self.assertTrue(any("沒有回答" in x for x in log), log)

    def test_unverified_quote_is_not_applied(self):
        self._write(layout.MANUSCRIPT + "/" + layout.chapter_md(3), "# 第3章\n\n林晚把玉珮收進貼身的荷包。\n")
        data = {"foreshadow_check": [{"id": "F003", "action": "回收", "quote": "這句不在正文", "grounds": "x"}]}
        log = tracking.apply_writeback(self.book, 3, "試章", 100, data)
        rows = {r["id"]: r for r in fsa.rows(self.book)}
        self.assertNotEqual("已回收", rows["F003"]["status"])
        self.assertTrue(any("引文不在本章正文" in x for x in log), log)


class WbCheckNewRulesTest(_BookCase):
    def _set_state(self, facts, active, through=3):
        p = layout.path(self.book, layout.STATE_CARD)
        text = _state_card(facts, active).replace("updated_through: 3", "updated_through: %d" % through)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_active_thread_still_listed_after_done(self):
        rows = fsa.rows(self.book)
        for r in rows:
            if r["id"] == "F003":
                r["status"] = "已回收"
        tracking.upsert_table(layout.path(self.book, layout.FORESHADOWING), "foreshadow",
                              [{"id": "F003", "status": "已回收", "last_seen": "第003章"}], "F", "伏筆總表", "伏筆總表", "第003章")
        self._set_state(["林晚不會武功"], ["F003 玉扳指"])
        issues = wb_check.check(self.book, 3)
        self.assertTrue(any("F003" in x and "活躍伏筆" in x for x in issues), issues)

    def test_card_says_payoff_but_table_open(self):
        cp = layout.path(self.book, layout.CHAPTER_CARDS) + "/ch-0003.md"
        with open(cp, "w", encoding="utf-8", newline="\n") as f:
            f.write("---\ntype: chapter-card\nchapter: 3\nstatus: written\n---\n\n# 第3章\n\n## 情節點\n1. F004 要回收玉珮\n")
        issues = wb_check.check(self.book, 3)
        self.assertTrue(any("F004" in x and "要回收" in x for x in issues), issues)

    def test_foreshadow_row_done_without_last_seen(self):
        data = {"foreshadow": [{"id": "F001", "status": "已回收"}]}
        issues = wb_check.check(self.book, 3, data=data)
        self.assertTrue(any("F001" in x and "最後出現" in x for x in issues), issues)

    def test_expired_fact_warns(self):
        self._set_state(["林晚不會武功（至第2章）"], ["F001 玉珮"], through=3)
        issues = wb_check.check(self.book, 3)
        self.assertTrue(any("已過有效期" in x for x in issues), issues)

    def test_due_fact_reported_when_check_changed(self):
        self._set_state(["林晚不會武功（至第2章）"], ["F001 玉珮"], through=3)
        data = {"facts_check": [{"fact": "林晚不會武功", "status": "已變", "quote": "林晚把玉珮收進貼身的荷包", "grounds": "x"}]}
        issues = wb_check.check(self.book, 3, data=data)
        self.assertTrue(any("facts_check" in x or "引文不在本章正文" in x for x in issues), issues)


class ReconcileTest(_BookCase):
    def test_packs_and_apply_and_adopt(self):
        packs = fsa.recon_packs(self.book, 60000)
        self.assertTrue(packs)
        self.assertIn("伏筆", packs[0][0])
        res = [{"changes": [{"id": "F003", "action": "回收", "chapter": "第002章",
                             "quote": "林晚看了三遍，把每個字的筆畫都記下來", "grounds": "測試"}]}]
        msg = fsa.apply_recon(self.book, res)
        self.assertIn("F003", msg)
        draft = {r["id"]: r for r in tables_read_draft(self.book)}
        self.assertEqual("已回收", draft["F003"]["status"])
        rel = tracking.adopt_foreshadow_draft(self.book)
        self.assertEqual(layout.FORESHADOWING, rel)
        self.assertFalse(os.path.isfile(layout.path(self.book, layout.FORESHADOWING_DRAFT)))
        rows = {r["id"]: r for r in fsa.rows(self.book)}
        self.assertEqual("已回收", rows["F003"]["status"])

    def test_unverified_quote_does_not_discard_change(self):
        res = [{"changes": [{"id": "F003", "action": "回收", "chapter": "第002章",
                             "quote": "這句不在任何正文裡", "grounds": "x"}]}]
        msg = fsa.apply_recon(self.book, res)
        self.assertIn("F003", msg)
        self.assertNotIn("引文：「", msg, "對不上正文就不附引文，但判斷要留著")
        rows = {r["id"]: r for r in tables_read_draft(self.book)}
        self.assertEqual("已回收", rows["F003"]["status"])

    def test_batch_recon_ignores_advance(self):
        res = [{"changes": [{"id": "F003", "action": "推進", "chapter": "第002章", "grounds": "x"}]}]
        with self.assertRaises(project.ProjectError):
            fsa.apply_recon(self.book, res)

    def test_recon_only_uses_planned_payoff_rows(self):
        p = layout.path(self.book, layout.FORESHADOWING)
        text = project.read_text(p).replace("第020章", "").replace("第015章", "")
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        packs = fsa.recon_packs(self.book, 60000)
        self.assertIn("F001", packs[0][1])
        self.assertNotIn("| F003 |", packs[0][1])
        self.assertNotIn("| F004 |", packs[0][1])

    def test_recon_packs_can_use_in_memory_sources(self):
        packs = fsa.recon_packs(
            self.book, 60000, upto=5,
            summaries={"5": {"what_happened": "記憶中的摘要甲乙", "situation_change": "", "ends_on": ""}},
            timeline=[{"id": "E900", "revealed_in": "第004章", "reader_knows_now": "記憶中的時間線"}])
        text = packs[0][1]
        self.assertIn("記憶中的摘要甲乙", text)
        self.assertIn("記憶中的時間線", text)
        self.assertIn("第5章", text, "upto 要蓋掉追蹤進度的章號")

    def test_apply_recon_upto_and_no_rollback(self):
        res = [{"changes": [{"id": "F003", "action": "回收", "chapter": "第002章",
                             "quote": "林晚看了三遍，把每個字的筆畫都記下來", "grounds": "測試"}]}]
        with self.assertRaises(project.ProjectError):
            fsa.apply_recon(self.book, res, upto=1)     # 只比對到第1章：第2章的改動不能收
        fsa.apply_recon(self.book, res, upto=5)
        text = project.read_text(layout.path(self.book, layout.FORESHADOWING_DRAFT))
        self.assertIn("updated_through: 第005章", text)
        rows = {r["id"]: r for r in fsa.rows(self.book)}
        self.assertEqual("已埋", rows["F003"]["status"], "正式表要等採用草稿才變")


class ActionWiringTest(_BookCase):
    def test_native_action_writes_draft(self):
        import json
        from studio import native
        from tests.test_writeback_flow import FakeCtx
        out = {"changes": [{"id": "F003", "action": "回收", "chapter": "第002章",
                            "quote": "林晚看了三遍，把每個字的筆畫都記下來", "grounds": "測試"}]}
        c = FakeCtx(self.book, [json.dumps(out, ensure_ascii=False)])
        prompts.set_lang(c.lang)
        native.act_foreshadow_reconcile(c, {})
        self.assertIn("伏筆回收比對完成", c.job.result)
        rows = {r["id"]: r for r in tables_read_draft(self.book)}
        self.assertEqual("已回收", rows["F003"]["status"])

    def test_claude_action_writes_draft(self):
        import json
        from studio import native
        from studio.routers import jobs as jobs_router

        class J:
            def __init__(self, result):
                self.result, self.events = result, []

            def emit(self, kind, **kw):
                self.events.append(kw.get("text", ""))

        out = {"changes": [{"id": "F003", "action": "回收", "chapter": "第002章",
                            "quote": "林晚看了三遍，把每個字的筆畫都記下來", "grounds": "測試"}]}
        job = jobs_router.claude_foreshadow_recon_job("b", self.book, {"id": "cc", "type": "claude_code"}, {})
        j = J(json.dumps(out, ensure_ascii=False))
        prompts.set_lang(native.lang_mod.book_lang(self.book))
        job.after(j)
        self.assertIn("伏筆回收比對完成", j.result)
        self.assertTrue(os.path.isfile(layout.path(self.book, layout.FORESHADOWING_DRAFT)))


def tables_read_draft(book):
    from studio import tables
    return tables.read(book, "foreshadow", layout.FORESHADOWING_DRAFT)["rows"]


if __name__ == "__main__":
    unittest.main()
