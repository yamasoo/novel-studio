# Novel Studio

> Language: [繁體中文](README.md) · English · [日本語](README.ja.md)

A **local** workbench for writing long-form serial novels with AI. You decide where the story goes; the AI writes the words; the workbench keeps the files, the order of work and the memory of what happened earlier. Everything is plain text (Markdown plus a little YAML) in a folder you own, tied to no service.

This page goes from installation all the way to a finished book. To see the screens first, download the [tutorial slides](demo/小說工作台_新手教學.pptx) (Chinese only) or press "Add the sample book" on the bookshelf.

![From a new book to a finished one](static/images/01-三層流程.svg)

## What this workbench does

It splits "write a book" into pieces you can do separately: settings, outlines, one chapter, checking, revision, final draft. Each piece can be re-run alone, so a step you do not like never forces you to redo everything.

### How the work is split

- **You** decide the story, read the drafts and choose which version stays. Every "should it?" stays with you.
- **The AI** does one thing at a time — write this chapter, review this chapter, turn these notes into a table. It reads the real files in your folder.
- **The workbench** keeps files and order. AI drafts always land in `candidates/` first; nothing enters your manuscript until you accept it, and everything is backed up before it is touched.

The AI can be swapped: Claude Code (your Claude subscription), or Google Gemini API (with `.env` key support, thinking mode and relaxed creative safety filters), DeepSeek, llama.cpp or any OpenAI-compatible service. Switch runners and the same book still reads.

## Install

### Windows

1. Install [Python 3.9 or newer](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Download or `git clone` this project anywhere.
3. Double-click `start.bat`. The first run creates a virtual environment and installs the packages; it takes a few minutes.
4. Your browser opens http://127.0.0.1:8765 .

### macOS and Linux

Run `./start.sh` in a terminal. Everything else is the same.

### First start

The workbench runs only on your own machine and accepts loopback connections only (127.0.0.1 / localhost / ::1). It is not exposed to the network, and binding `0.0.0.0` or opening it to a LAN is not supported; `allowed_hosts` keeps local hosts only and is no longer an external-access switch. On first start the bookshelf asks you to pick a folder as the **library** — make a new folder such as `novels` inside your documents. It never reuses an existing folder on its own.

To look around first, press "Add the sample book": it drops in a three-chapter sample you can change or delete freely. The Chinese sample is [《退婚之後》](demo/退婚之後/); the English one is [*The Lantern Road*](demo/en_TheLanternRoad/); the Japanese one is [《辺境の薬師と竜の約束》](demo/ja_辺境の薬師と竜の約束/).

For backend setup (Gemini / DeepSeek keys, a llama.cpp endpoint), see **[Install and settings](docs/安裝與設定.md)**.

## Start a new book

A book runs in three layers: the **setup layer** (once) → the **volume layer** (once per volume) → the **wrap-up layer** (after the last chapter).
At any moment the overview page shows exactly one primary button — "next step". Everything else is secondary, so you never have to hunt for the right action.

### 1. Setup layer (once)

1. **Open-book interview.** On the bookshelf press "New book". Three ways to start: an interview (the workbench asks a round of questions and produces the skeleton), a skeleton borrowed from a reference book, or importing an existing manuscript. Resuming an interrupted interview reuses the answers you already gave; re-applying a reference skeleton to an existing book only fills missing files and never overwrites existing content.
2. **Story core → whole-book outline → first volume outline.** The step bar on the overview page shows where you are; pressing "next step" is exactly the next thing to do.
3. **Initial settings.** Before writing, give characters, factions and the world some substance (at least 3 real character files, plus at least one faction or world file). Press "Grow settings from the outline" to draft them, then "Promote drafts" to make them official; drafts alone do not count. Promotion is a programmatic move with no AI call; a same-name formal file is not overwritten and is listed as a conflict for you to resolve.
4. **Chapter cards for the first 10 chapters.** The first volume defaults to 10 chapters (later volumes follow the previous volume's actual chapter count). Batch card generation skips existing cards by default and only fills gaps; a card's status is programmatically enforced as `draft` → author-approved `approved` → `written` after the chapter enters the manuscript.

Step completion is decided by the program: the explicit `status: approved` / `locked` written into the files and `.studio/setup-progress.json` are authoritative and never move backwards; word-count thresholds remain only for old files without a status.

The setup interview also writes a `CLAUDE.md` — the book's writing charter, read by the AI on every task.

### 2. Volume layer (repeat for every volume)

1. **Plan this volume's chapter cards.** The first volume (and any volume without a previous one) defaults to 10 chapters; later volumes follow the previous volume's actual chapter count. The overview tells you which chapter the volume is planned up to and how many cards are still missing; batch generation skips existing cards by default and only fills gaps.
2. **Write the volume.** Manually that is five actions per chapter (write → de-AI → review → revise → accept) and you can stop between paragraphs; the volume card also offers "Run the rest of this volume automatically", which hands over to Full-chapter automation.
3. **End-of-volume check.** When the volume is full, the next step becomes "End-of-volume check": it compares the volume outline with the manuscript, reports unpaid foreshadowing and style drift, and can produce a volume-outline update draft.
4. **Backfill this volume's settings.** The same card offers "Derive settings from the manuscript (this volume)", bringing character state, new terms and tracking data back up to date so the next volume does not write from stale material.
5. **Open the next volume.** After the check, the next step becomes "Volume 2 outline", then chapter cards and writing again — repeating until the book is finished.

### 3. Wrap-up layer

After the last chapter, the final volume still gets its end-of-volume check and settings backfill, which leaves the story bible in its finished state. Illustration, EPUB and covers are separate features running alongside, not part of this flow.

## Writing a chapter

![Candidate draft to final draft](static/images/02-候選稿到定稿.svg)

### Candidate drafts: the AI's draft stays aside

Press "Write chapter". The draft lands in `candidates/`; not a character of your manuscript changes. Send it back for a rewrite, or throw it away — your manuscript is untouched.

### Checks and revision

Several local checks sit next to the candidate: wording and typos, AI-sounding prose, simplified characters and punctuation. To change sentences, use "Review and revision": it lists the original and the proposal passage by passage, you pick one per passage, then apply.

"Cold read" looks for things you know but the reader does not: the AI first reads only the text and what came before, says what it took from it and what was unclear, and only then is that compared with the chapter card and foreshadowing. Gaps that are not deliberate go into the review notes, where you tick and revise as usual. Each run calls the AI twice; the whole-chapter pipeline can include it too, off by default.

Traditional Chinese books get one more layer: the model occasionally returns Simplified Chinese or mainland wording, and the workbench converts it to Traditional, swaps in Taiwan wording and full-width punctuation before writing, telling you what it changed. When a whole passage is simplified it does not silently convert — it asks you to re-run that step instead.

Chapter cards, volume outlines, story core, book outline and bible files share the same revision flow: a revision draft is created first (the original is untouched), you compare the passage-by-passage diff and pick which version to keep, and nothing is written back until you press "Apply" (backed up first). When an upstream file changes (story core → book outline → volume outline → initial settings → chapter cards), downstream files show an orange "upstream changed" hint; it only reminds you and never edits the file automatically — you can keep the current state or revise again.

### Final draft: into the manuscript, tracking updated

 "Accept" moves the candidate into `manuscript/` and updates tracking (chapter summary, status card, threads, timeline, glossary) in the same move. Until then tracking does not change, so revising an old chapter never rewinds later records. Once the text is written, the program sets that card's `status` to `written`.

Every file is backed up to `.studio/backup/` before it is touched, keeping the newest 30 per group. The Backups page (indexed by `.studio/backup/index.json`) shows the diff between a backup and the current file and can restore it; before restoring, the current file is backed up again.

## Let it run on its own

Full-chapter automation chains the steps: plan the card → write the chapter → check against the card → de-AI polish → style check → review → auto-tick the notes → revise → apply → accept and write tracking back. If any step fails it stops there; fix it and continue from that step without redoing the earlier ones.

- **Turbo Draft Mode.** A simplified automation flow that picks only chapters in range with a chapter card and no draft yet, writing candidates back-to-back (no review, no auto-accept, never touches the manuscript) — ideal for fast drafting before polishing.
- **Autopilot.** Every K chapters it pauses to check the must-fix issues and style drift, and refuses to keep writing when they fail.
- **It will not wait forever.** A step that runs past 30 minutes, or produces no output for 10 minutes, is stopped and reported, so you can continue from that step.
- **Interruptions are recoverable.** When a task is cut off or you press stop, the text already written is saved as a recovery draft.

## What a book looks like on disk

![A book's folders](static/images/03-一本書的資料夾.svg)

A book is one folder with six subfolders: `bible/` (the story bible), `outline/` (outlines and chapter cards), `manuscript/`, `candidates/`, `tracking/` and `.studio/`, plus a `book.json` that records the title, the language and the format version. Pure text throughout: open it, edit it directly, refresh the page (the workbench always reads the files).

Folder names, system file names and frontmatter keys are **fixed English names** in every language (`bible/characters/`, `manuscript/ch-0001.md`, `status: draft`); the names you choose (character files, chapter titles) stay as you wrote them. Template section headings, tracking-table columns, the reports the workbench writes and the story itself follow the **book's language**. The interface language is a separate setting (bottom right).

Threads, timeline, reader knowledge, relationships and the glossary each have a `.md` table and a `.json` file of the same name. You can edit the `.md` directly; the workbench syncs it the next time it reads the file.

**`.studio/` is not a cache**: it holds backups, task records, indexes and reverse-engineering progress. To free space, delete only cache files, never the folder.

To move machines, copy the folder. To keep versions, use git or any sync tool.

## Other everyday features

- **Export.** EPUB 3 or plain text, optional chapter range, can include outlines, chapter cards, the story bible and tracking.
- **Promo cards and pitch deck**: built from the story core, story bible and manuscript, with no AI call. Cards download as PNG (square, portrait, story, landscape); the deck is one HTML file that plays offline and prints to PDF. Spoilers are left out unless you tick them.
- **Novel translation & bilingual reader (integrated `novel-studio-transfer`).** Open **Translation Shelf** under Workbench to import TXT/EPUB for JA↔ZH and EN↔ZH translation with a 4-mode bilingual reader and EPUB 3 / TXT export; for your own books, **Translate Book** under Output & Tools performs read-only incremental sync of `manuscript/` and `bible/glossary.md` into an isolated translation library without touching manuscripts. Supports local `llama.cpp` (auto-switching Hy-MT3 / SakuraLLM GGUFs), DeepSeek, native Google Gemini API, high-frequency term extraction, and Novelia JSON glossary import/export.
- **Illustrations and visual cards.** Connect Stable Diffusion WebUI Forge Neo or ComfyUI for covers, chapter and setting images, with style presets and prompt management; characters support **structured visual cards** (`bible/visual-cards/`, compatible with comic sections and visual novel avatar / sprite / 7 expressions), with both single and **batch sequential prompt generation** from selected bible entries.
- **Import a manuscript.** TXT, Markdown or Word; encoding is detected and chapters are split, with optional Simplified-to-Traditional conversion.
- **Build settings from the text.** For a finished book, the AI works backwards to characters, factions, world, outlines and tracking. Drafts wait for review group by group; reverse-engineered chapter cards are written into the formal chapter cards as well. All four groups (settings, outline, chapter cards, tracking) default to merge: an existing file only receives missing fields, paragraphs or rows, differing content is collected at the end of the file for you to check, and a file that does not exist yet is created as a formal file (chapter cards included; volume numbers use Arabic numerals). Switch any file to replace-with-reverse or keep-current per file; anything overwritten is backed up first. Legacy reverse cards kept in `outline/chapters/_reverse/` can still be reviewed read-only from the “Reverse chapter cards” card on the Outline page.
- **Bible merge and consolidation.** Select duplicate characters, factions or world entries to merge (preserving aliases and text while cascading updates to character states, relationships and visual cards), and use "AI consolidate sections" to fold appended merge/reverse sections back into the standard headings (backed up first).
- **Shared library.** Build a style or a chapter structure once and apply it to every book.
- **Reader knowledge ledger and relationship table.** What the reader knows so far and who relates to whom, fed into context when continuing.
- **Drift check.** At the end of a volume, compare what the outline promised with what was written, and draft an outline update.
- **Continuation contract.** Fixes the immutable facts, the voice and the open promises, and is honoured first when continuing.

## Integration with t2x-suite

Novel Studio can serve as the upstream source of truth in [t2x-suite](https://github.com/yamasoo/t2x-suite), sharing manuscripts, character sheets, and structured visual cards (`bible/visual-cards/`) read-only with downstream adaptation workbenches:

- **[T2VN](https://github.com/yamasoo/text_2_visual_novel)**: Turns novels into playable Ren'Py visual novels (script tagging, sprites, BGM, and voice).
- **[Manga Studio](https://github.com/yamasoo/manga-studio)**: Adapts novels into manga pages (visual bible, storyboards, ComfyUI rendering, lettering, and page composition).

When launched through `t2x-suite`, the topbar automatically shows `Portal ↗`, `T2VN ↗`, and `Manga Studio ↗` jump links and syncs UI language from the Portal; in standalone mode, cross-app links stay hidden.

## Upgrading from 2.x

3.0.0 renames a book's folders, file names and field names from Chinese to English (`設定/` → `bible/`, `正文/第001章_標題.md` → `manuscript/ch-0001.md`). Books in the old format appear on the bookshelf under "Format update needed":

1. Press "Convert". The workbench does a dry run first and lists every step, how many files move and the content counts; nothing changes until you confirm.
2. The whole book is zipped to a backup (`.studio/migrate/`) before converting, and afterwards the chapter count, word count, settings and tracking rows are compared. If anything doesn't match, the book is restored automatically.
3. From the command line: `python tools/migrate_v3.py <book or library folder> --dry-run` to look first, drop `--dry-run` to convert, `--rollback` to restore from the backup.

Your text, setting content and the names you chose are not changed; only locations and system names are. If you keep the book folder in git, the renames show up as deletions plus additions, so commit the conversion on its own.

## Troubleshooting & Recommended Settings

Novel Studio covers local models, cloud APIs, and multi-stage writing workflows. Below are recommended settings with reasons, plus quick fixes for common issues.

### 1. Recommended Settings (Why & How)

| Setting | Location | Recommended | Why |
|---|---|---|---|
| **Reasoning: Adapter** | Settings → Cloud & AI → Local provider card | For Qwen3 / `llama.cpp`, select **`llama.cpp / Qwen3 (chat_template_kwargs.enable_thinking)`** | Leaving it as `none` prevents `enable_thinking: false` from being sent even when Structured is set to Off, causing quantized local models to loop during JSON tasks. |
| **Reasoning: Per-stage** | Same as above | Structured: **Off**; Draft: **Low**; Plan: **High**; Review: **High** (or **Off** if looping) | JSON reconciliation, checks, and writeback do not need long reasoning; turning it off is faster and avoids loops. |
| **Context Mode** | Settings → Cloud & AI → Provider card | **Standard** for large cloud models; **Compact** for local models | Local models lose focus in oversized contexts; Compact filters tracking tables earlier and omits generic craft notes. |
| **Target Chapter Length** | `bible/story-core.md` frontmatter | Set `chapter_length: 2500-3500` (adjust as needed) | Chapter planning automatically scales the plot-point budget and matches an appropriate chapter-structure beat sheet. |
| **Plot Points per Call** | Settings → Writing Quality (or Pipeline / Turbo modal) | Set to **`2`** if drafts run short; keep **`0` (whole chapter)** for long-output cloud models | Many local models wrap up early around 1,300–1,800 chars in one pass; writing 2 plot points per call and stitching them reaches target length reliably (candidate drafts only). |
| **Style Auto-Rewrite** | Settings → Writing Quality | General writing: **On**; **Also rewrite in chunked mode**: **Off (default)** | Rewriting a chunked draft in one pass often shrinks it; even when enabled, a built-in **80% length guard** rejects shrunken rewrites and keeps the original draft. |
| **Pipeline Profile** | Auto-Pipeline launch dialog | **Full** for cloud flagship chapters; **Fast** for local models; **Turbo** for batch drafting | Fast skips pre-reconcile, goal check, and style rewrite (3–4 LLM calls); Turbo writes candidate drafts continuously without reviewing or modifying `manuscript/`. |
| **Per-Step Providers** | Settings → Writing & Pipeline → Per-step providers | Best prose model for draft/revise; stable structured model for **Accept & Writeback** | Tracking writeback updates timelines, foreshadowing, and status cards directly; avoid tiny quantized models for this step. |
| **Thread reminder threshold** | Settings → General & Library → Alerts | Chapters without a thread appearance before reminder: **20** (default) | A single threshold, reminder only — it never blocks writing. A thread's "planned payoff" may be left empty and is not treated as overdue. |

### 2. Common Issues & Fixes

| Symptom | Likely Cause | Fix |
|---|---|---|
| **Reconcile / goal check / writeback stuck in a thinking loop** | `llama.cpp` reasoning adapter is still `none`, so thinking is not disabled on the first call | Switch adapter to `llama.cpp / Qwen3` and set Structured to **Off**. |
| **Drafts consistently come out half the target length** | `story-core.md` lacks `chapter_length`, cards have too few plot points, or the model wraps up early in one pass | Add `chapter_length`, re-plan cards, and set "Plot Points per Call" to **`2`** (or `1`). |
| **Word count drops sharply after a style rewrite** | Single-pass rewrite compressed a chunked draft | Leave "Also rewrite in chunked mode" unchecked; the 80% length guard also protects against shrinkage. |
| **Outline/settings written, but "Next step" does not advance** | Files are still `status: draft` (not approved), settings remain drafts in `bible/drafts/`, or legacy files are below word thresholds | Check each file's `status` (`approved` / `locked` once approved); press "Promote drafts" in Settings; progress lives in `.studio/setup-progress.json` and only moves forward. Only old files without a status use word thresholds (story core ≥ 120 chars, book outline ≥ 500, vol-01 ≥ 120, ≥ 3 characters and ≥ 1 faction/world). |
| **A chapter card stays draft / how to approve it** | The program always forces generated or revised cards to `status: draft` | Press "Approve cards" on the card (batch approval is supported); once the chapter is accepted and written, the program marks it `written`. |
| **Button does nothing or "claude command not found"** | Claude Code executable path is not set | Run `where claude` (Windows) or `which claude` (macOS/Linux) and paste the path into Settings. |
| **"No permission to write this file"** | Library is inside a OneDrive / anti-virus locked folder, or venv permissions | Move the library outside cloud-synced folders, or launch from an external venv (`NS_VENV` + `start.bat`). |
| **Output gets truncated** | Output hit the "Max output (tokens)" cap (reasoning tokens count toward output) | Raise "Max output" (e.g. 8192–16000); truncated text is saved as a recovery draft. |
| **Log says "context over the limit, skipping: writing craft"** | Context approached the model window, so low-priority references were trimmed | **Not an error**; switch Context Mode to Compact or raise Context Length if seen often. |
| **Task appears stalled** | Slow local inference or unresponsive remote API | Stops automatically after 10 min idle or 30 min total; fix the connection and resume from that step. |
| **Page errors after upgrading** | Browser cached stale frontend scripts | Restart the backend and hard-reload (`Ctrl+Shift+R` / `Cmd+Shift+R`). |

"Report a problem" at the bottom of the left sidebar opens an issue.

## Learn more

### Developers and contributors

Installation details are in **[Install and settings](docs/安裝與設定.md)**; feature details, the differences between runners, how it works, the project layout and contributor tools moved to **[Developers and feature details](docs/開發者.md)**. Design notes live in `docs/`: [continuation contract](docs/續寫合約.md), [drift detection](docs/漂移偵測.md), [style loop](docs/文風閉環.md), [retrieval memory](docs/檢索式記憶.md), [autopilot](docs/自動駕駛.md), [regression tests](docs/回歸測試.md), [multilingual workflow](docs/i18n-workflow.md). Changes are listed in the [CHANGELOG](CHANGELOG.md).

Released under the [MIT licence](LICENSE). Third-party packages and design references are listed in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES.md) and on the "About" page.
