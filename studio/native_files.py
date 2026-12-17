# -*- coding: utf-8 -*-
"""
非 Claude 模型的「規劃與設定」類動作。
模型用檔案區塊輸出要建立或修改的檔案，由 Python 檢查路徑後寫入：

    <<<檔案 bible/characters/周叔.md>>>
    （完整內容）
    <<<結束>>>
    <<<刪除 bible/drafts/周叔.md>>>
"""
import html as html_mod
import json
import os
import re
import shutil
import time
import urllib.request

from . import cards, contract, context, kb, lang as lang_mod, migrate, netsafe, project, prompts, revision, setup_flow, shared, textguard, tracking, upstream, volume
from . import fmkeys, layout, sections

# 相容模型偶爾漏寫「檔案」（例如直接寫 <<<CLAUDE.md>>> 或 <<<bible/story-core.md>>>）、
# 或使用簡體／英文標記（文件／档案／file、结束、删除）；檔案區塊的解析與標記偵測統一放在
# revision.scan_file_blocks／has_block_markers，這裡不再維護另一套 FILE_RE。
DEL_RE = re.compile(r"<<<\s*(?:刪除|删除)\s+([^\r\n>]+?)\s*>>>")
APPEND_RE = re.compile(r"<<<\s*追加\s+([^\r\n>]+?)\s*>>>[ \t]*\r?\n(.*?)\r?\n?[ \t]*<<<\s*(?:結束|结束)\s*>>>", re.S)
APPEND_TARGETS = (layout.GLOSSARY,)   # 名詞表太大，只能用追加，不讓模型整份重寫
GLOSSARY_REL = layout.GLOSSARY
CLAIM_RE = re.compile(r"已(?:登錄|寫入|入庫|建立|新增|存入|更新|登記)")
WRITE_PREFIXES = (layout.BIBLE + "/", layout.OUTLINE + "/", layout.SAMPLES + "/")
DELETE_PREFIXES = (layout.BIBLE_DRAFTS + "/",)
DRAFT_PREFIX = layout.BIBLE_DRAFTS + "/"
# 禁止模型把「應為資料夾、一項一檔」的設定寫成單一總表檔（寫了工作台也讀不到）
FORBIDDEN_SINGLE_FILES = {
    layout.CHARACTERS + ".md": layout.CHARACTERS + "/<角色名>.md",
    layout.FACTIONS + ".md": layout.FACTIONS + "/<勢力名>.md",
    layout.WORLD + ".md": layout.WORLD + "/<主題名>.md",
    layout.BIBLE_DRAFTS + ".md": layout.BIBLE_DRAFTS + "/<名稱>.md",
    layout.VOLUMES_SUBDIR + ".md": layout.VOLUMES_SUBDIR + "/vol-01.md",
    layout.CHAPTER_CARDS + ".md": layout.CHAPTER_CARDS + "/ch-0001.md",
}
# 自由指令裡要求「設計設定」的句子：走草稿流程，產出直接存進 bible/drafts/
DESIGN_RE = re.compile(r"novel-bible|設計世界觀|設計勢力|設計力量體系|建角色|建立角色|生成設定|設定草稿|設計設定")

FILE_RULE = prompts.pack("zh-TW")["file_rule"]       # 相容舊程式碼；實際用 prompts.cur()["file_rule"]
CONFIRM_RULE = prompts.pack("zh-TW")["confirm_rule"]


# ---------------------------------------------------------------------------
# 專案骨架（不需要 AI）
# ---------------------------------------------------------------------------
SKELETON_DIRS = [layout.WORLD, layout.CHARACTERS, layout.FACTIONS, layout.BIBLE_DRAFTS, layout.CHAPTER_CARDS, layout.MANUSCRIPT, layout.CANDIDATES,
                 layout.CHARACTER_STATES, layout.SUMMARIES, layout.SAMPLES, layout.TEMPLATES]
SKELETON_FILES = {  # 目的地: 範本（開新書補骨架只建這八份）
    rel: layout.LIVE_TEMPLATES[rel] for rel in (layout.STORY_CORE, layout.STYLE, layout.AUTHOR_PREFS, layout.GLOSSARY,
                                                 layout.BOOK_OUTLINE, layout.STATE_CARD, layout.FORESHADOWING, layout.TIMELINE)
}


def ensure_skeleton(book_dir, plugin_dir):
    """補齊資料夾、_範本 與空白檔案；不覆蓋既有內容。回傳新建項目清單。"""
    from . import lang as lang_mod
    book_lang = lang_mod.book_lang(book_dir)   # 先取：範本複製進來後，裡面的「語言」是範本的預設值
    created = []
    plugin_dir = context.lang_plugin(plugin_dir, book_lang)
    tpl_dir = os.path.join(plugin_dir, "skills", "novel-setup", "templates")
    for d in SKELETON_DIRS:
        p = os.path.join(book_dir, d)
        if not os.path.isdir(p):
            os.makedirs(p)
            created.append(d + "/")
        if d not in (layout.TEMPLATES,) and not os.listdir(p):
            open(os.path.join(p, ".gitkeep"), "w").close()
    if os.path.isdir(tpl_dir):
        for f in os.listdir(tpl_dir):
            dst = layout.path(book_dir, layout.TEMPLATES, f)
            if not os.path.exists(dst):
                shutil.copyfile(os.path.join(tpl_dir, f), dst)
                created.append(layout.TEMPLATES + "/" + f)
        spec = os.path.join(plugin_dir, "skills", "novel-setup", "references", "project-layout.md")
        dst = layout.path(book_dir, layout.PROJECT_RULES)
        if os.path.isfile(spec) and not os.path.exists(dst):
            shutil.copyfile(spec, dst)
            created.append(layout.PROJECT_RULES)
        for rel, tpl in SKELETON_FILES.items():
            dst = os.path.join(book_dir, rel)
            if not os.path.exists(dst) and os.path.isfile(os.path.join(tpl_dir, tpl)):
                shutil.copyfile(os.path.join(tpl_dir, tpl), dst)
                created.append(rel)
                if rel == layout.STORY_CORE:   # 範本裡的「語言」換成這本書的語言
                    lang_mod.set_book_lang(book_dir, book_lang)
    from . import trackjson
    trackjson.sync(book_dir)        # 新建的追蹤表補上 JSON 正本
    return created


def blank_files(book_dir):
    """還是空白範本（沒填內容）的核心檔案。"""
    out = []
    for rel in (layout.STORY_CORE, layout.STYLE, layout.BOOK_OUTLINE, layout.STATE_CARD):
        p = os.path.join(book_dir, rel)
        if os.path.isfile(p):
            b = context.body(project.read_text(p))
            filled = [l for l in b.split("\n") if l.strip() and not l.startswith("#") and not re.match(r"^\s*[-\d.]+\s*[^：:]*[：:]\s*$", l)]
            if len(filled) < 2:
                out.append(rel)
    return out


# ---------------------------------------------------------------------------
# 檔案區塊
# ---------------------------------------------------------------------------
def _norm(path):
    return revision.normalize_block_path(path)


def parse_blocks(text):
    t = text.strip()
    t_no_append = APPEND_RE.sub("", t)
    blocks = revision.scan_file_blocks(t_no_append)
    files = [(rel, body) for rel, body, _start, _end in blocks]
    dels = [_norm(m.group(1)) for m in DEL_RE.finditer(t_no_append)]
    rest = t_no_append
    for _rel, _body, start, end in reversed(blocks):
        rest = rest[:start] + rest[end:]
    report = DEL_RE.sub("", rest).strip()
    report = re.sub(r"\n{3,}", "\n\n", report)
    return files, dels, report


def parse_appends(text):
    return [(_norm(m.group(1)), m.group(2)) for m in APPEND_RE.finditer(text.strip())]


def _glossary_names(text):
    names = set()
    for line in text.split("\n"):
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells and cells[0] and cells[0] != "名詞" and not set(cells[0]) <= set("-: "):
                names.update(n.strip() for n in cells[0].split("／") if n.strip())
    return names


def apply_appends(book_dir, appends):
    """把新列追加到名詞表末尾；名稱已存在的略過，既有的列一律不動。"""
    done, skipped = [], []
    for rel, body in appends:
        if rel != GLOSSARY_REL:
            skipped.append("追加 %s（只能追加到 bible/glossary.md）" % rel)
            continue
        try:
            full = project.safe_path(book_dir, rel)
        except project.ProjectError:
            skipped.append("追加 %s（路徑不合法）" % rel)
            continue
        if not os.path.isfile(full):
            skipped.append("追加 %s（名詞表不存在）" % rel)
            continue
        cur = project.read_text(full)
        known = _glossary_names(cur)
        new_rows, dup = [], []
        for line in body.split("\n"):
            ls = line.strip()
            if not ls.startswith("|"):
                continue
            cells = [c.strip() for c in ls.strip("|").split("|")]
            if not cells or cells[0] in ("名詞", "") or set(cells[0]) <= set("-: "):
                continue
            names = [n.strip() for n in cells[0].split("／") if n.strip()]
            if not names:
                continue
            if any(n in known for n in names):
                dup.append(names[0])
                continue
            known.update(names)
            new_rows.append(ls)
        if not new_rows:
            skipped.append("追加名詞：沒有新名稱" + ("（已存在：%s）" % "、".join(dup) if dup else ""))
            continue
        tracking.backup(book_dir, full, "追加前")
        added = ("\n" if not cur.endswith("\n") else "") + "\n".join(new_rows) + "\n"
        added, note = textguard.guard_text(book_dir, added)
        project.write_atomic(full, cur + added)
        upstream.stamp(book_dir, rel)
        done.append("追加名詞 %d 筆：%s%s" % (len(new_rows), "、".join(r.split("|")[1].strip() for r in new_rows),
                                            ("（%s）" % note) if note else ""))
        if dup:
            skipped.append("已存在、略過：%s" % "、".join(dup))
    return done, skipped


def apply_blocks(book_dir, files, dels, appends=None):
    done, skipped = [], []
    idx = upstream.Index(book_dir)
    for rel, content in files:
        if rel in APPEND_TARGETS:
            skipped.append("%s（名詞表不整份改寫，請用 <<<追加 bible/glossary.md>>> 只列新增的列）" % rel)
            continue
        if rel in FORBIDDEN_SINGLE_FILES:
            skipped.append("%s（工作台讀取的是資料夾內的一項一檔，不能寫成單一總表檔；請改寫為 %s，或用「從大綱長設定」）" % (
                rel, FORBIDDEN_SINGLE_FILES[rel]))
            continue
        ok = (rel == "CLAUDE.md" or rel.startswith(WRITE_PREFIXES)) and rel.endswith(".md")
        try:
            full = project.safe_path(book_dir, rel) if ok else None
        except project.ProjectError:
            ok = False
        if not ok:
            skipped.append("%s（不允許寫入這個位置）" % rel)
            continue
        if revision.has_block_markers(content):
            skipped.append("%s（內容仍含檔案區塊標記，未寫入）" % rel)
            continue
        if os.path.isfile(full):
            tracking.backup(book_dir, full, "修改前")
            verb = "更新"
        else:
            verb = "新增"
        text, note = textguard.guard_text(book_dir, content.strip() + "\n")
        text = project.normalize_frontmatter(text)   # 舊檔的「欄名：」寫回半形
        text = migrate.fm_rewrite(text)              # 模型寫出中文 frontmatter 鍵或固定值（如 status: 已確認）時轉成 v3 英文 ID
        text = project.ensure_role(text)             # 模型漏寫「定位」時補預設，不要留下空白的角色
        if cards.is_card(rel):
            text = cards.force_status(text, "draft")   # 章綱 status 由程式強制寫入（不採信 AI 輸出）
        text = idx.stamp_text(rel, text)             # 上游雜湊：程式寫入時記下目前的上游來源
        project.write_atomic(full, text)
        done.append("%s %s%s" % (verb, rel, ("（%s）" % note) if note else ""))
    for rel in dels:
        try:
            full = project.safe_path(book_dir, rel)
        except project.ProjectError:
            skipped.append("刪除 %s（路徑不合法）" % rel)
            continue
        if not rel.startswith(DELETE_PREFIXES) or not os.path.isfile(full):
            skipped.append("刪除 %s（只能刪除 bible/drafts/ 裡存在的檔案）" % rel)
            continue
        tracking.backup(book_dir, full, "刪除前")
        os.remove(full)
        done.append("刪除 %s（已備份）" % rel)
    if appends:
        d2, s2 = apply_appends(book_dir, appends)
        done += d2
        skipped += s2
    return done, skipped


def result_text(report, done, skipped):
    out = report.strip() or "（模型沒有附匯報）"
    if done:
        out += "\n\n**已寫入：**\n" + "\n".join("- " + x for x in done)
    if skipped:
        out += "\n\n**略過：**\n" + "\n".join("- " + x for x in skipped)
    if done:
        out += "\n\n修改前的版本都備份在 .studio/backup/。"
    return out


# ---------------------------------------------------------------------------
# 上下文
# ---------------------------------------------------------------------------
def _out_tokens(c, default=8192):
    return int((c.prov or {}).get("max_output") or default)


def _pack(c, reserve=None):
    return context.Pack(c.budget(_out_tokens(c) if reserve is None else reserve))


def tpl(c, name):
    for base in (context.lang_plugin(c.plugin_dir), c.plugin_dir):
        p = os.path.join(base, "skills", *layout.parts(layout.TEMPLATES_IN_SKILLS), name)
        if os.path.isfile(p):
            return project.read_text(p)
    return ""


def ref(c, rel):
    return context.skill_ref(c.plugin_dir, rel)


def entity_index(book_dir):
    lines = []
    for sub, label in ((layout.CHARACTERS, "角色"), (layout.FACTIONS, "勢力"), (layout.WORLD, "世界觀"), (layout.BIBLE_DRAFTS, "草稿")):  # literal-ok: 第二個值是顯示標籤
        for e in project.list_entries(book_dir, sub):
            lines.append("- [%s] %s（%s）%s" % (label, e["name"], e["file"], ("：" + e["summary"]) if e.get("summary") else ""))
    return "\n".join(lines) or prompts.cur()["none_entities"]


def contract_text(c, drop_volume_promise=False):
    """續寫合約（bible/continuation-contract.md）。卷綱草稿要把「卷末承諾」拿掉：那時新卷還不存在。

    合約不存在或章數變了就先補一份（純本機計算，和整章自動流程開跑時做的事一樣）。
    """
    try:
        contract.ensure(c.book)
    except Exception:
        pass
    t = context.body(context.read(c.book, layout.CONTRACT))
    if not (t or "").strip():
        return ""
    if drop_volume_promise:
        t = re.sub(r"##\s*4\.\s*\S.*?(?=##\s*5\.)", "", t, flags=re.S)     # 第 4 節（卷末承諾，三種語言的標題都是「## 4.」開頭）
    return t


def add_book_core(pk, c, light=False):
    rd = lambda r: context.body(context.read(c.book, r))
    pk.add(0, "本書規則（CLAUDE.md）", context.book_rules(c.book))
    pk.add(1, "故事核心", rd(layout.STORY_CORE))
    pk.add(2, "本書文風", rd(layout.STYLE))
    pk.add(2, "作者偏好", rd(layout.AUTHOR_PREFS))
    pk.add(2, "共用作者偏好（所有書都適用；和本書衝突時以本書為準）", shared.prefs_for_context(c.book))
    sname, stext, _ = shared.structure_for(c.book)
    if sname and not light:
        pk.add(3, prompts.cur()["default_structure_title"].format(name=sname), stext)
    if not light:
        pk.add(3, "狀態卡（已寫章節的目前局勢）", rd(layout.STATE_CARD))
        pk.add(4, "名詞表", rd(layout.GLOSSARY))
    pk.add(4, "已有的設定檔", entity_index(c.book))


def outline_files_text(c):
    return "\n\n".join("〈%s〉\n%s" % (f["file"], context.body(context.read(c.book, f["file"])))
                       for f in project.outline_files(c.book) if f["file"] != layout.BOOK_OUTLINE)


# ---------------------------------------------------------------------------
# 各動作：回傳 (標題, 任務說明, Pack, 是否先提案)
# ---------------------------------------------------------------------------
def answers_md(c, answers):
    """把面板訪談的答案寫成模型看得懂的一段（沒有答案時給空集合的說明）。"""
    P = prompts.cur()
    if not answers:
        return P["setup_answers_empty"]
    lines = [P["setup_answers_head"]]
    for key, v in answers.items():
        if not isinstance(v, dict):
            continue
        q = v.get("q") or key
        a = (v.get("a") or "").strip()
        lines.append("- %s：%s" % (q, P["setup_answers_default"] if (v.get("default") or not a) else a))
    return "\n".join(lines)


def setup_interview(c, p):
    """面板問答：一輪最多 4 題，作者一路點選項就好。答案存回 job.meta.params.answers，
    任務重跑或換執行者時直接重用，不會重問。"""
    from . import runner as runner_mod
    P = prompts.cur()
    rounds = P.get("setup_rounds") or []
    answers = dict(p.get("answers") or load_setup_answers(c.book))   # 中斷後續答：重用上次已答的答案
    skip = P.get("setup_skip_option") or "跳過"
    for rnd in rounds:
        qs = rnd.get("questions") or []
        if not qs:
            continue
        skipped = False
        for i, q in enumerate(qs):
            key = q.get("key") or ("q%d" % i)
            if answers.get(key):
                continue                      # 已經回答過（重跑時沿用）
            if c.job.status != "running":
                raise runner_mod.JobStopped()
            hint = ""
            if i == 0:
                hint = (P["setup_round_skip"] if rnd.get("optional") else P["setup_round_hint"]).format(total=len(qs))
            text = c.job.ask(P["setup_ask"].format(round_title=rnd.get("title") or "", n=i + 1,
                                                   total=len(qs), q=q.get("q") or "", hint=hint),
                             options=[{"label": "%s. %s" % (o.get("id") or "", o.get("label") or ""),
                                       "value": "%s. %s" % (o.get("id") or "", o.get("label") or "")}
                                      for o in q.get("options") or []] + [{"label": skip, "value": skip}],
                             allow_text=True)
            raw = (text or "").strip()
            default = (not raw) or raw == skip or raw.startswith("跳過") or raw.startswith("跳过")
            answers[key] = {"q": q.get("q") or "", "a": "" if default else raw, "default": default}
            p["answers"] = answers
            c.job.meta["params"] = p
            try:
                c.job.save()
            except Exception:
                pass
            save_setup_answers(c.book, answers)
            if rnd.get("optional") and i == 0 and default:
                skipped = True
                break
        c.job.emit("log", text="訪談進度：%s 完成（%s）" % (rnd.get("title") or "", "跳過" if skipped else "已回答"))
    return answers


def run_setup_new(c, p, system):
    """開書訪談（API 執行者）：先問完三輪（面板按鈕），再一次呼叫模型產出三個檔案。"""
    params = dict(p or {})
    if c.prov.get("type") != "claude_code":
        params["answers"] = setup_interview(c, params)
        c.job.meta["params"] = params
    run_spec(c, params, spec_setup_new, system)
    clear_setup_answers(c.book)        # 完成了：下次開書訪談不沿用這本書的舊答案
    report = setup_flow.report_md(c.book, c.job.meta)
    c.job.result = ((c.job.result or "").rstrip() + "\n\n" + report).strip()


SETUP_ANSWERS_REL = layout.STUDIO + "/setup-answers.json"


def load_setup_answers(book_dir):
    """上次開書訪談答過的答案（中斷後續答重用；已答題不重問）。"""
    p = layout.path(book_dir, SETUP_ANSWERS_REL)
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict):
        a = data.get("answers")
        return a if isinstance(a, dict) else data
    return {}


def save_setup_answers(book_dir, answers):
    try:
        project.write_atomic(layout.path(book_dir, SETUP_ANSWERS_REL),
                             json.dumps({"answers": answers}, ensure_ascii=False, indent=1))
    except OSError:
        pass


def clear_setup_answers(book_dir):
    p = layout.path(book_dir, SETUP_ANSWERS_REL)
    if os.path.isfile(p):
        os.remove(p)


def spec_setup_new(c, p):
    created = ensure_skeleton(c.book, c.plugin_dir)
    if created:
        c.job.emit("log", text="已建立專案資料夾與範本（%d 項）" % len(created))
    pk = _pack(c)
    pk.add(0, "開書訪談流程", ref(c, "novel-setup/references/interview.md"))
    pk.add(0, "CLAUDE.md 範本", ref(c, "novel-setup/references/claude-md-template.md"))
    pk.add(1, "故事核心範本（bible/story-core.md）", tpl(c, layout.TPL_STORY_CORE))
    pk.add(1, "文風範本（bible/style.md）", tpl(c, layout.TPL_STYLE))
    idea = (p.get("idea") or "").strip() or prompts.cur()["idea_blank"]
    task = prompts.cur()["task_setup_new"].format(book=c.job.book_id, idea=idea,
                                                  answers=answers_md(c, p.get("answers") or {}))
    return "開書訪談", task, pk, False


def spec_style(c, p):
    text = p.get("text", "")
    m = None
    if len(shared.CJK.findall(text or "")) >= 300:   # 貼的是樣本：先用程式統計
        try:
            m = shared.analyze(text, shared.book_names(c.book))
        except shared.SharedError:
            m = None
    pk = _pack(c)
    pk.add(0, "目前的 bible/style.md", context.read(c.book, layout.STYLE) or tpl(c, layout.TPL_STYLE))
    pk.add(0, "文風範本（缺的章節照這個補）", tpl(c, layout.TPL_STYLE))
    pk.add(1, "文風的十三個面向", ref(c, "novel-style/references/style-dimensions.md"))
    pk.add(2, "類型線索表", ref(c, "novel-style/references/genre-cues.md"))
    if m:
        pk.add(0, "樣本的文字指標（程式統計）", shared.metrics_md(m))
    pk.add(2, "本書規則", context.book_rules(c.book))
    task = prompts.cur()["task_style"].format(text=text)
    if m:
        c.after_files = lambda done: _style_metrics_after(c, m, done)
    return "分析文風", task, pk, False


def _style_metrics_after(c, m, done):
    if not any(x.endswith(layout.STYLE) for x in done):
        return
    fp = layout.path(c.book, layout.STYLE)
    t = shared.put_metrics(project.read_text(fp), m)
    project.write_atomic(fp, t)


def spec_preference(c, p):
    pk = context.Pack(c.budget(4000))
    pk.add(0, "目前的 bible/author-prefs.md", context.read(c.book, layout.AUTHOR_PREFS) or tpl(c, layout.TPL_AUTHOR_PREFS))
    task = prompts.cur()["task_preference"].format(date=time.strftime("%Y-%m-%d"), text=p.get("text", ""))
    return "記錄偏好", task, pk, False


def _done_rel(entry):
    """從 apply_blocks 的 done 字串（如「更新 bible/story-core.md（標點 1 處）」）取出純相對路徑。"""
    s = str(entry or "").strip()
    for prefix in ("新增 ", "更新 ", "追加 ", "刪除 "):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
            break
    for sep in ("（", "("):
        if sep in s:
            s = s.split(sep, 1)[0].strip()
    return s.replace("\\", "/")


def _approve_written(book_dir, done, rel, step_id):
    """作者於閘門確認寫入後，由程式標記 status: approved 並記錄完成（2A：狀態由程式設定、不倒退）。"""
    target = rel.replace("\\", "/")
    if not any(_done_rel(x) == target for x in (done or [])):
        return
    fp = layout.path(book_dir, rel)
    if not os.path.isfile(fp):
        return
    text = project.read_text(fp)
    updated = project.set_frontmatter_field(text, "status", "approved")
    if updated != text:
        project.write_atomic(fp, updated)
    from . import setup_flow
    setup_flow.record_done(book_dir, step_id)


def spec_concept(c, p):
    pk = _pack(c)
    pk.add(0, "故事核心診斷方法", ref(c, "novel-outline/references/concept.md"))
    pk.add(1, "目前的 bible/story-core.md", context.read(c.book, layout.STORY_CORE) or tpl(c, layout.TPL_STORY_CORE))
    add_book_core(pk, c, light=True)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_concept"].format(note=prompts.cur()["note_inline_files"].format(note=note) if note else "")
    c.after_files = lambda done: _approve_written(c.book, done, layout.STORY_CORE, "concept")
    return "故事核心診斷", task, pk, True


def spec_master_outline(c, p):
    pk = _pack(c)
    pk.add(0, "長篇結構與節奏", ref(c, "novel-outline/references/structure.md"))
    pk.add(1, "全書大綱範本", tpl(c, layout.TPL_BOOK_OUTLINE))
    pk.add(0, "目前的 outline/book.md", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_master_outline"].format(note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    c.after_files = lambda done: _approve_written(c.book, done, layout.BOOK_OUTLINE, "master")
    return "全書大綱", task, pk, True


def spec_volume_outline(c, p):
    v = (p.get("volume") or "一").strip()
    f = layout.volume_file(volume.no_of(v, 1))
    pk = _pack(c)
    pk.add(0, "長篇結構與節奏", ref(c, "novel-outline/references/structure.md"))
    pk.add(0, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    pk.add(1, "卷綱範本", tpl(c, layout.TPL_VOLUME_OUTLINE))
    pk.add(1, "目前的 %s" % f, context.body(context.read(c.book, f)))
    pk.add(2, "其他卷綱", outline_files_text(c))
    pk.add(2, "伏筆總表", context.body(context.read(c.book, layout.FORESHADOWING)))
    cat = shared.book_structure_catalog(c.book)
    if cat:
        pk.add(2, "本書可用的章節結構（依每章劇情性質與目標字數填入章綱 frontmatter 的 structure 欄位）", cat)
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_volume_outline"].format(v=v, file=f, note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "第%s卷卷綱" % v, task, pk, True


def _card_length_guidance(book_dir):
    """依本書預期每章字數（story-core.md 的 chapter_length 或預設值）計算建議情節點數量與寫法要求。"""
    from . import native
    lang = lang_mod.book_lang(book_dir)
    target = native._core_target(book_dir)
    if not target:
        m = re.search(r"每章字數[：:]\s*(\d+)\s*[～~\-－到至]\s*(\d+)", context.read(book_dir, "CLAUDE.md"))
        target = (int(m.group(1)) + int(m.group(2))) // 2 if m else prompts.pack(lang)["default_target"]
    if lang == "en":
        lo, hi, sc = (3, 4, "1-2") if target <= 1500 else ((5, 6, "2-3") if target <= 2500 else (7, 8, "3-4"))
        return (
            "Expected chapter length is ~%d words. Fill `target_length:` in each chapter card's frontmatter "
            "(adjust up for climax chapters, down for bridge chapters), and write %d-%d concrete plot points "
            "(%s scenes) per chapter — each stating the setting plus specific action, conflict, or dialogue focus "
            "instead of a vague one-line summary. If an existing chapter card is provided, keep its main arc and "
            "hook while expanding thin plot points to %d-%d beats."
        ) % (target, lo, hi, sc, lo, hi)
    if lang == "ja":
        lo, hi, sc = (3, 4, "1〜2") if target <= 2000 else ((5, 6, "2〜3") if target <= 3200 else (7, 8, "3〜4"))
        return (
            "1章あたりの目標文字数は約 %d 文字です。各章カードの frontmatter に `target_length:` を記入し"
            "（山場は多め、つなぎは少なめに調整可）、プロットポイントは %d〜%d 点（%s 場面）で具体的に書いてください。"
            "各点には場所・具体的な行動・対立や会話の焦点を入れ、要約の一文だけで済ませないでください。"
            "既存の章カードがある場合は大筋と引きを保ったまま %d〜%d 点へ具体化してください。"
        ) % (target, lo, hi, sc, lo, hi)
    lo, hi, sc = (3, 4, "1～2") if target <= 2000 else ((5, 6, "2～3") if target <= 3200 else (7, 8, "3～4"))
    return (
        "本書預期每章約 %d 字。請在每章章綱的 frontmatter 填入 `target_length:`（高潮章可略高、過渡章可略低），"
        "並依此字數列出 %d～%d 個具體情節點（涵蓋 %s 個場景）——每點須寫明地點、具體動作、衝突或對話焦點，"
        "避免只寫一句抽象結果導致正文太短。若上下文已有既有章綱，請保留原本主線與章末鉤子，將單薄的情節點細化至 %d～%d 點。"
    ) % (target, lo, hi, sc, lo, hi)


def _volume_outline_texts(c, a, b):
    """把卷綱分成「涵蓋 [a, b] 的目標卷綱」與「其他卷綱」，避免長篇多卷把優先權 0 的上下文塞爆。"""
    vols = volume.list_volumes(c.book)
    hit_rels = {
        v["rel"] for v in vols
        if v.get("lo") is not None and v.get("hi") is not None and v["lo"] <= b and v["hi"] >= a
    }
    files = [f for f in project.outline_files(c.book) if f["file"] != layout.BOOK_OUTLINE]
    if not hit_rels:
        return "\n\n".join("〈%s〉\n%s" % (f["file"], context.body(context.read(c.book, f["file"]))) for f in files), ""
    target, other = [], []
    for f in files:
        chunk = "〈%s〉\n%s" % (f["file"], context.body(context.read(c.book, f["file"])))
        (target if f["file"] in hit_rels else other).append(chunk)
    return "\n\n".join(target), "\n\n".join(other)


def _cards_batch_size(c, book_dir, p=None):
    """計算排章綱每批最多幾章，依最大輸出與目標字數自動分批，避免單次輸出被截斷。"""
    raw = (p or {}).get("cards_per_call")
    if raw not in (None, ""):
        try:
            v = int(raw)
            if v > 0:
                return max(1, min(12, v))
        except (TypeError, ValueError):
            pass
    try:
        opt = int((getattr(c, "opts", None) or {}).get("cards_per_call") or 0)
        if opt > 0:
            return max(1, min(12, opt))
    except (TypeError, ValueError):
        pass
    from . import native
    out_tok = int((c.prov or {}).get("max_output") or 8192)
    ctx_tok = int((c.prov or {}).get("context_tokens") or 32768)
    target = native._core_target(book_dir) or prompts.pack(lang_mod.book_lang(book_dir))["default_target"]
    tok_per_card = 1100 if target <= 2000 else (1400 if target <= 3200 else 1700)
    usable = int(out_tok * 0.65)
    n = max(1, usable // tok_per_card)
    cap = 3 if ctx_tok <= 16384 else (8 if out_tok >= 32768 else 6)
    return min(n, cap)


def _group_ranges(nos, max_len):
    """把排序後的章號清單切成長度不超過 max_len 的連續區間 [(lo, hi), ...]。"""
    if not nos:
        return []
    max_len = max(1, int(max_len))
    out, cur_a, cur_b = [], nos[0], nos[0]
    for n in nos[1:]:
        if n == cur_b + 1 and (n - cur_a + 1) <= max_len:
            cur_b = n
        else:
            out.append((cur_a, cur_b))
            cur_a = cur_b = n
    out.append((cur_a, cur_b))
    return out


def _written_card_nos(files, done):
    """從本次實際寫入的檔案清單中取出成功落地的章綱章號集合。"""
    done_text = "\n".join(done or [])
    nos = set()
    prefix = layout.CHAPTER_CARDS + "/"
    for rel, _ in (files or []):
        if rel.startswith(prefix) and (not done or rel in done_text):
            no = project.chapter_no(os.path.basename(rel))
            if no:
                nos.add(no)
    return nos


def _batch_note(lang, a, b, full_a, full_b, idx, total, overview=True):
    """這一輪分批的提醒。overview=False（整章自動流程）時不能提「已確認的單元總覽表」，
    因為那個流程根本沒有先請作者確認總覽表，模型會反過來抱怨沒收到。"""
    if lang == "en":
        tail = ("follow the confirmed overview table and continue seamlessly from the previous chapter card"
                if overview else "continue from the volume outline and the previous chapter card, staying consistent with the earlier batches")
        return (
            f"This is batch {idx}/{total} of the chapters {full_a}-{full_b} plan. "
            f"Output ONLY the chapter card files for chapters {a}-{b} ({tail})."
        )
    if lang == "ja":
        tail = ("確認済みの概観表に従って展開し、前章カードから自然につなげること"
                if overview else "巻プロットと前章カードから続け、前のバッチと矛盾しないこと")
        return (
            f"これは第{full_a}〜{full_b}章計画の第 {idx}/{total} バッチです。"
            f"第{a}〜{b}章の章カードファイルのみを出力してください（{tail}）。"
        )
    tail = "嚴格依已確認的單元總覽表展開，並順暢接續前一章章綱" if overview else "依卷綱與前一章章綱接續，保持與前幾批一致"
    return (
        f"這是第{full_a}～{full_b}章排綱計畫的第 {idx}/{total} 批。"
        f"本次只需輸出第{a}～{b}章的章綱檔案（{tail}）。"
    )


def _overview_only_note(lang, a, b, batch_size):
    one_batch = (b - a + 1) <= max(1, int(batch_size))
    if one_batch:
        if lang == "en":
            return (
                f"Output ONLY the unit overview table for chapters {a}-{b} in this turn "
                f"(one row per chapter; do NOT output individual chapter files yet). "
                f"Once the author confirms, the studio will write the chapter card files."
            )
        if lang == "ja":
            return (
                f"このターンでは第{a}〜{b}章の単位の概観表のみを出力してください"
                f"（1章1行。個別の章カードファイルはまだ出力しないでください）。"
                f"作者が確認したら、ワークベンチが各章の章カードファイルを書き込みます。"
            )
        return (
            f"本輪請只輸出第{a}～{b}章的單元總覽表（一章一行；先不要輸出個別章綱檔案區塊）。"
            f"作者確認後，工作台會再寫入各章章綱檔案。"
        )
    if lang == "en":
        return (
            f"Because chapters {a}-{b} span many chapters, output ONLY the unit overview table in this turn "
            f"(do NOT output individual chapter files yet). Once confirmed, the studio will automatically "
            f"generate the chapter files in batches of up to {batch_size} chapters to avoid truncation."
        )
    if lang == "ja":
        return (
            f"第{a}〜{b}章は章数が多いため、このターンでは単位の概観表のみを出力してください"
            f"（個別の章カードファイルはまだ出力しないでください）。確認後、最大 {batch_size} 章ずつ自動で分割生成します。"
        )
    return (
        f"因為第{a}～{b}章章數較多，本輪請「只輸出單元總覽表」（先不要輸出個別章綱檔案區塊）。"
        f"作者確認總覽表後，工作台會自動按每批最多 {batch_size} 章分批生成各章檔案，避免輸出被截斷。"
    )


def _entry_type(book_dir, e):
    fm, _ = project.split_frontmatter(project.read_text(layout.path(book_dir, e["file"])))
    return str(fmkeys.value_en("type", fm.get("type")) or "").strip().lower()


def _card_setting_entries(book_dir, scope):
    """排章綱要帶進上下文的設定檔本體（角色／勢力／世界觀，含草稿）。

    scope（卷綱、已確認的總覽表、前一章章綱）點到名的先帶；正式角色不到 9 位時全部帶上。
    以前只給 entity_index 的一行摘要，模型看不到動機、弱點與首次登場，容易自己另創人物。"""
    formal = []
    for sub in (layout.CHARACTERS, layout.FACTIONS, layout.WORLD):
        formal.extend(project.list_entries(book_dir, sub))
    drafts = project.list_entries(book_dir, layout.BIBLE_DRAFTS)
    picked, used = [], set()

    def mentioned(e):
        names = [e["name"]] + [str(a) for a in (e.get("aliases") or [])]
        return any(n and context.name_in_text(n, scope) for n in names)

    for e in formal:
        if mentioned(e):
            picked.append((e, False))
            used.add(e["name"])
    formal_names = {e["name"] for e in formal}
    for e in drafts:
        if e["name"] in formal_names or e["name"] in used:
            continue          # 正式檔優先：同名的草稿不重複帶
        if mentioned(e):
            picked.append((e, True))
            used.add(e["name"])
    formal_chars = [e for e in formal if _entry_type(book_dir, e) == "character"]
    if len(formal_chars) <= 8:
        for e in formal_chars:
            if e["name"] not in used:
                picked.append((e, False))
                used.add(e["name"])
    return picked


def _add_card_setting_context(pk, c, scope):
    for e, is_draft in _card_setting_entries(c.book, scope):
        title = ("設定草稿：%s" if is_draft else "設定：%s") % e["name"]
        pk.add(2, title, context.body(context.read(c.book, e["file"])))


def spec_chapter_cards(c, p, overview_plan="", batch_info=None, overview_only=False):
    a = int(p.get("from") or 1)
    b = int(p.get("to") or a)
    a, b = min(a, b), max(a, b)
    lang = lang_mod.book_lang(c.book)
    pk = _pack(c)
    pk.add(0, "卷綱寫法", ref(c, "novel-outline/references/chapter-card.md"))
    if a <= 3:
        pk.add(1, "開篇與黃金三章", ref(c, "novel-outline/references/opening.md"))
    if not overview_only:
        pk.add(0, "章綱範本（outline/chapters/ch-NNNN.md）", tpl(c, layout.TPL_CHAPTER_CARD))
    target_vol, other_vol = _volume_outline_texts(c, a, b)
    pk.add(0, "卷綱", target_vol)
    ct = contract_text(c)
    if ct:
        pk.add(0, "續寫合約（不可變事實、已揭曉／未揭曉的秘密、卷末承諾）", ct)
    if overview_plan:
        pk.add(0, "已確認的單元總覽表（依此分批展開各章，保持主線與鉤子一致）", overview_plan)
    pk.add(2, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    # 捲動上下文視窗：前文摘要（精簡一句話）＋ 前兩章完整章綱 ＋ 本批既有章綱
    if a > 2:
        brief = cards_brief(c, before=a - 1, tail=30)
        if brief:
            pk.add(1, "先前章綱一句話摘要", brief)
        _, prev2 = context.card_text(c.book, a - 2)
        if prev2:
            pk.add(2, "前兩章（第%d章）章綱" % (a - 2), context.body(prev2))
    _, prev = context.card_text(c.book, a - 1) if a > 1 else (None, "")
    if prev:
        pk.add(1, "前一章（第%d章）章綱" % (a - 1), context.body(prev))
    if not overview_only:
        for n in range(a, b + 1):
            _, card = context.card_text(c.book, n)
            if card:
                pk.add(1, "既有的第%d章章綱" % n, context.body(card))
    scope = "\n".join(x for x in (target_vol, overview_plan, context.body(prev)) if x)
    _add_card_setting_context(pk, c, scope)
    due_fs = context.due_foreshadow_brief(c.book, a, b)
    if due_fs:
        pk.add(1, prompts.cur()["due_fs_head"], due_fs)
    pk.add(2, "伏筆總表", context.foreshadow_for(c.book, scope, a, b, pk=pk))
    cat = shared.book_structure_catalog(c.book)
    if cat:
        pk.add(2, "本書可用的章節結構（依每章劇情性質與目標字數填入章綱 frontmatter 的 structure 欄位）", cat)
    if other_vol:
        pk.add(3, "其他卷綱", other_vol)
    add_book_core(pk, c, light=True)
    sname, stext, _ = shared.structure_for(c.book)
    if sname:
        pk.add(3, prompts.cur()["default_structure_title"].format(name=sname), stext)
    pk.add(3, "狀態卡（已寫章節的目前局勢）", context.body(context.read(c.book, layout.STATE_CARD)))
    pk.add(3, "名詞表", context.glossary_for(c.book, scope, pk=pk))
    note = (p.get("note") or "").strip()
    rule = prompts.cur()["contract_rule"]
    len_rule = _card_length_guidance(c.book)
    extra_parts = [len_rule, rule]
    formal_chars = project.list_entries(c.book, layout.CHARACTERS)
    draft_chars = [e for e in project.list_entries(c.book, layout.BIBLE_DRAFTS)
                   if _entry_type(c.book, e) == "character"]
    if not formal_chars and not draft_chars:
        extra_parts.append(prompts.cur()["cards_no_bible_guard"])
    elif not formal_chars:
        extra_parts.append(prompts.cur()["cards_drafts_only_note"])
    if overview_only:
        extra_parts.insert(0, _overview_only_note(lang, a, b, _cards_batch_size(c, c.book, p)))
    elif batch_info:
        extra_parts.insert(0, _batch_note(lang, a, b, *batch_info, overview=bool(overview_plan)))
    if p.get("auto"):   # 整章自動流程或分批寫入：直接寫入，不先確認
        task = prompts.cur()["task_cards_auto"].format(a=a, b=b, note=prompts.cur()["note_line_files"].format(note=note) if note else "")
        return "寫章綱 %d～%d" % (a, b), task + "\n\n" + "\n\n".join(extra_parts), pk, False
    task = prompts.cur()["task_cards"].format(a=a, b=b, note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "排章綱 %d～%d" % (a, b), task + "\n\n" + "\n\n".join(extra_parts), pk, True


def spec_volume_draft(c, p):
    """卷先行：把新一卷的卷綱寫成草稿（outline/drafts/），作者看過再採用。"""
    v = str(p.get("volume") or "1").strip()
    a = int(p.get("from") or 1)
    b = int(p.get("to") or a)
    a, b = min(a, b), max(a, b)
    pk = _pack(c)
    pk.add(0, "長篇結構與節奏", ref(c, "novel-outline/references/structure.md"))
    pk.add(0, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    ct = contract_text(c, drop_volume_promise=True)
    if ct:
        pk.add(0, "續寫合約（已定稿的事實與未回收伏筆；新卷還沒有卷末承諾）", ct)
    pk.add(1, "卷綱範本", tpl(c, layout.TPL_VOLUME_OUTLINE))
    pk.add(1, "其他卷綱", outline_files_text(c))
    plans = volume.plan_drafts(c.book)
    if plans:
        latest = plans[-1]
        pk.add(1, "上一卷的卷末體檢草稿（%s）" % latest["name"],
               context.body(context.read(c.book, latest["rel"])))
    pk.add(2, "伏筆總表", context.body(context.read(c.book, layout.FORESHADOWING)))
    cat = shared.book_structure_catalog(c.book)
    if cat:
        pk.add(2, "本書可用的章節結構（依每章劇情性質與目標字數填入章綱 frontmatter 的 structure 欄位）", cat)
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_volume_draft"].format(
        v=v, a=a, b=b, file=layout.volume_file(volume.no_of(v, 1), base=layout.VOLUME_DRAFTS), note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "第%s卷卷綱草稿" % v, task + "\n\n" + prompts.cur()["contract_rule"], pk, False


def spec_volume_revise(c, p):
    """修訂既有卷綱：讀正式卷綱與已寫正文的痕跡，輸出「修訂草稿」，由作者看 diff 再套用。"""
    raw = str(p.get("volume") or "").strip()
    try:
        no = int(raw) if raw.isdigit() else (volume._num_from_name(raw) or volume._cn_int(raw))
    except Exception:
        no = 0
    v = volume.official(c.book, no) if no else None
    if not v:
        raise project.ProjectError("找不到第 %s 卷的正式卷綱；新卷請用「開新卷 → 草稿 → 採用」。" % (raw or "?"))
    a, b = v["lo"], v["hi"]
    pk = _pack(c)
    pk.add(0, "長篇結構與節奏", ref(c, "novel-outline/references/structure.md"))
    pk.add(0, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    pk.add(0, "現有正式卷綱（%s）" % v["rel"], context.body(context.read(c.book, v["rel"])))
    pk.add(1, "章綱清單（保留已寫正文對得上的部分）", cards_brief(c))
    ct = contract_text(c)
    if ct:
        pk.add(0, "續寫合約（已定稿的事實與未回收伏筆）", ct)
    pk.add(1, "伏筆總表", context.body(context.read(c.book, layout.FORESHADOWING)))
    pk.add(2, "狀態卡", context.body(context.read(c.book, layout.STATE_CARD)))
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_volume_revise"].format(
        v=no, a=a, b=b, file=layout.volume_revision_file(no), note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "修訂第%d卷卷綱" % no, task, pk, True


def spec_character(c, p):
    name = (p.get("name") or "").strip()
    pk = _pack(c)
    pk.add(0, "角色設計方法", ref(c, "novel-bible/references/character-design.md"))
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    pk.add(1, "角色範本", tpl(c, layout.TPL_CHARACTER))
    for rel in (layout.entry(layout.CHARACTERS, name), layout.entry(layout.BIBLE_DRAFTS, name)):
        pk.add(0, "目前的 %s" % rel, context.read(c.book, rel))
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_character"].format(name=name, info=note or prompts.cur()["info_none"])
    return "角色：%s" % name, task, pk, False


def spec_gen_drafts(c, p):
    pk = _pack(c)
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    pk.add(1, "角色設計方法", ref(c, "novel-bible/references/character-design.md"))
    pk.add(2, "世界觀設計方法", ref(c, "novel-bible/references/worldbuilding.md"))
    pk.add(1, "角色範本", tpl(c, layout.TPL_CHARACTER))
    pk.add(2, "勢力範本", tpl(c, layout.TPL_FACTION))
    pk.add(2, "世界觀範本", tpl(c, layout.TPL_WORLD))
    add_book_core(pk, c)
    task = prompts.cur()["task_gen_drafts"].format(text=p.get("text", ""))
    return "生成設定草稿", task, pk, False


def fetch_urls(raw, limit=3, max_chars=6000):
    """抓作者給的參考網址（只收 http/https，最多 3 個、每個 6,000 字）。失敗不擋流程。"""
    urls = [u.strip() for u in (raw or "").splitlines()
            if u.strip().lower().startswith(("http://", "https://"))][:limit]
    out = []
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "novel-studio/1.17"})
            with netsafe.urlopen(req, timeout=10) as resp:
                data = resp.read(300 * 1024).decode("utf-8", "replace")
            data = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", data, flags=re.S | re.I)
            txt = re.sub(r"<[^>]+>", " ", data)
            txt = html_mod.unescape(re.sub(r"\s+", " ", txt)).strip()[:max_chars]
            out.append("〈%s〉\n%s" % (u, txt))
        except Exception as e:      # 抓不到就寫原因，不要讓整個設定生成失敗
            out.append("〈%s〉（抓取失敗：%s）" % (u, e))
    return "\n\n".join(out)


def cards_brief(c, limit=60, before=None, tail=None):
    """章綱清單（章號、章名、一句話），給「從大綱長設定」與分批排章綱對齊脈絡。"""
    cards = project._scan_dir(layout.path(c.book, layout.CHAPTER_CARDS))
    nos = sorted(cards)
    if before is not None:
        nos = [no for no in nos if no < before]
    total = len(nos)
    more = ""
    if tail is not None and total > tail:
        nos = nos[-tail:]
        more = "\n（僅列最近 %d 章，先前共 %d 章）" % (tail, total)
    elif limit is not None and total > limit:
        nos = nos[:limit]
        more = "\n（只列前 %d 章）" % limit
    lines = []
    for no in nos:
        _rel, text = context.card_text(c.book, no)
        if not text:
            continue
        fm, body = project.split_frontmatter(text)
        one = ""
        m = re.search(r"##\s*" + sections.head_rx(None, "one_line") + r"\s*\n(.*?)(?=\n##|\Z)", body, re.S | re.I)
        if m:
            one = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip().split("\n")[0]
        title = ("《%s》" % fm.get("title")) if fm.get("title") else ""
        lines.append("第%d章%s：%s" % (no, title, one))
    return ("\n".join(lines) + more) if lines else ""


def spec_bible_from_outline(c, p):
    """從大綱／卷綱／章綱長出設定草稿（角色、勢力、世界觀），可附參考方向與網址。"""
    pk = _pack(c)
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    pk.add(1, "角色設計方法", ref(c, "novel-bible/references/character-design.md"))
    pk.add(2, "世界觀設計方法", ref(c, "novel-bible/references/worldbuilding.md"))
    pk.add(1, "角色範本", tpl(c, layout.TPL_CHARACTER))
    pk.add(2, "勢力範本", tpl(c, layout.TPL_FACTION))
    pk.add(2, "世界觀範本", tpl(c, layout.TPL_WORLD))
    pk.add(0, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    pk.add(0, "卷綱", outline_files_text(c))
    pk.add(1, "章綱清單", cards_brief(c))
    pk.add(0, "既有設定索引（避免撞名）", entity_index(c.book))
    add_book_core(pk, c)
    scope = "、".join([x for x, on in (("角色", p.get("roles", True)), ("勢力", p.get("factions", True)),
                                      ("世界觀", p.get("world", True))) if on]) or "角色"
    task = prompts.cur()["task_bible_from_outline"].format(
        scope=scope, refs=(p.get("refs") or "").strip(), urls=fetch_urls(p.get("urls")), note="")
    return "從大綱長設定", task, pk, False


def spec_intake(c, p):
    pk = _pack(c)
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    pk.add(1, "角色範本", tpl(c, layout.TPL_CHARACTER))
    pk.add(2, "勢力範本", tpl(c, layout.TPL_FACTION))
    pk.add(2, "世界觀範本", tpl(c, layout.TPL_WORLD))
    add_book_core(pk, c)
    pk.add(0, "要整理的內容", p.get("text", ""))
    task = prompts.cur()["task_intake"]
    return "整理入庫", task, pk, False


def is_design_request(text):
    return bool(DESIGN_RE.search(text or ""))


def spec_design_draft(c, p):
    """自由指令設計設定：只讀索引（不整份讀名詞表），產出寫進 bible/drafts/。"""
    pk = _pack(c)
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    pk.add(1, "世界觀設計方法", ref(c, "novel-bible/references/worldbuilding.md"))
    pk.add(1, "角色設計方法", ref(c, "novel-bible/references/character-design.md"))
    pk.add(2, "世界觀範本", tpl(c, layout.TPL_WORLD))
    pk.add(2, "勢力範本", tpl(c, layout.TPL_FACTION))
    pk.add(2, "角色範本", tpl(c, layout.TPL_CHARACTER))
    pk.add(1, "設定索引", context.read(c.book, layout.BIBLE_INDEX))
    add_book_core(pk, c)
    task = prompts.cur()["task_design_draft"].format(text=p.get("text", ""))
    return "設計設定草稿", task, pk, False


SPECS = {"setup_new": spec_setup_new, "style": spec_style, "preference": spec_preference, "concept": spec_concept,
         "master_outline": spec_master_outline,
         "volume_draft": spec_volume_draft,
         "chapter_cards": spec_chapter_cards, "character": spec_character, "gen_drafts": spec_gen_drafts,
         "bible_from_outline": spec_bible_from_outline, "volume_revise": spec_volume_revise,
         "intake": spec_intake}


GATE_MAX_ROUNDS = 6          # 作者說「我要改」時最多再改幾輪，避免聊兩句就被強制結束且按鈕消失


def _gate_verdict(text, P):
    """作者的閘門回覆 → ok（寫入）／skip（不寫）／edit（其餘一律當成要改的說明）。"""
    t = (text or "").strip()
    if not t or t == P["gate_option_skip"]:
        return "skip"
    if t == P["gate_option_confirm"]:
        return "ok"
    low = t.lower()
    if low in ("ok", "yes", "y", "confirm") or t in ("確認", "确认", "寫入", "写入"):
        return "ok"
    if low in ("skip", "no", "n") or t.startswith("跳過") or t.startswith("跳过"):
        return "skip"
    return "edit"


def _gate_ask(c, label, files):
    """寫檔前問一次（面板按鈕）。Claude Code 模式沒有 ask，回傳 None 讓呼叫端維持文字說明。"""
    if c.prov.get("type") == "claude_code" or not hasattr(c.job, "ask"):
        return None
    P = prompts.cur()
    names = "、".join(sorted({r for r, _ in files}))
    prompt = P["gate_ask"].format(label=label, files=names) if names else P["gate_ask_none"].format(label=label)
    # 只有兩顆按鈕：要改就直接在下面的框打字送出（打字＝要改，不必先按一顆「我要改」）
    return c.job.ask(prompt, options=[{"label": P["gate_option_confirm"], "value": P["gate_option_confirm"]},
                                      {"label": P["gate_option_skip"], "value": P["gate_option_skip"]}],
                     allow_text=True)


def _kb_query_for_spec(c, p, task):
    parts = [str(task or "")[:800]]
    for k in ("text", "note", "name", "concept", "prompt", "volume"):
        v = (p or {}).get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip()[:500])
    ans = (p or {}).get("answers")
    if isinstance(ans, dict):
        for v in ans.values():
            if isinstance(v, dict) and (v.get("a") or "").strip():
                parts.append(str(v["a"]).strip()[:300])
    core = context.body(context.read(c.book, layout.STORY_CORE))
    if core:
        parts.append(core[:600])
    outline = context.body(context.read(c.book, layout.BOOK_OUTLINE))
    if outline:
        parts.append(outline[:800])
    return "\n".join(parts)


def _call_spec_once(c, p, label, task, pk, system, confirm=False, file_rule=True):
    """組裝 Pack（含 KB 檢索）並執行一次 plan 呼叫，回傳 (msgs, out)。

    file_rule=False：這次輸出不是要寫檔的檔案區塊（例如文件修訂只回完整文件本體）。"""
    kb_title, kb_block = kb.context_block(
        c.book, _kb_query_for_spec(c, p, task), top_k=6, max_chars=4500,
        lang=lang_mod.book_lang(c.book),
    )
    if kb_block:
        pk.add(3, kb_title, kb_block)
        c.job.emit("log", text="已從外部參考知識庫檢索相關設定注入上下文")
    ctx_text, used, dropped = pk.build()
    if dropped:
        c.job.emit("log", text="上下文超出長度，略過：%s" % "、".join(dropped))
    P = prompts.cur()
    user = ctx_text + P["task_h"] + task
    if file_rule:
        user += "\n\n" + P["file_rule"]
    if confirm:
        user += "\n\n" + P["confirm_rule"]
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=_out_tokens(c), label=label, stage="plan")
    return msgs, out


def _doc_revise_rel(p):
    rel = str((p or {}).get("rel") or "").replace("\\", "/").lstrip("/")
    if not revision.doc_revisable(rel):
        raise project.ProjectError("這份文件不支援修訂：%s" % rel)
    return rel


def spec_doc_revise(c, p):
    rel = _doc_revise_rel(p)
    full = project.safe_path(c.book, rel)
    if not os.path.isfile(full):
        raise project.ProjectError("找不到文件：%s" % rel)
    pk = _pack(c)
    pk.add(0, "要修訂的文件（%s）" % rel, project.read_text(full))
    pk.add(1, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    pk.add(2, "故事核心", context.body(context.read(c.book, layout.STORY_CORE)))
    note = str(p.get("notes") or "").strip()
    P = prompts.cur()
    task = P["task_doc_revise"].format(note=(P["author_req"] + note) if note else "")
    return "修訂 %s" % rel.rsplit("/", 1)[-1], task, pk, False


def _doc_revision_output(out, rel, base_text=""):
    """拆出修訂本體與匯報；包膜的抽取與驗證統一交給 revision.sanitize_doc_text。

    base_text 保留給呼叫端標明原稿（漏寫 frontmatter 的沿用由 save_doc_revision 處理）。"""
    t = (out or "").strip()
    report = ""
    from . import native
    if native.DELIM in t:
        t, report = t.split(native.DELIM, 1)
    return revision.sanitize_doc_text(rel, t), report.strip()


def run_doc_revise(c, p, system):
    """通用文件修訂（API 模型）：輸出修訂後的完整文件 → 存成修訂草稿（不動原檔）。"""
    rel = _doc_revise_rel(p)
    full = project.safe_path(c.book, rel)
    if not os.path.isfile(full):
        raise project.ProjectError("找不到文件：%s" % rel)
    base_text = project.read_text(full)
    label, task, pk, _ = spec_doc_revise(c, p)
    msgs, out = _call_spec_once(c, p, label, task, pk, system, confirm=False, file_rule=False)
    new_text, report = _doc_revision_output(out, rel, base_text)
    rec = revision.save_doc_revision(c.book, rel, base_text, new_text,
                                     str(p.get("notes") or ""), report, c.prov.get("id"))
    n = sum(1 for b in revision.diff_blocks_full(base_text, rec["new_text"]) if b["type"] == "change")
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "files", "stage": "plan"})
    c.job.result = "**%s 的修訂草稿好了**：%d 處段落變更，原檔沒有被改動。\n\n%s\n\n%s" % (
        rel, n, prompts.cur()["doc_revise_ready"], report or "")


def spec_card_revise(c, p):
    """批次修訂章綱用：一份章綱＋最新上游資料（故事核心／全書大綱／所屬卷綱／設定／合約）。"""
    no = int(p.get("chapter") or 0)
    rel, card = context.card_text(c.book, no)
    if not rel or not card.strip():
        raise project.ProjectError("第%d章沒有章綱" % no)
    P = prompts.cur()
    pk = _pack(c)
    pk.add(0, "要修訂的章綱（%s）" % rel, card)
    target_vol, _other = _volume_outline_texts(c, no, no)
    if target_vol:
        pk.add(0, "所屬卷綱（最新）", target_vol)
    ct = contract_text(c)
    if ct:
        pk.add(0, "續寫合約（不可變更事實、卷末承諾）", ct)
    pk.add(1, "全書大綱（最新）", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    pk.add(1, "故事核心（最新）", context.body(context.read(c.book, layout.STORY_CORE)))
    pk.add(1, "設定索引（角色／勢力／世界觀）", entity_index(c.book))
    if no > 1:
        _, prev = context.card_text(c.book, no - 1)
        if prev:
            pk.add(1, "前一章（第%d章）章綱" % (no - 1), context.body(prev))
    scope = target_vol or ""
    due_fs = context.due_foreshadow_brief(c.book, no, no)
    if due_fs:
        pk.add(1, P["due_fs_head"], due_fs)
    pk.add(2, "伏筆總表", context.foreshadow_for(c.book, scope, no, no, pk=pk))
    pk.add(2, "名詞表", context.glossary_for(c.book, scope, pk=pk))
    cat = shared.book_structure_catalog(c.book)
    if cat:
        pk.add(2, "本書可用的章節結構（章綱 frontmatter 的 structure 欄位）", cat)
    pk.add(2, "字數與情節點建議", _card_length_guidance(c.book))
    pk.add(3, "狀態卡", context.body(context.read(c.book, layout.STATE_CARD)))
    add_book_core(pk, c, light=True)
    note = str(p.get("notes") or "").strip()
    task = P["task_card_revise"].format(n=no, note=(P["author_req"] + note) if note else "")
    return "修訂章綱 第%d章" % no, task, pk, False


def run_doc_revise_batch(c, p, system):
    """批次修訂章綱：對每個選中且有章綱的章節產生一份修訂草稿（原檔不動；逐章看差異後再套用）。"""
    from . import runner as runner_mod
    p = dict(p or {})
    raw = p.get("noses")
    if not isinstance(raw, (list, tuple)) or not raw:
        raise project.ProjectError("請先勾選要修訂的章節")
    try:
        nos = sorted({int(x) for x in raw if int(x) > 0})
    except (TypeError, ValueError):
        raise project.ProjectError("章號清單格式錯誤")
    notes = str(p.get("notes") or "").strip()
    only_stale = bool(p.get("only_stale"))
    idx = upstream.Index(c.book)
    todo, skipped = [], []
    for no in nos:
        rel, text = context.card_text(c.book, no)
        if not rel or not text.strip():
            skipped.append((no, "no_card"))
            continue
        if only_stale:
            chk = idx.check(rel)
            if not (chk and chk["stale"]):
                skipped.append((no, "not_stale"))
                continue
        todo.append((no, rel))
    if not todo:
        c.job.result = ("選的章節裡沒有「上游已變更」的章綱。" if only_stale else "選的章節沒有可以修訂的章綱。")
        return
    done, failed = [], []
    for i, (no, rel) in enumerate(todo, 1):
        if getattr(c.job, "status", "running") != "running":
            raise runner_mod.JobStopped()
        c.job.emit("log", text="修訂章綱（%d/%d）：第%d章" % (i, len(todo), no))
        try:
            base = project.read_text(layout.path(c.book, rel))
            pp = dict(p, chapter=no)
            label, task, pk, _ = spec_card_revise(c, pp)
            _msgs, out = _call_spec_once(c, pp, label, task, pk, system, confirm=False, file_rule=False)
            new_text, report = _doc_revision_output(out, rel, base)
            rec = revision.save_doc_revision(c.book, rel, base, new_text, notes, report, c.prov.get("id"))
            n = sum(1 for b in revision.diff_blocks_full(base, rec["new_text"]) if b["type"] == "change")
            done.append((no, n))
        except runner_mod.JobStopped:
            raise
        except Exception as e:
            failed.append((no, str(e)))
            c.job.emit("log", text="第%d章修訂失敗：%s" % (no, e))
    lines = []
    if done:
        lines.append("**章綱修訂草稿好了**：%d 章（原檔沒有被改動）。請逐章看差異、選要保留的段落，再按「套用」。" % len(done))
        lines.append("\n".join("- 第%d章：%d 處變更" % (no, n) for no, n in done))
    if skipped:
        lines.append("略過：" + "、".join("第%d章（%s）" % (no, "沒有章綱" if why == "no_card" else "上游沒有變更") for no, why in skipped))
    if failed:
        lines.append("失敗：" + "、".join("第%d章（%s）" % (no, err) for no, err in failed))
    c.job.result = "\n\n".join(lines)


def run_chapter_cards(c, p, system):
    """連續排章綱：超過單次安全上限時自動分批生成、每批重建捲動上下文並即時落盤，
    若單批仍被截斷或漏章則自動縮小批次續排。"""
    p = dict(p or {})
    a0 = int(p.get("from") or 1)
    b0 = int(p.get("to") or a0)
    a0, b0 = min(a0, b0), max(a0, b0)
    overwrite = bool(p.get("overwrite"))
    have = sorted(n for n in range(a0, b0 + 1) if context.card_text(c.book, n)[1])
    prefix = ""
    need = list(range(a0, b0 + 1))
    if not overwrite and have:
        # 批次排章綱：一律略過既有章綱，只補缺（要重產既有請明確帶 overwrite=True）
        need = [n for n in range(a0, b0 + 1) if n not in set(have)]
        prefix = ("第 %d～%d 章中已有 %d 章章綱，已略過（第 %s 章）；只補缺的 %d 章。\n\n" % (
            a0, b0, len(have), "、".join(str(n) for n in have), len(need)))
        c.job.emit("log", text=prefix.strip())
        if not need:
            c.job.result = prefix + "範圍內的章綱都已經有了，沒有重產。（要改既有章綱請用單章修訂，或明確勾選「重產既有章綱」。）"
            return
    total_ch = len(need)
    batch_size = _cards_batch_size(c, c.book, p)
    runs = _group_ranges(need, batch_size)
    a, b = need[0], need[-1]
    p = dict(p, **{"from": a, "to": b})

    def _with_prefix(res):
        return (prefix + res) if prefix else res

    # 小範圍且不先確認（整章自動流程的 auto）：沿用單批 run_spec；本輪確實落盤部分章綱卻漏章時才自動補排。
    # 互動模式一律先總覽確認、再用每批全新的上下文寫檔（不靠多輪歷史；確認過的總覽表會明確帶進每一批）。
    if p.get("auto") and len(runs) == 1 and total_ch <= batch_size:
        wrote_done = run_spec(c, p, spec_chapter_cards, system) or []
        wrote_cards = [x for x in wrote_done if _done_rel(x).startswith(layout.CHAPTER_CARDS + "/")]
        if total_ch <= 1 or not wrote_cards:
            c.job.result = _with_prefix(c.job.result or "")
            return
        written = {n for n in range(a, b + 1) if context.card_text(c.book, n)[1]}
        missing = [n for n in range(a, b + 1) if n not in written]
        if not missing or len(missing) == total_ch:
            c.job.result = _with_prefix(c.job.result or "")
            return
        reason = "單批輸出被截斷" if c.truncated else "模型漏寫部分章綱"
        c.job.emit("log", text="%s，自動補排未完成的章綱：%s" % (reason, "、".join("第%d章" % n for n in missing)))
        sub_sz = max(1, total_ch // 2)
        extra_done, extra_skipped, still_missing = _run_card_batches(
            c, p, system, a, b, _group_ranges(missing, sub_sz), overview_plan="", start_depth=1
        )
        if extra_done:
            c.job.result = (c.job.result or "").rstrip() + "\n\n**自動補排已寫入：**\n" + "\n".join("- " + x for x in extra_done)
        if extra_skipped:
            c.job.result = (c.job.result or "").rstrip() + "\n\n**自動補排略過：**\n" + "\n".join("- " + x for x in extra_skipped)
        if still_missing:
            c.job.result = (c.job.result or "").rstrip() + "\n\n⚠ 仍有章節未完成：%s。" % "、".join("第%d章" % n for n in still_missing)
        c.job.result = _with_prefix(c.job.result or "")
        return

    P = prompts.cur()
    overview_plan = ""
    msgs = []
    # 階段一：互動模式下先產整段單元總覽表並請作者確認（避免總覽就爆輸出）
    if not p.get("auto"):
        if total_ch > batch_size:
            c.job.emit("log", text="共 %d 章（超過單批安全上限 %d 章），先產出單元總覽表供確認，確認後自動分批寫入。" % (total_ch, batch_size))
        else:
            c.job.emit("log", text="共 %d 章，先產出單元總覽表供確認，確認後寫入各章章綱。" % total_ch)
        label, task, pk, _ = spec_chapter_cards(c, p, overview_only=True)
        msgs, out = _call_spec_once(c, p, label + "（總覽）", task, pk, system, confirm=True)
        files, dels, report = parse_blocks(out)
        appends = parse_appends(out)
        rounds = 0
        while True:
            answer = _gate_ask(c, label, files)
            if answer is None:          # Claude Code 模式沒有 ask
                done, skipped = apply_blocks(c.book, files, dels, appends) if (files or dels or appends) else ([], [])
                msgs.append({"role": "assistant", "content": out})
                c.save_messages(msgs, {"kind": "files", "stage": "plan"})
                c.job.result = _with_prefix(result_text(report, done, skipped) + "\n\n" + P["gate_text_hint"])
                return
            verdict = _gate_verdict(answer, P)
            if verdict == "skip":
                msgs.append({"role": "assistant", "content": out})
                c.save_messages(msgs, {"kind": "files", "stage": "plan"})
                c.job.result = _with_prefix(result_text(report, [], []) + "\n\n" + P["gate_skipped"])
                return
            if verdict == "ok":
                # 若模型已一次吐完所有章且未截斷，直接落盤即可
                if files and not c.truncated:
                    got = {project.chapter_no(os.path.basename(r)) for r, _ in files if r.startswith(layout.CHAPTER_CARDS + "/")}
                    if all(n in got for n in need):
                        done, skipped = apply_blocks(c.book, files, dels, appends)
                        msgs.append({"role": "assistant", "content": out})
                        c.save_messages(msgs, {"kind": "files", "stage": "plan"})
                        c.job.result = _with_prefix(result_text(report, done, skipped))
                        return
                overview_plan = (report or out or "").strip()
                break
            if rounds >= GATE_MAX_ROUNDS:
                msgs.append({"role": "assistant", "content": out})
                c.save_messages(msgs, {"kind": "files", "stage": "plan"})
                c.job.result = _with_prefix(result_text(report, [], []) + "\n\n" + P["gate_give_up"].format(n=rounds))
                return
            rounds += 1
            msgs = msgs + [{"role": "assistant", "content": out},
                           {"role": "user", "content": P["gate_adjust"].format(note=(answer or "").strip())}]
            out = c.call(msgs, max_tokens=_out_tokens(c),
                         label=label + "（依作者意見調整）", stage="plan")
            files, dels, report = parse_blocks(out)
            appends = parse_appends(out)
            c.job.emit("log", text="已依作者的意見調整單元總覽（第 %d 輪）。" % rounds)

    # 階段二：分批生成各章章綱，每批重建精簡上下文並即時落盤
    batches = runs
    c.job.emit("log", text="開始分批排章綱：第%d～%d章，共 %d 批（每批最多 %d 章）。" % (a, b, len(batches), batch_size))
    all_done, all_skipped, still_missing, reports, last_msgs = _run_card_batches(
        c, p, system, a, b, batches, overview_plan=overview_plan, start_depth=0, return_details=True
    )
    summary_parts = []
    if overview_plan:
        summary_parts.append(overview_plan)
    if reports:
        summary_parts.append("\n\n".join(reports))
    res = result_text("\n\n---\n\n".join(summary_parts), all_done, all_skipped)
    if still_missing:
        res += "\n\n⚠ 以下章節多次重試後仍未寫出（建議調高「最大輸出」或單獨補排）：%s" % "、".join("第%d章" % n for n in still_missing)
    if last_msgs:
        c.save_messages(last_msgs, {"kind": "files", "stage": "plan"})
    c.job.result = _with_prefix(res)


def _run_card_batches(c, p, system, full_a, full_b, initial_ranges, overview_plan="", start_depth=0, return_details=False):
    """逐批執行章綱生成；每批即時落盤，若截斷或漏章則自動縮小批次補排（最多重試 2 層）。"""
    from . import runner as runner_mod
    queue = [(ba, bb, start_depth) for ba, bb in initial_ranges]
    all_done, all_skipped, reports = [], [], []
    written_all = set()
    last_msgs = []
    batch_idx = 0
    total_est = len(queue)

    while queue:
        if getattr(c.job, "status", "running") != "running":
            raise runner_mod.JobStopped()
        ba, bb, depth = queue.pop(0)
        batch_idx += 1
        tag = "補排" if depth > 0 else "第 %d/%d 批" % (batch_idx, max(total_est, batch_idx))
        c.job.emit("log", text="分批排章綱（%s）：第%d～%d章" % (tag, ba, bb))
        bp = dict(p, **{"from": ba, "to": bb, "auto": True})
        label, task, pk, _ = spec_chapter_cards(
            c, bp, overview_plan=overview_plan,
            batch_info=(full_a, full_b, batch_idx, max(total_est, batch_idx)),
        )
        msgs, out = _call_spec_once(c, bp, label, task, pk, system, confirm=False)
        files, dels, report = parse_blocks(out)
        appends = parse_appends(out)
        done, skipped = apply_blocks(c.book, files, dels, appends) if (files or dels or appends) else ([], [])
        all_done.extend(done)
        all_skipped.extend(skipped)
        if report:
            reports.append("### 第%d～%d章\n%s" % (ba, bb, report))
        last_msgs = msgs + [{"role": "assistant", "content": out}]

        got = _written_card_nos(files, done)
        written_all.update(got)
        missing = [n for n in range(ba, bb + 1) if n not in got]
        if missing and depth < 2:
            span = bb - ba + 1
            if span > 1:
                sub_sz = max(1, span // 2)
                sub_ranges = _group_ranges(missing, sub_sz)
                reason = "輸出被截斷" if c.truncated else "模型略過部分章節"
                c.job.emit("log", text="第%d～%d章有 %d 章未寫出（%s），自動縮小為每批最多 %d 章續排。" % (ba, bb, len(missing), reason, sub_sz))
                for sr in reversed(sub_ranges):
                    queue.insert(0, (sr[0], sr[1], depth + 1))
                total_est += len(sub_ranges)
            elif not c.truncated and depth == 0:
                c.job.emit("log", text="第%d章未輸出檔案區塊，自動重試一次。" % ba)
                queue.insert(0, (ba, bb, depth + 1))
                total_est += 1
            elif c.truncated:
                c.job.emit("log", text="⚠ 單排第%d章仍被截斷，請調高「最大輸出」。" % ba)

    expected = [n for ba, bb in initial_ranges for n in range(ba, bb + 1)]
    still_missing = [n for n in expected if n not in written_all]
    if return_details:
        return all_done, all_skipped, still_missing, reports, last_msgs
    return all_done, all_skipped, still_missing


def run_spec(c, p, spec, system, draft_only=False):
    P = prompts.cur()
    label, task, pk, confirm = spec(c, p)
    msgs, out = _call_spec_once(c, p, label, task, pk, system, confirm=confirm)
    files, dels, report = parse_blocks(out)
    appends = parse_appends(out)
    blocked = []
    if draft_only:   # 草稿模式：只允許寫進指定資料夾（預設 bible/drafts/），正式檔案一律不動
        prefix = draft_only if isinstance(draft_only, str) else DRAFT_PREFIX
        blocked = ["%s（草稿模式：只能寫進 %s）" % (r, prefix) for r, _ in files if not r.startswith(prefix)]
        blocked += ["%s（草稿模式不追加、不刪檔）" % r for r, _ in appends]
        blocked += ["刪除 %s（草稿模式不刪檔）" % r for r in dels]
        files = [(r, b) for r, b in files if r.startswith(prefix)]
        appends, dels = [], []
    if c.truncated:
        report += "\n\n⚠ 這次輸出被截斷，最後一個檔案可能沒寫完（沒寫完的檔案不會寫入）。請調高「最大輸出」後再執行一次。"
    # 寫檔前的閘門：作者按「確認，寫進檔案」才落地；按「我要改」就照他的話再產一次（最多兩輪）。
    gate_note = ""
    if confirm and not draft_only:
        rounds = 0
        while True:
            answer = _gate_ask(c, label, files)
            if answer is None:          # Claude Code 模式沒有 ask：維持原本的文字說明
                gate_note = P["gate_text_hint"]
                break
            verdict = _gate_verdict(answer, P)
            if verdict == "skip":
                files, dels, appends = [], [], []
                gate_note = P["gate_skipped"]
                break
            if verdict == "edit":
                if rounds >= GATE_MAX_ROUNDS:
                    files, dels, appends = [], [], []
                    gate_note = P["gate_give_up"].format(n=rounds)
                    break
                rounds += 1
                instruction = P["gate_adjust"].format(note=(answer or "").strip())
            else:
                # 若上一輪（提案或調整輪）模型已直接吐出完整檔案區塊，作者既已確認就直接寫入，
                # 不必多叫一次模型（也避免模型誤以為要進下一階段而寫錯檔名）。
                if files or dels or appends:
                    break
                # 作者按確認，且上一輪確實只給提案沒有檔案區塊：請模型把檔案吐出來
                instruction = P["gate_write_now"]
            msgs = msgs + [{"role": "assistant", "content": out},
                           {"role": "user", "content": instruction}]
            out = c.call(msgs, max_tokens=_out_tokens(c),
                         label=label + ("（依作者意見調整）" if verdict == "edit" else "（寫入）"), stage="plan")
            files, dels, report = parse_blocks(out)
            appends = parse_appends(out)
            if verdict == "ok":
                if not (files or dels or appends):
                    gate_note = P["gate_no_files"]
                break
            c.job.emit("log", text="已依作者的意見重產一次（第 %d 輪）。" % rounds)
    done, skipped = apply_blocks(c.book, files, dels, appends) if (files or dels or appends) else ([], [])
    skipped = skipped + blocked
    hook = getattr(c, "after_files", None)
    if hook:
        c.after_files = None
        hook(done)
    msgs.append({"role": "assistant", "content": out})
    c.save_messages(msgs, {"kind": "files", "stage": "plan"})
    c.job.result = result_text(report, done, skipped)
    if gate_note:
        c.job.result += "\n\n" + gate_note
    return done


def reply_files(c, out):
    files, dels, report = parse_blocks(out)
    appends = parse_appends(out)
    done, skipped = apply_blocks(c.book, files, dels, appends) if (files or dels or appends) else ([], [])
    text = result_text(report, done, skipped) + saved_claim_warning(out, done)
    if not done and not skipped:
        text += "\n\n" + prompts.cur()["reply_no_files_note"]
    return text


def saved_claim_warning(out, done):
    """模型說「已登錄／已寫入」，但這一輪沒有任何檔案被寫入：明確警告，避免被當成已入庫。"""
    if done or not CLAIM_RE.search(out or ""):
        return ""
    return "\n\n⚠ 這次**沒有寫入任何檔案**，上面「已登錄」之類的說法只是文字。要入庫請用「整理內容入庫」。"


# ---------------------------------------------------------------------------
def act_setup_check(c, p):
    created = ensure_skeleton(c.book, c.plugin_dir)
    blanks = blank_files(c.book)
    lines = []
    lines.append("補上了 %d 個缺少的資料夾或範本：%s" % (len(created), "、".join(created)) if created else "資料夾與範本都齊全。")
    if not os.path.isfile(os.path.join(c.book, "CLAUDE.md")):
        lines.append("還沒有 CLAUDE.md（本書規則），建議先做「開書訪談」。")
    if blanks:
        lines.append("這些檔案還是空白範本：%s。" % "、".join(blanks))
    ents = {k: len(project.list_entries(c.book, rel)) for k, rel in (
        ("角色", layout.CHARACTERS), ("勢力", layout.FACTIONS), ("世界觀", layout.WORLD), ("草稿", layout.BIBLE_DRAFTS))}  # literal-ok: 鍵是顯示標籤
    lines.append("目前設定：角色 %d、勢力 %d、世界觀 %d、草稿 %d。" % (ents["角色"], ents["勢力"], ents["世界觀"], ents["草稿"]))  # literal-ok: 顯示標籤
    chs = project.scan_chapters(c.book)
    lines.append("章綱 %d 章、已寫正文 %d 章。" % (sum(1 for x in chs if x["card_file"]), sum(1 for x in chs if x["text_file"])))
    if not os.path.isdir(os.path.join(c.book, ".git")):
        lines.append("這本書還沒有 git 版本控制；需要的話在書目錄執行 `git init`，之後每採用一章會自動提交。")
    c.job.result = "\n\n".join(lines)


def act_review_all(c, p, system):
    pk = _pack(c)
    pk.add(0, "審查清單", ref(c, "novel-review/references/checklist.md"))
    ov = project.overview(c.book)
    pk.add(0, "工作台偵測到的警示", "\n".join("- %s：%s" % (a["kind"], a["text"]) for a in ov["alerts"]) or prompts.cur()["no_alerts"])
    pk.add(1, "伏筆總表", context.body(context.read(c.book, layout.FORESHADOWING)))
    pk.add(1, "時間線", context.body(context.read(c.book, layout.TIMELINE)))
    pk.add(1, "狀態卡", context.body(context.read(c.book, layout.STATE_CARD)))
    sums = project._scan_dir(layout.path(c.book, layout.SUMMARIES))
    pk.add(2, "全部章節摘要", "\n\n".join(context.body(context.read(c.book, layout.SUMMARIES + "/" + sums[k])) for k in sorted(sums)), keep="tail")
    roles = []
    for e in project.list_entries(c.book, layout.CHARACTER_STATES):
        fm, _ = project.split_frontmatter(context.read(c.book, e["file"]))
        roles.append("- %s：最後登場 %s" % (e["name"], fmkeys.ch_disp(fm.get("last_appearance")) or "—"))
    pk.add(2, "角色最後登場", "\n".join(roles))
    add_book_core(pk, c)
    from . import native
    user = pk.build()[0] + prompts.cur()["task_h"] + prompts.cur()["task_review_all"].format(latest=ov["latest"], fmt=native.review_report_format(c))
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=_out_tokens(c), label="全書健康檢查", stage="review")
    d = layout.path(c.book, layout.STUDIO_REVIEWS)
    os.makedirs(d, exist_ok=True)
    fn = layout.health_report_file(time.strftime("%Y%m%d-%H%M"))
    with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
        f.write(out)
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "chat"})
    c.job.result = out + "\n\n（報告已存到 .studio/reviews/%s）" % fn
