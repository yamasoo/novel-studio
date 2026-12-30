# -*- coding: utf-8 -*-
"""驗證 plugin/skills/novel-deslop/scripts/check_text.py 的 AI 味信號規則。"""
import importlib.util
import os
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugin", "skills", "novel-deslop", "scripts", "check_text.py")


def _load():
    spec = importlib.util.spec_from_file_location("check_text_zh", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_lines(lines):
    ct = _load()
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as fh:
        fh.write("# 第1章 測試\n\n" + "\n\n".join(lines) + "\n")
        path = fh.name
    try:
        return ct.check_file(path, whitelist=[], banned=[], aliases={})["問題"]
    finally:
        os.unlink(path)


def test_negation_inversion_variants_caught():
    samples = [
        "這不是縫合，這是接入。",
        "不是巧合，是安排。",
        "這不是結束。這是開始。",
        "那不是交易——那是勒索。",
        "不是因為怕而是因為恨。",
        "沒有警告，只有黑屏。",
        "與其說是談判，不如說是通牒。",
        "這無關尊嚴，只關乎生存。",
        "他看似隨意，實則步步緊逼。",
    ]
    for s in samples:
        findings = _check_lines([s])
        kinds = [f["類型"] for f in findings]
        assert "AI味：否定翻轉" in kinds, f"預期命中否定翻轉：{s}（實際：{kinds}）"
        levels = [f["等級"] for f in findings if f["類型"] == "AI味：否定翻轉"]
        assert "建議修" in levels, f"否定翻轉門檻為 1，應升為建議修：{s}"
        snips = [f["片段"] for f in findings if f["類型"] == "AI味：否定翻轉"]
        assert any("例：「" in x for x in snips), f"AI 味彙整應附實際命中片段：{snips}"


def test_negation_inversion_no_false_positive():
    clean = [
        "他不是醫生，他在修船。",
        "我不是不想去，今天確實有事。",
        "這不是你的錯，別往心裡去。",
    ]
    findings = _check_lines(clean)
    kinds = [f["類型"] for f in findings]
    assert "AI味：否定翻轉" not in kinds, f"正常句子不應誤報否定翻轉：{findings}"


def test_secondary_ai_signals_caught():
    cases = [
        ("他用一種近乎殘忍的冷靜看著螢幕。", "AI味：萬用狀語"),
        ("他帶著一種奇異的笑意轉過身。", "AI味：萬用狀語"),
        ("但真正可怕的是，艦橋裡沒有人反對。", "AI味：解釋結論"),
        ("那聲音像某種古老的儀式。", "AI味：萬用比喻"),
        ("他喉結滾動了一下。", "AI味：通用表情"),
        ("手指無意識地摩挲著杯緣。", "AI味：通用表情"),
        ("現場彷彿被按下了暫停鍵。", "AI味：罐頭反應"),
    ]
    for text, expected in cases:
        findings = _check_lines([text])
        kinds = [f["類型"] for f in findings]
        assert expected in kinds, f"預期命中 {expected}：{text}（實際：{kinds}）"
