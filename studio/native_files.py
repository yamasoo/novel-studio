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
import os
import re
import shutil
import time
import urllib.request

from . import contract, context, kb, lang as lang_mod, migrate, project, prompts, setup_flow, shared, textguard, tracking, volume
from . import fmkeys, layout, sections

# 相容模型偶爾漏寫「檔案」（例如直接寫 <<<CLAUDE.md>>> 或 <<<bible/story-core.md>>>）、
# 或使用簡體／英文標記（文件／档案／file、结束、删除）；省略前綴時僅接受 .md 路徑並排除保留指令字，
# 避免誤吃 <<<追加 ...>>>、<<<刪除 ...>>> 或其他非檔案區塊。
FILE_RE = re.compile(
    r"<<<\s*(?:(?:檔案|档案|文件|file)\s+|(?!(?:追加|刪除|删除|結束|结束)(?:\s|>>>))(?=[^\r\n>]*?\.md[`'\"」]?\s*>>>))([^\r\n>]+?)\s*>>>[ \t]*\r?\n(.*?)\r?\n?[ \t]*<<<\s*(?:結束|结束)\s*>>>",
    re.S | re.I,
)
DEL_RE = re.compile(r"<<<\s*(?:刪除|删除)\s+([^\r\n>]+?)\s*>>>")
APPEND_RE = re.compile(r"<<<\s*追加\s+([^\r\n>]+?)\s*>>>[ \t]*\r?\n(.*?)\r?\n?[ \t]*<<<\s*(?:結束|结束)\s*>>>", re.S)
APPEND_TARGETS = (layout.GLOSSARY,)   # 名詞表太大，只能用追加，不讓模型整份重寫
GLOSSARY_REL = layout.GLOSSARY
CLAIM_RE = re.compile(r"已(?:登錄|寫入|入庫|建立|新增|存入|更新|登記)")
WRITE_PREFIXES = (layout.BIBLE + "/", layout.OUTLINE + "/", layout.SAMPLES + "/")
DELETE_PREFIXES = (layout.BIBLE_DRAFTS + "/",)
DRAFT_PREFIX = layout.BIBLE_DRAFTS + "/"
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
    p = path.strip().strip("`'\"「」").replace("\\", "/").lstrip("./").lstrip("/")
    return p


def parse_blocks(text):
    t = text.strip()
    t_no_append = APPEND_RE.sub("", t)
    files = [(_norm(m.group(1)), m.group(2)) for m in FILE_RE.finditer(t_no_append)]
    dels = [_norm(m.group(1)) for m in DEL_RE.finditer(t_no_append)]
    report = DEL_RE.sub("", FILE_RE.sub("", t_no_append)).strip()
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
        done.append("追加名詞 %d 筆：%s%s" % (len(new_rows), "、".join(r.split("|")[1].strip() for r in new_rows),
                                            ("（%s）" % note) if note else ""))
        if dup:
            skipped.append("已存在、略過：%s" % "、".join(dup))
    return done, skipped


def apply_blocks(book_dir, files, dels, appends=None):
    done, skipped = [], []
    for rel, content in files:
        if rel in APPEND_TARGETS:
            skipped.append("%s（名詞表不整份改寫，請用 <<<追加 bible/glossary.md>>> 只列新增的列）" % rel)
            continue
        ok = (rel == "CLAUDE.md" or rel.startswith(WRITE_PREFIXES)) and rel.endswith(".md")
        try:
            full = project.safe_path(book_dir, rel) if ok else None
        except project.ProjectError:
            ok = False
        if not ok:
            skipped.append("%s（不允許寫入這個位置）" % rel)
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
    answers = dict(p.get("answers") or {})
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
    report = setup_flow.report_md(c.book, c.job.meta)
    c.job.result = ((c.job.result or "").rstrip() + "\n\n" + report).strip()


def spec_setup_new(c, p):
    created = ensure_skeleton(c.book, c.plugin_dir)
    if created:
        c.job.emit("log", text="已建立專案資料夾與範本（%d 項）" % len(created))
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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


def spec_concept(c, p):
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
    pk.add(0, "故事核心診斷方法", ref(c, "novel-outline/references/concept.md"))
    pk.add(1, "目前的 bible/story-core.md", context.read(c.book, layout.STORY_CORE) or tpl(c, layout.TPL_STORY_CORE))
    add_book_core(pk, c, light=True)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_concept"].format(note=prompts.cur()["note_inline_files"].format(note=note) if note else "")
    return "故事核心診斷", task, pk, True


def spec_master_outline(c, p):
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
    pk.add(0, "長篇結構與節奏", ref(c, "novel-outline/references/structure.md"))
    pk.add(1, "全書大綱範本", tpl(c, layout.TPL_BOOK_OUTLINE))
    pk.add(0, "目前的 outline/book.md", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    task = prompts.cur()["task_master_outline"].format(note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "全書大綱", task, pk, True


def spec_volume_outline(c, p):
    v = (p.get("volume") or "一").strip()
    f = layout.volume_file(volume.no_of(v, 1))
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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


def spec_chapter_cards(c, p):
    a = int(p.get("from") or 1)
    b = int(p.get("to") or a)
    a, b = min(a, b), max(a, b)
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
    pk.add(0, "卷綱寫法", ref(c, "novel-outline/references/chapter-card.md"))
    if a <= 3:
        pk.add(1, "開篇與黃金三章", ref(c, "novel-outline/references/opening.md"))
    pk.add(0, "章綱範本（outline/chapters/ch-NNNN.md）", tpl(c, layout.TPL_CHAPTER_CARD))
    pk.add(0, "卷綱", outline_files_text(c))
    ct = contract_text(c)
    if ct:
        pk.add(0, "續寫合約（不可變事實、已揭曉／未揭曉的秘密、卷末承諾）", ct)
    pk.add(2, "全書大綱", context.body(context.read(c.book, layout.BOOK_OUTLINE)))
    for n in range(a, b + 1):
        _, card = context.card_text(c.book, n)
        if card:
            pk.add(1, "既有的第%d章章綱" % n, context.body(card))
    _, prev = context.card_text(c.book, a - 1)
    pk.add(1, "前一章（第%d章）章綱" % (a - 1), context.body(prev))
    pk.add(2, "伏筆總表", context.body(context.read(c.book, layout.FORESHADOWING)))
    cat = shared.book_structure_catalog(c.book)
    if cat:
        pk.add(2, "本書可用的章節結構（依每章劇情性質與目標字數填入章綱 frontmatter 的 structure 欄位）", cat)
    add_book_core(pk, c)
    note = (p.get("note") or "").strip()
    rule = prompts.cur()["contract_rule"]
    len_rule = _card_length_guidance(c.book)
    if p.get("auto"):   # 整章自動流程：直接寫入，不先確認
        task = prompts.cur()["task_cards_auto"].format(a=a, b=b, note=prompts.cur()["note_line_files"].format(note=note) if note else "")
        return "寫章綱 %d～%d" % (a, b), task + "\n\n" + len_rule + "\n\n" + rule, pk, False
    task = prompts.cur()["task_cards"].format(a=a, b=b, note=prompts.cur()["note_line_files"].format(note=note) if note else "")
    return "排章綱 %d～%d" % (a, b), task + "\n\n" + len_rule + "\n\n" + rule, pk, True


def spec_volume_draft(c, p):
    """卷先行：把新一卷的卷綱寫成草稿（outline/drafts/），作者看過再採用。"""
    v = str(p.get("volume") or "1").strip()
    a = int(p.get("from") or 1)
    b = int(p.get("to") or a)
    a, b = min(a, b), max(a, b)
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    return "第%s卷卷綱草稿" % v, task + "\n\n" + prompts.cur()["contract_rule"], pk, True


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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read(300 * 1024).decode("utf-8", "replace")
            data = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", data, flags=re.S | re.I)
            txt = re.sub(r"<[^>]+>", " ", data)
            txt = html_mod.unescape(re.sub(r"\s+", " ", txt)).strip()[:max_chars]
            out.append("〈%s〉\n%s" % (u, txt))
        except Exception as e:      # 抓不到就寫原因，不要讓整個設定生成失敗
            out.append("〈%s〉（抓取失敗：%s）" % (u, e))
    return "\n\n".join(out)


def cards_brief(c, limit=60):
    """章綱清單（章號、章名、一句話），給「從大綱長設定」對齊人物出場。"""
    cards = project._scan_dir(layout.path(c.book, layout.CHAPTER_CARDS))
    lines = []
    for no in sorted(cards)[:limit]:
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
    more = "（只列前 %d 章）" % limit if len(cards) > limit else ""
    return "\n".join(lines) + more


def spec_bible_from_outline(c, p):
    """從大綱／卷綱／章綱長出設定草稿（角色、勢力、世界觀），可附參考方向與網址。"""
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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


def spec_promote(c, p):
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
    pk.add(0, "入庫規則", ref(c, "novel-bible/references/intake-rules.md"))
    for e in project.list_entries(c.book, layout.BIBLE_DRAFTS):
        pk.add(0, "草稿：%s（%s）" % (e["name"], e["file"]), context.read(c.book, e["file"]))
    pk.add(1, "角色範本", tpl(c, layout.TPL_CHARACTER))
    pk.add(2, "勢力範本", tpl(c, layout.TPL_FACTION))
    pk.add(2, "世界觀範本", tpl(c, layout.TPL_WORLD))
    pk.add(1, "目前的名詞表（bible/glossary.md）", context.read(c.book, layout.GLOSSARY))
    add_book_core(pk, c)
    task = prompts.cur()["task_promote"].format(text=p.get("text") or prompts.cur()["promote_none"])
    return "草稿轉正式", task, pk, False


SPECS = {"setup_new": spec_setup_new, "style": spec_style, "preference": spec_preference, "concept": spec_concept,
         "master_outline": spec_master_outline,
         "volume_draft": spec_volume_draft,
         "chapter_cards": spec_chapter_cards, "character": spec_character, "gen_drafts": spec_gen_drafts,
         "bible_from_outline": spec_bible_from_outline, "volume_revise": spec_volume_revise,
         "intake": spec_intake, "promote_drafts": spec_promote}


GATE_MAX_ROUNDS = 2          # 作者說「我要改」時最多再改幾輪，避免無限迴圈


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


def run_spec(c, p, spec, system, draft_only=False):
    label, task, pk, confirm = spec(c, p)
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
    user = ctx_text + P["task_h"] + task + "\n\n" + P["file_rule"] + ("\n\n" + P["confirm_rule"] if confirm else "")
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    out = c.call(msgs, max_tokens=int(c.prov.get("max_output") or 8192), label=label, stage="plan")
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
            out = c.call(msgs, max_tokens=int(c.prov.get("max_output") or 8192),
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


def reply_files(c, out):
    files, dels, report = parse_blocks(out)
    appends = parse_appends(out)
    done, skipped = apply_blocks(c.book, files, dels, appends) if (files or dels or appends) else ([], [])
    return result_text(report, done, skipped) + saved_claim_warning(out, done)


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
    pk = context.Pack(c.budget(int(c.prov.get("max_output") or 8192)))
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
    out = c.call(msgs, max_tokens=int(c.prov.get("max_output") or 8192), label="全書健康檢查", stage="review")
    d = layout.path(c.book, layout.STUDIO_REVIEWS)
    os.makedirs(d, exist_ok=True)
    fn = layout.health_report_file(time.strftime("%Y%m%d-%H%M"))
    with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
        f.write(out)
    c.save_messages(msgs + [{"role": "assistant", "content": out}], {"kind": "chat"})
    c.job.result = out + "\n\n（報告已存到 .studio/reviews/%s）" % fn
