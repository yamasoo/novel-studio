/* 小說翻譯模組（整合自 novel-studio-transfer）：
 * 頁面：
 *   #/translate              翻譯書架（網格封面 / 列表清單、匯入 TXT/EPUB、換封面、匯出）
 *   #/translate/read/:id     Novelia 風格雙語對照閱讀器（四模式、Shift 連續勾選重翻、重新分章）
 *   #/translate/terms/:id    高頻專有名詞統計、AI 翻譯名、Novelia JSON 互轉、依術語重翻
 *   #/b/:book/translate      寫作書聯動頁（唯讀增量同步 manuscript/ 與 bible/glossary.md 至翻譯書架）
 * 並匯出 window.renderNtransSettings(host) 供設定頁「翻譯與本機模型」分頁掛載。
 */
(function () {
  "use strict";

  const { h, toast, fail, modal, confirm: feConfirm } = FE;
  const API = "/api/ntrans";

  const DIR_LABELS = {
    "ja->zh-TW": "日 → 繁中",
    "ja->zh-CN": "日 → 簡中",
    "zh->ja": "中 → 日",
    "en->zh-TW": "英 → 繁中",
    "en->zh-CN": "英 → 簡中",
    "zh->en": "中 → 英",
  };

  const aiTermsCache = {};
  const prefs = loadPrefs();

  function loadPrefs() {
    try {
      return Object.assign(
        { mode: "interleaved", fontSize: 18, lineHeight: 1.9, tocOpen: true, shelfView: "grid" },
        FE.store.get("ntrans.prefs", {})
      );
    } catch (_) {
      return { mode: "interleaved", fontSize: 18, lineHeight: 1.9, tocOpen: true, shelfView: "grid" };
    }
  }

  function savePrefs() {
    try {
      FE.store.set("ntrans.prefs", prefs);
    } catch (_) {}
  }

  /* ── 翻譯模組專屬背景任務狀態條（獨立於寫作任務 ns_jobs） ── */
  let jobTimer = null;
  let lastRunningIds = new Set();
  const jobHosts = new Set();

  function renderJobBanner(jobs) {
    const running = (jobs || []).find((j) => j.status === "running" || j.status === "queued");
    for (const host of Array.from(jobHosts)) {
      if (!host.isConnected) {
        jobHosts.delete(host);
        continue;
      }
      if (!running) {
        host.replaceChildren();
        continue;
      }
      const prog = running.progress ? ` (${running.progress.done}/${running.progress.total})` : "";
      host.replaceChildren(
        h("div", { class: "card row", style: "margin-bottom:12px;background:var(--accent-soft);border-color:var(--accent)" },
          h("span", { class: "grow" }, `${running.note || running.title}${prog}`),
          h("button", {
            class: "btn btn-sm",
            type: "button",
            onclick: async () => {
              await FE.api(`${API}/jobs/${encodeURIComponent(running.id)}/stop`, { method: "POST", body: {} });
              toast("已送出停止指令", "info");
            },
          }, "停止")
        )
      );
    }
  }

  async function pollNtransJobs() {
    try {
      const data = await FE.api(`${API}/jobs`);
      const list = data.jobs || [];
      renderJobBanner(list);
      const nowRunning = new Set(list.filter((j) => j.status === "running" || j.status === "queued").map((j) => j.id));
      let finished = false;
      for (const oldId of lastRunningIds) {
        if (!nowRunning.has(oldId)) {
          finished = true;
          const doneJob = list.find((j) => j.id === oldId);
          if (doneJob && doneJob.status === "error") toast(`翻譯任務失敗：${doneJob.error || doneJob.note || ""}`, "err");
          else if (doneJob && doneJob.status === "done") {
            if (doneJob.kind === "terms" && doneJob.result && doneJob.result.book_id) {
              aiTermsCache[doneJob.result.book_id] = doneJob.result.terms || [];
            }
            toast(doneJob.note || "任務完成", "ok");
          }
        }
      }
      lastRunningIds = nowRunning;
      if (finished) FE.route();
      if (nowRunning.size > 0 && !jobTimer) {
        jobTimer = setInterval(pollNtransJobs, 1800);
      } else if (nowRunning.size === 0 && jobTimer) {
        clearInterval(jobTimer);
        jobTimer = null;
      }
    } catch (_) {}
  }

  function makeJobHost() {
    const el = h("div", { class: "nt-job-host" });
    jobHosts.add(el);
    pollNtransJobs();
    return el;
  }

  /* ── 共用彈窗（匯出 / 匯入 TXT・EPUB / 重新分章） ── */

  function openExportModal(book) {
    const dl = (fmt, mode) => {
      const a = h("a", { href: `${API}/books/${encodeURIComponent(book.id)}/export?fmt=${fmt}&mode=${mode}`, download: "" });
      document.body.appendChild(a);
      a.click();
      a.remove();
    };
    modal({
      title: `匯出《${book.title_trans || book.title}》`,
      body: h("div", { class: "nt-export-grid" },
        h("div", { class: "nt-export-card" },
          h("strong", "雙語對照 EPUB 3"),
          h("div", { class: "nt-muted" }, "原文＋譯文上下交錯，含封面與目錄。"),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => dl("epub", "bilingual") }, "下載雙語 EPUB")
        ),
        h("div", { class: "nt-export-card" },
          h("strong", "純譯文 EPUB 3"),
          h("div", { class: "nt-muted" }, "僅保留翻譯正文（未翻段落保留原文）。"),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => dl("epub", "mono") }, "下載純譯文 EPUB")
        ),
        h("div", { class: "nt-export-card" },
          h("strong", "雙語對照 TXT"),
          h("div", { class: "nt-muted" }, "UTF-8 純文字雙語逐段對照。"),
          h("button", { class: "btn", type: "button", onclick: () => dl("txt", "bilingual") }, "下載雙語 TXT")
        ),
        h("div", { class: "nt-export-card" },
          h("strong", "純譯文 TXT"),
          h("div", { class: "nt-muted" }, "乾淨的單語譯文純文字檔。"),
          h("button", { class: "btn", type: "button", onclick: () => dl("txt", "mono") }, "下載純譯文 TXT")
        )
      ),
    });
  }

  function openImportModal() {
    let selectedFile = null;
    let title = "";
    let author = "";
    let direction = "";
    let customRegex = "";
    let busy = false;
    const previewBox = h("div");

    modal({
      title: "匯入本地小說（TXT / EPUB）",
      body: h("div", null,
        h("label", { class: "f" }, h("span", "選擇檔案（.txt / .md / .epub）"),
          h("input", { type: "file", accept: ".txt,.md,.epub", onchange: (e) => { selectedFile = e.target.files[0] || null; previewBox.replaceChildren(); } })
        ),
        h("div", { class: "grid g2" },
          h("label", { class: "f" }, h("span", "自訂書名（留空自動讀取）"), h("input", { oninput: (e) => { title = e.target.value; } })),
          h("label", { class: "f" }, h("span", "作者（選填）"), h("input", { oninput: (e) => { author = e.target.value; } }))
        ),
        h("label", { class: "f" }, h("span", "翻譯方向"),
          h("select", { onchange: (e) => { direction = e.target.value; } },
            h("option", { value: "" }, "自動偵測語言"),
            ...Object.entries(DIR_LABELS).map(([k, lbl]) => h("option", { value: k }, lbl))
          )
        ),
        h("div", { class: "row", style: "align-items:flex-end" },
          h("label", { class: "f grow" }, h("span", "TXT 自訂切章正則（留空用內建智慧規則）"),
            h("input", { placeholder: "內建支援：第X章/話、Chapter、# 標題、■ 符號標題", oninput: (e) => { customRegex = e.target.value; } })
          ),
          h("button", {
            class: "btn btn-sm",
            type: "button",
            onclick: async () => {
              if (!selectedFile) return toast("請先選擇 TXT 檔案", "err");
              try {
                const p = await FE.api(`${API}/books/preview-txt`, { method: "POST", query: { custom_regex: customRegex }, body: selectedFile });
                previewBox.replaceChildren(
                  h("div", { class: "nt-muted", style: "margin:6px 0" }, `偵測語言 ${p.detected_lang}，共切出 ${p.total_chapters} 章`),
                  h("div", { class: "nt-preview-list" }, ...(p.chapters || []).slice(0, 20).map((c) => h("div", `${c.index}. ${c.title}（${c.para_count} 段）`)))
                );
              } catch (err) {
                fail(err);
              }
            },
          }, "預覽分章")
        ),
        previewBox
      ),
      foot: (close) => [
        h("button", { class: "btn", type: "button", onclick: () => close(false) }, "取消"),
        h("button", {
          class: "btn btn-primary",
          type: "button",
          onclick: async () => {
            if (busy) return;
            if (!selectedFile) return toast("請先選擇檔案", "err");
            busy = true;
            try {
              const res = await FE.api(`${API}/books/import-file`, {
                method: "POST",
                query: { title, author, direction, custom_regex: customRegex },
                headers: { "X-Filename": encodeURIComponent(selectedFile.name) },
                body: selectedFile,
              });
              close(true);
              toast(`已匯入《${res.book.title}》（共 ${res.book.chapters.length} 章）`, "ok");
              FE.go(`#/translate/read/${encodeURIComponent(res.book.id)}`);
            } catch (err) {
              busy = false;
              fail(err);
            }
          },
        }, "開始匯入"),
      ],
    });
  }

  function openResplitModal(book, onDone) {
    let customRegex = "";
    let chunkChars = 3500;
    modal({
      title: `重新分章 — ${book.title}`,
      body: h("div", null,
        h("p", { class: "nt-muted", style: "margin-top:0" }, "會重新切分章節並以原文比對保留已完成的段落譯文。"),
        h("label", { class: "f" }, h("span", "自訂切章正則（留空用內建智慧規則）"), h("input", { oninput: (e) => { customRegex = e.target.value; } })),
        h("label", { class: "f" }, h("span", "無標題分節字數"), h("input", { type: "number", value: "3500", style: "width:140px", oninput: (e) => { chunkChars = Number(e.target.value) || 3500; } }))
      ),
      foot: (close) => [
        h("button", { class: "btn", type: "button", onclick: () => close(false) }, "取消"),
        h("button", {
          class: "btn btn-primary",
          type: "button",
          onclick: async () => {
            try {
              const res = await FE.api(`${API}/books/${encodeURIComponent(book.id)}/resplit`, {
                method: "POST",
                body: { custom_regex: customRegex, chunk_chars: chunkChars },
              });
              close(true);
              toast(`已重新分章（共 ${res.book.chapters.length} 章）`, "ok");
              if (onDone) onDone(res.book);
            } catch (err) {
              fail(err);
            }
          },
        }, "開始重新分章"),
      ],
    });
  }

  async function startTranslate(bookId, { chapterIds = null, force = false } = {}) {
    try {
      await FE.api(`${API}/books/${encodeURIComponent(bookId)}/translate`, {
        method: "POST",
        body: { chapter_ids: chapterIds, force },
      });
      toast("已啟動翻譯任務", "info");
      pollNtransJobs();
    } catch (err) {
      fail(err);
    }
  }

  async function openSyncFromShelfModal() {
    let nsBooks = S.books || [];
    try {
      const r = await FE.api("/api/books");
      if (r && Array.isArray(r.books)) { nsBooks = r.books; S.books = r.books; }
    } catch (e) { /* ignore */ }
    if (!nsBooks.length) {
      toast("創作書架目前還沒有書籍", "err");
      return;
    }
    let selectedId = nsBooks[0].id;
    const defaultDirFor = (b) => {
      const lg = String((b && b.lang) || "").toLowerCase();
      if (lg === "ja") return "ja->zh-TW";
      if (lg === "en") return "en->zh-TW";
      return "zh->en";
    };
    let direction = defaultDirFor(nsBooks[0]);
    const dirSel = h("select", { value: direction, onchange: (e) => { direction = e.target.value; } },
      ...Object.entries(DIR_LABELS).map(([k, lbl]) => h("option", { value: k }, lbl)));
    const bookSel = h("select", {
      value: selectedId,
      onchange: (e) => {
        selectedId = e.target.value;
        const b = nsBooks.find((x) => x.id === selectedId);
        direction = defaultDirFor(b);
        dirSel.value = direction;
      },
    }, ...nsBooks.map((b) => h("option", { value: b.id },
      `${b.name || b.id}${b.written ? `（已寫 ${b.written} 章）` : ""}`)));
    FE.modal({
      title: "從創作書架匯入（唯讀同步）",
      body: h("div", null,
        h("p", { class: "nt-muted", style: "margin-top:0" },
          "會以唯讀方式讀取所選書籍的已定稿正文（manuscript/*.md）、封面與名詞表，存於獨立的 _translations/ 資料夾，絕不改動原書稿件；重複同步會保留既有譯文。"),
        h("label", { class: "f" }, h("span", "選擇創作書架的書籍"), bookSel),
        h("label", { class: "f" }, h("span", "目標翻譯方向"), dirSel)
      ),
      foot: (close) => [
        h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
        h("button", {
          class: "btn btn-primary",
          type: "button",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            btn.textContent = "同步中…";
            try {
              const res = await FE.api(`${API}/books/sync-from-ns/${encodeURIComponent(selectedId)}`, {
                method: "POST",
                body: { direction },
              });
              close();
              toast(`已同步《${res.book.title}》（共 ${res.book.chapters.length} 章）`, "ok");
              FE.go(`#/translate/read/${encodeURIComponent(res.book.id)}`);
            } catch (err) {
              btn.disabled = false;
              btn.textContent = "開始同步匯入";
              fail(err);
            }
          },
        }, "開始同步匯入"),
      ],
    });
  }

  /* ──────────────── 1. 翻譯書架 (#/translate) ──────────────── */

  nsPage("translate", "translate", { clearBook: true }, async (ctx) => {
    const [bData, lStat] = await Promise.all([
      FE.api(`${API}/books`, { signal: ctx.signal }),
      FE.api(`${API}/llama/status`, { signal: ctx.signal }).catch(() => ({ ready: false })),
    ]);
    const books = bData.books || [];
    const jobHost = makeJobHost();

    const uploadCover = (book) => {
      const inp = h("input", {
        type: "file",
        accept: ".jpg,.jpeg,.png,.webp,.gif",
        onchange: async (e) => {
          const f = e.target.files[0];
          if (!f) return;
          try {
            await FE.api(`${API}/books/${encodeURIComponent(book.id)}/cover`, {
              method: "POST",
              headers: { "X-Filename": encodeURIComponent(f.name) },
              body: f,
            });
            toast(`已更新《${book.title}》封面`, "ok");
            FE.route();
          } catch (err) {
            fail(err);
          }
        },
      });
      inp.click();
    };

    const makeDirSelect = (book) => h("select", {
      class: "nt-dir-select",
      value: book.direction,
      onchange: async (e) => {
        try {
          await FE.api(`${API}/books/${encodeURIComponent(book.id)}`, { method: "PATCH", body: { direction: e.target.value } });
          toast(`已切換翻譯方向：${DIR_LABELS[e.target.value] || e.target.value}`, "ok");
          FE.route();
        } catch (err) {
          fail(err);
        }
      },
    }, ...Object.entries(DIR_LABELS).map(([k, lbl]) => h("option", { value: k }, lbl)));

    const coverUrl = (book) => `${API}/books/${encodeURIComponent(book.id)}/cover?v=${encodeURIComponent(book.updated_at || "")}`;

    const renderCard = (book) => {
      const total = book.total_chapters || 0;
      const done = book.translated_chapters || 0;
      const pct = total ? Math.round((done / total) * 100) : 0;
      const dirLabel = DIR_LABELS[book.direction] || book.direction;
      const coverEl = book.cover_file
        ? h("img", { class: "nt-cover", src: coverUrl(book), alt: book.title, title: "點擊更換封面", onclick: () => uploadCover(book) })
        : h("div", { class: "nt-cover", title: "點擊上傳封面", onclick: () => uploadCover(book) }, dirLabel);
      return h("article", { class: "nt-card" },
        h("div", { class: "nt-card-top" },
          coverEl,
          h("div", { class: "nt-card-info" },
            h("div", { class: "nt-card-title" }, book.title_trans || book.title),
            book.title_trans && book.title_trans !== book.title ? h("div", { class: "nt-card-sub" }, book.title) : null,
            book.author ? h("div", { class: "nt-card-sub" }, `作者：${book.author}`) : null,
            h("div", { class: "row nt-tight", style: "margin-top:4px" }, makeDirSelect(book), h("span", { class: "chip" }, (book.source_type || "txt").toUpperCase()))
          )
        ),
        h("div", { class: "nt-prog-wrap" },
          h("div", { class: "nt-prog-meta" }, h("span", `翻譯進度：${done} / ${total} 章`), h("span", `${pct}%`)),
          h("div", { class: "nt-prog-bar" }, h("div", { class: "nt-prog-fill", style: { width: `${pct}%` } }))
        ),
        h("div", { class: "nt-card-actions" },
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => FE.go(`#/translate/read/${encodeURIComponent(book.id)}`) }, "閱讀"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/terms/${encodeURIComponent(book.id)}`) }, "術語"),
          book.ns_book_id
            ? h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/bible/${encodeURIComponent(book.id)}`) }, "設定集")
            : null,
          h("button", { class: "btn btn-sm", type: "button", onclick: () => startTranslate(book.id, { force: false }) }, done < total ? "一鍵翻譯" : "已翻完"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => openExportModal(book) }, "匯出"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => uploadCover(book) }, "換封面"),
          h("button", {
            class: "btn btn-sm",
            type: "button",
            style: "margin-left:auto;color:var(--err)",
            onclick: async () => {
              if (!await feConfirm(`確定從翻譯書架刪除《${book.title}》？`, { danger: true, ok: "刪除" })) return;
              await FE.api(`${API}/books/${encodeURIComponent(book.id)}`, { method: "DELETE" });
              toast("已刪除", "ok");
              FE.route();
            },
          }, "刪除")
        )
      );
    };

    const renderListRow = (book) => {
      const total = book.total_chapters || 0;
      const done = book.translated_chapters || 0;
      const pct = total ? Math.round((done / total) * 100) : 0;
      const thumbEl = book.cover_file
        ? h("img", { class: "nt-list-thumb", src: coverUrl(book), alt: book.title, onclick: () => uploadCover(book) })
        : h("div", { class: "nt-list-thumb", onclick: () => uploadCover(book) }, (book.source_type || "TXT").toUpperCase());
      return h("div", { class: "nt-list-row" },
        thumbEl,
        h("div", { class: "nt-list-main" },
          h("div", { class: "nt-card-title", style: "-webkit-line-clamp:1" }, book.title_trans || book.title),
          h("div", { class: "nt-card-sub" }, [book.author ? `作者：${book.author}` : "", DIR_LABELS[book.direction] || book.direction].filter(Boolean).join(" · "))
        ),
        makeDirSelect(book),
        h("div", { class: "nt-list-prog" },
          h("div", { class: "nt-prog-meta" }, h("span", `${done}/${total} 章`), h("span", `${pct}%`)),
          h("div", { class: "nt-prog-bar" }, h("div", { class: "nt-prog-fill", style: { width: `${pct}%` } }))
        ),
        h("div", { class: "row nt-tight" },
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => FE.go(`#/translate/read/${encodeURIComponent(book.id)}`) }, "閱讀"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/terms/${encodeURIComponent(book.id)}`) }, "術語"),
          book.ns_book_id
            ? h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/bible/${encodeURIComponent(book.id)}`) }, "設定集")
            : null,
          h("button", { class: "btn btn-sm", type: "button", onclick: () => startTranslate(book.id, { force: false }) }, done < total ? "翻譯" : "已翻完"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => openExportModal(book) }, "匯出")
        )
      );
    };

    function draw() {
      const viewMode = prefs.shelfView === "list" ? "list" : "grid";
      ctx.view(
        h("div", { class: "nt-page" },
          h("div", { class: "nt-page-head" },
            h("div", null,
              h("h1", `翻譯工具箱（${books.length}）`),
              h("div", { class: "nt-muted" },
                lStat.ready ? `本機 llama.cpp 執行中：${lStat.loaded_model || "已連線"}` : "本機 llama.cpp 未啟動（可至設定 → 本機引擎與模型庫）"
              )
            ),
            h("div", { class: "row nt-tight" },
              h("div", { class: "nt-seg" },
                h("button", { type: "button", class: viewMode === "grid" ? "active" : "", onclick: () => { prefs.shelfView = "grid"; savePrefs(); draw(); } }, "網格（封面）"),
                h("button", { type: "button", class: viewMode === "list" ? "active" : "", onclick: () => { prefs.shelfView = "list"; savePrefs(); draw(); } }, "列表（清單）")
              ),
              h("button", { class: "btn btn-primary", type: "button", onclick: openImportModal }, "＋ 匯入 TXT / EPUB"),
              h("button", { class: "btn", type: "button", onclick: openSyncFromShelfModal }, "＋ 從創作書架匯入"),
              h("button", { class: "btn", type: "button", onclick: () => { FE.store.set("settings.tab", "translate"); FE.go("#/settings"); } }, "翻譯設定")
            )
          ),
          jobHost,
          books.length === 0
            ? h("div", { class: "nt-empty" },
                h("p", "翻譯工具箱還是空的。可匯入本地 TXT / EPUB，或直接從創作書架唯讀同步過來。"),
                h("div", { class: "row nt-tight", style: "justify-content:center" },
                  h("button", { class: "btn btn-primary", type: "button", onclick: openImportModal }, "＋ 匯入本地小說"),
                  h("button", { class: "btn", type: "button", onclick: openSyncFromShelfModal }, "＋ 從創作書架匯入")
                )
              )
            : (viewMode === "list"
                ? h("div", { class: "nt-list" }, ...books.map(renderListRow))
                : h("div", { class: "nt-grid" }, ...books.map(renderCard)))
        )
      );
    }
    draw();
  });

  /* ──────────────── 2. 寫作書聯動頁 (#/b/:book/translate) ──────────────── */

  nsPage("b/:book/translate", "book_translate", { book: true }, async (ctx) => {
    const nsBookId = ctx.params.book;
    const bookInfo = (S.books || []).find((x) => x.id === nsBookId) || { name: nsBookId };
    let direction = "zh->en";
    let busy = false;

    function draw() {
      ctx.view(
        h("div", { class: "nt-page", style: "max-width:740px" },
          h("div", { class: "nt-page-head" }, h("h1", "翻譯本書")),
          h("div", { class: "nt-section" },
            h("h2", `同步《${bookInfo.name || nsBookId}》到翻譯書架`),
            h("p", { class: "nt-muted" },
              "會以唯讀方式讀取本書已定稿正文（manuscript/*.md）、封面圖與名詞表（bible/glossary.md），同步到獨立的翻譯書架。完全不會改動你的寫作稿件；若之後新增章節，再次點擊同步會自動保留既有譯文，只補翻新章節。"
            ),
            h("label", { class: "f", style: "max-width:260px" }, h("span", "目標翻譯方向"),
              h("select", { value: direction, onchange: (e) => { direction = e.target.value; } },
                ...Object.entries(DIR_LABELS).map(([k, lbl]) => h("option", { value: k }, lbl))
              )
            ),
            h("div", { class: "row nt-tight", style: "margin-top:14px" },
              h("button", {
                class: "btn btn-primary",
                type: "button",
                disabled: busy,
                onclick: async () => {
                  busy = true;
                  draw();
                  try {
                    const res = await FE.api(`${API}/books/sync-from-ns/${encodeURIComponent(nsBookId)}`, {
                      method: "POST",
                      body: { direction },
                    });
                    toast(`已同步 ${res.book.chapters.length} 章至翻譯書架`, "ok");
                    FE.go(`#/translate/read/${encodeURIComponent(res.book.id)}`);
                  } catch (err) {
                    busy = false;
                    draw();
                    fail(err);
                  }
                },
              }, busy ? "同步中…" : "同步並開啟雙語閱讀器"),
              h("button", { class: "btn", type: "button", onclick: () => FE.go("#/translate") }, "前往翻譯書架")
            )
          )
        )
      );
    }
    draw();
  });

  /* ──────────────── 3. 雙語對照閱讀器 (#/translate/read/:id) ──────────────── */

  nsPage("translate/read/:id", "translate_read", { clearBook: true }, async (ctx) => {
    const bookId = decodeURIComponent(ctx.params.id || "");
    const bRes = await FE.api(`${API}/books/${encodeURIComponent(bookId)}`, { signal: ctx.signal });
    let book = bRes.book;
    const chapters = book.chapters || [];
    let currentCid = ctx.query.ch || (book.read_progress && book.read_progress.chapter_id) || (chapters[0] && chapters[0].id) || "";
    let chapter = currentCid
      ? (await FE.api(`${API}/books/${encodeURIComponent(bookId)}/chapters/${encodeURIComponent(currentCid)}`, { signal: ctx.signal })).chapter
      : null;
    let editingParaId = null;
    const selectedParas = new Set();
    let lastClickedIdx = null;
    let rowMap = new Map();
    let selToolbarHost = null;
    const jobHost = makeJobHost();

    function syncSelectionUI() {
      for (const [pid, refs] of rowMap.entries()) {
        const sel = selectedParas.has(pid);
        refs.check.checked = sel;
        refs.row.classList.toggle("selected", sel);
      }
      if (!selToolbarHost) return;
      if (chapter && selectedParas.size > 0) {
        selToolbarHost.replaceChildren(
          h("button", {
            class: "btn btn-primary btn-sm",
            type: "button",
            onclick: async () => {
              const ids = Array.from(selectedParas);
              await FE.api(`${API}/books/${encodeURIComponent(book.id)}/chapters/${encodeURIComponent(chapter.id)}/retranslate-paragraphs`, {
                method: "POST",
                body: { para_ids: ids },
              });
              toast(`已啟動重翻 ${ids.length} 段`, "info");
              selectedParas.clear();
              lastClickedIdx = null;
              syncSelectionUI();
              pollNtransJobs();
            },
          }, `重翻已選（${selectedParas.size} 段）`),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => { selectedParas.clear(); lastClickedIdx = null; syncSelectionUI(); } }, "清除勾選")
        );
      } else {
        selToolbarHost.replaceChildren();
      }
    }

    async function switchChapter(cid) {
      currentCid = cid;
      editingParaId = null;
      selectedParas.clear();
      lastClickedIdx = null;
      chapter = (await FE.api(`${API}/books/${encodeURIComponent(bookId)}/chapters/${encodeURIComponent(cid)}`)).chapter;
      FE.api(`${API}/books/${encodeURIComponent(bookId)}/progress`, { method: "POST", body: { chapter_id: cid, scroll_ratio: 0 } }).catch(() => {});
      draw();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    function draw() {
      const curIdx = chapter ? chapters.findIndex((c) => c.id === chapter.id) : -1;
      const prevCh = curIdx > 0 ? chapters[curIdx - 1] : null;
      const nextCh = curIdx >= 0 && curIdx < chapters.length - 1 ? chapters[curIdx + 1] : null;
      const showSrc = prefs.mode !== "mono";
      const showDst = prefs.mode !== "orig";
      rowMap = new Map();
      const parasList = (chapter && chapter.paragraphs) || [];
      selToolbarHost = h("span", { class: "row nt-tight" });

      const articleEl = chapter
        ? h("article", { class: ["nt-article", `mode-${prefs.mode}`], style: { fontSize: `${prefs.fontSize}px`, lineHeight: String(prefs.lineHeight) } },
            jobHost,
            h("h1", { class: "nt-ch-title" }, chapter.title_trans || chapter.title),
            chapter.title_trans && chapter.title_trans !== chapter.title ? h("p", { class: "nt-ch-sub" }, chapter.title) : null,
            ...parasList.map((p, idx) => {
              const isEditing = editingParaId === p.id;
              let draftVal = p.dst || "";
              const dstEl = isEditing
                ? h("div", null,
                    h("textarea", { class: "nt-inline-editor", value: draftVal, oninput: (e) => { draftVal = e.target.value; } }),
                    h("div", { class: "row nt-tight", style: "margin-top:6px" },
                      h("button", {
                        class: "btn btn-primary btn-sm",
                        type: "button",
                        onclick: async () => {
                          chapter = (await FE.api(`${API}/books/${encodeURIComponent(book.id)}/chapters/${encodeURIComponent(chapter.id)}/paragraphs/${p.id}`, {
                            method: "PATCH", body: { dst: draftVal },
                          })).chapter;
                          editingParaId = null;
                          toast("段落已儲存", "ok");
                          draw();
                        },
                      }, "儲存"),
                      h("button", { class: "btn btn-sm", type: "button", onclick: () => { editingParaId = null; draw(); } }, "取消")
                    )
                  )
                : h("p", {
                    class: ["nt-para-dst", p.dst ? "" : "nt-para-untrans"],
                    onclick: () => { editingParaId = p.id; draw(); },
                  },
                    p.dst || (showSrc ? "（尚未翻譯，點擊「翻譯本章」或點擊此處手修）" : p.src),
                    p.edited ? h("span", { class: "nt-edited-badge" }, "已手修") : null
                  );
              const isSel = selectedParas.has(p.id);
              const checkEl = h("input", {
                type: "checkbox",
                class: "nt-para-check",
                checked: isSel,
                title: "勾選重翻（支援 Shift 連續範圍勾選）",
                onclick: (e) => {
                  const want = e.target.checked;
                  if (e.shiftKey && lastClickedIdx !== null) {
                    for (let k = Math.min(lastClickedIdx, idx); k <= Math.max(lastClickedIdx, idx); k++) {
                      if (want) selectedParas.add(parasList[k].id);
                      else selectedParas.delete(parasList[k].id);
                    }
                  } else {
                    if (want) selectedParas.add(p.id);
                    else selectedParas.delete(p.id);
                  }
                  lastClickedIdx = idx;
                  syncSelectionUI();
                },
              });
              const rowEl = h("div", { class: ["nt-para-row", isSel ? "selected" : ""] },
                checkEl,
                showSrc ? h("p", { class: prefs.mode === "orig" ? "nt-para-dst" : "nt-para-src" }, p.src) : null,
                showDst ? dstEl : null
              );
              rowMap.set(p.id, { row: rowEl, check: checkEl });
              return rowEl;
            }),
            h("div", { class: "nt-nav-bottom" },
              prevCh ? h("button", { class: "btn", type: "button", onclick: () => switchChapter(prevCh.id) }, `← 上一章：${prevCh.title_trans || prevCh.title}`) : h("span"),
              nextCh ? h("button", { class: "btn btn-primary", type: "button", onclick: () => switchChapter(nextCh.id) }, `下一章：${nextCh.title_trans || nextCh.title} →`) : h("span")
            )
          )
        : h("div", { class: "nt-article nt-muted" }, "請從左側目錄選擇章節。");

      ctx.view(
        h("div", { class: "nt-reader-wrap" },
          h("aside", { class: ["nt-toc", prefs.tocOpen ? "" : "hidden"] },
            h("div", { class: "nt-toc-head" },
              h("span", `目錄（${chapters.length} 章）`),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => { prefs.tocOpen = false; savePrefs(); draw(); } }, "收合")
            ),
            ...chapters.map((item) =>
              h("div", { class: ["nt-toc-item", chapter && chapter.id === item.id ? "active" : ""], onclick: () => switchChapter(item.id) },
                h("span", { class: ["nt-dot", item.translated ? "done" : ""] }),
                h("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, item.title_trans || item.title)
              )
            )
          ),
          h("section", { class: "nt-reader-pane" },
            h("div", { class: "nt-reader-bar" },
              h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go("#/translate") }, "← 翻譯書架"),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => { prefs.tocOpen = !prefs.tocOpen; savePrefs(); draw(); } }, "目錄"),
              h("select", {
                class: "nt-dir-select",
                value: book.direction,
                onchange: async (e) => {
                  book = (await FE.api(`${API}/books/${encodeURIComponent(book.id)}`, { method: "PATCH", body: { direction: e.target.value } })).book;
                  toast(`已切換翻譯方向：${DIR_LABELS[book.direction] || book.direction}`, "ok");
                },
              }, ...Object.entries(DIR_LABELS).map(([k, lbl]) => h("option", { value: k }, lbl))),
              h("div", { class: "nt-seg" },
                ...[["orig", "純原文"], ["mono", "純譯文"], ["interleaved", "雙語交錯"], ["side", "左右對照"]].map(([m, lbl]) =>
                  h("button", { type: "button", class: prefs.mode === m ? "active" : "", onclick: () => { prefs.mode = m; savePrefs(); draw(); } }, lbl)
                )
              ),
              chapter ? h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => startTranslate(book.id, { chapterIds: [chapter.id], force: false }) }, "翻譯本章") : null,
              chapter ? h("button", { class: "btn btn-sm", type: "button", onclick: () => startTranslate(book.id, { chapterIds: [chapter.id], force: true }) }, "重翻本章") : null,
              chapter
                ? h("button", {
                    class: "btn btn-sm",
                    type: "button",
                    onclick: () => {
                      selectedParas.clear();
                      for (const p of chapter.paragraphs || []) {
                        const s = (p.src || "").trim(), d = (p.dst || "").trim();
                        if (!d || (s.length >= 6 && d === s)) selectedParas.add(p.id);
                      }
                      if (!selectedParas.size) toast("本章沒有漏翻或原樣照抄段落", "info");
                      syncSelectionUI();
                    },
                  }, "全選未翻")
                : null,
              selToolbarHost,
              h("button", { class: "btn btn-sm", type: "button", onclick: () => startTranslate(book.id, { force: false }) }, "整本續翻"),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => openResplitModal(book, () => FE.route()) }, "重新分章"),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/terms/${encodeURIComponent(book.id)}`) }, "術語與專名"),
              book.ns_book_id
                ? h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/bible/${encodeURIComponent(book.id)}`) }, "設定集")
                : null,
              h("button", { class: "btn btn-sm", type: "button", onclick: () => openExportModal(book) }, "匯出")
            ),
            articleEl
          )
        )
      );
      syncSelectionUI();
    }
    draw();
  });

  /* ──────────────── 4. 術語與高頻專名 (#/translate/terms/:id) ──────────────── */

  nsPage("translate/terms/:id", "translate_terms", { clearBook: true }, async (ctx) => {
    const bookId = decodeURIComponent(ctx.params.id || "");
    const [bRes, gRes, lRes, nsRes] = await Promise.all([
      FE.api(`${API}/books/${encodeURIComponent(bookId)}`, { signal: ctx.signal }),
      FE.api(`${API}/books/${encodeURIComponent(bookId)}/glossary`, { signal: ctx.signal }),
      FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/local?min_count=2&limit=100`, { signal: ctx.signal }),
      FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/from-ns`, { signal: ctx.signal }).catch(() => ({ terms: [] })),
    ]);
    const book = bRes.book;
    let tsv = gRes.tsv || "";
    let entries = gRes.entries || [];
    const mapRow = (t) => ({ src: t.src, count: t.count, kind: t.kind, dst: t.existing_dst || "", note: t.existing_note || t.kind || "", inGlossary: !!t.existing_dst });
    let bibleRows = (nsRes.terms || []).map(mapRow);
    let localRows = (lRes.terms || []).map(mapRow);
    let aiRows = (aiTermsCache[bookId] || []).map((t) => ({ src: t.src, count: t.count, kind: t.kind, dst: t.dst || "", note: t.note || "", inGlossary: !!t.existing_dst }));
    let mode = aiTermsCache[bookId] ? "ai" : (bibleRows.length ? "bible" : "local");
    let minCount = 2;
    let aiChapters = 5;
    let busyTrans = false;
    const jobHost = makeJobHost();

    async function reloadLocal() {
      const [r, nr] = await Promise.all([
        FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/local?min_count=${minCount}&limit=120`),
        book.ns_book_id ? FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/from-ns`).catch(() => ({ terms: [] })) : Promise.resolve({ terms: [] }),
      ]);
      localRows = (r.terms || []).map(mapRow);
      if (book.ns_book_id) bibleRows = (nr.terms || []).map(mapRow);
      draw();
    }

    async function mergeRows(rows) {
      const map = new Map(entries.map((e) => [e.src, Object.assign({}, e)]));
      let added = 0;
      for (const r of rows) {
        if (!(r.dst || "").trim()) continue;
        map.set(r.src, { src: r.src, dst: r.dst.trim(), note: (r.note || "").trim() });
        added += 1;
      }
      if (!added) return toast("請先填入譯名", "err");
      const res = await FE.api(`${API}/books/${encodeURIComponent(bookId)}/glossary`, { method: "PUT", body: { entries: Array.from(map.values()) } });
      entries = res.entries || [];
      tsv = res.tsv || "";
      toast(`術語表已更新（共 ${entries.length} 條）`, "ok");
      await reloadLocal();
    }

    function draw() {
      const activeRows = mode === "ai" ? aiRows : (mode === "bible" ? bibleRows : localRows);
      ctx.view(
        h("div", { class: "nt-page" },
          h("div", { class: "nt-page-head" },
            h("h1", `術語與專有名詞 — ${book.title_trans || book.title}`),
            h("div", { class: "row nt-tight" },
              book.ns_book_id
                ? h("button", { class: "btn", type: "button", onclick: () => FE.go(`#/translate/bible/${encodeURIComponent(bookId)}`) }, "譯本設定集")
                : null,
              book.ns_book_id
                ? h("button", { class: "btn", type: "button", onclick: () => FE.go(`#/b/${encodeURIComponent(book.ns_book_id)}/bible`) }, "原書設定集")
                : null,
              h("button", { class: "btn", type: "button", onclick: () => FE.go(`#/translate/read/${encodeURIComponent(bookId)}`) }, "← 返回閱讀器")
            )
          ),
          jobHost,
          h("section", { class: "nt-section" },
            h("div", { class: "row nt-tight", style: "justify-content:space-between;margin-bottom:10px;flex-wrap:wrap" },
              h("h2", { style: "margin:0" }, "1. 高頻專有名詞統計與抽詞"),
              h("div", { class: "row nt-tight", style: "flex-wrap:wrap" },
                h("div", { class: "nt-seg" },
                  bibleRows.length
                    ? h("button", { type: "button", class: mode === "bible" ? "active" : "", onclick: () => { mode = "bible"; draw(); } }, `設定集名詞（${bibleRows.length}）`)
                    : null,
                  h("button", { type: "button", class: mode === "local" ? "active" : "", onclick: () => { mode = "local"; draw(); } }, `本地統計（${localRows.length}）`),
                  h("button", { type: "button", class: mode === "ai" ? "active" : "", onclick: () => { mode = "ai"; draw(); } }, `AI 抽詞（${aiRows.length}）`)
                ),
                h("input", { type: "number", value: String(minCount), style: "width:58px", title: "次數下限", oninput: (e) => { minCount = Math.max(1, Number(e.target.value) || 2); } }),
                h("button", { class: "btn btn-sm", type: "button", onclick: () => reloadLocal().catch(fail) }, "重算"),
                h("button", {
                  class: "btn btn-primary btn-sm",
                  type: "button",
                  disabled: busyTrans,
                  onclick: async () => {
                    const targets = activeRows.filter((r) => !(r.dst || "").trim()).slice(0, 50);
                    if (!targets.length) return toast("前 50 筆皆已有譯名", "info");
                    busyTrans = true; draw();
                    try {
                      const res = await FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/translate`, { method: "POST", body: { terms: targets.map((r) => r.src) } });
                      const map = res.translations || {};
                      let n = 0;
                      for (const r of targets) if (map[r.src]) { r.dst = map[r.src]; n++; }
                      toast(`AI 已填入 ${n} 筆譯名`, "ok");
                    } catch (err) { fail(err); } finally { busyTrans = false; draw(); }
                  },
                }, busyTrans ? "AI 翻譯中…" : "AI 翻譯未填譯名（前50筆）"),
                h("input", { type: "number", value: String(aiChapters), style: "width:54px", oninput: (e) => { aiChapters = Math.max(1, Number(e.target.value) || 5); } }),
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: async () => {
                    await FE.api(`${API}/books/${encodeURIComponent(bookId)}/terms/ai`, { method: "POST", body: { max_chapters: aiChapters } });
                    toast("已啟動 AI 抽詞", "info");
                    pollNtransJobs();
                  },
                }, "AI 掃描內文抽詞"),
                h("button", { class: "btn btn-sm", type: "button", onclick: () => mergeRows(activeRows).catch(fail) }, "全部加入術語表")
              )
            ),
            ...activeRows.slice(0, 80).map((r) =>
              h("div", { class: "nt-term-row" },
                h("span", { class: "chip" }, `${r.count} 次`),
                h("span", { class: "nt-muted" }, r.kind),
                h("strong", r.src),
                h("input", { value: r.dst, placeholder: "輸入譯名…", oninput: (e) => { r.dst = e.target.value; } }),
                h("input", { value: r.note, placeholder: "備註", oninput: (e) => { r.note = e.target.value; } }),
                h("button", { class: ["btn btn-sm", r.inGlossary ? "" : "btn-primary"], type: "button", onclick: () => mergeRows([r]).catch(fail) }, r.inGlossary ? "更新" : "加入")
              )
            )
          ),
          h("section", { class: "nt-section" },
            h("div", { class: "row nt-tight", style: "justify-content:space-between;margin-bottom:8px;flex-wrap:wrap" },
              h("h2", { style: "margin:0" }, `2. 本書正式術語表（${entries.length} 條）`),
              h("div", { class: "row nt-tight", style: "flex-wrap:wrap" },
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: () => {
                    const inp = h("input", {
                      type: "file", accept: ".json",
                      onchange: async (e) => {
                        const f = e.target.files[0]; if (!f) return;
                        const res = await FE.api(`${API}/books/${encodeURIComponent(bookId)}/glossary/import-json`, { method: "POST", query: { merge: "true", convert_tw: "true" }, body: f });
                        entries = res.entries || []; tsv = res.tsv || "";
                        toast(`已匯入 ${res.imported} 條術語`, "ok");
                        await reloadLocal();
                      },
                    });
                    inp.click();
                  },
                }, "匯入 JSON（相容 Novelia）"),
                h("a", { class: "btn btn-sm", href: `${API}/books/${encodeURIComponent(bookId)}/glossary/export?fmt=novelia`, download: "" }, "匯出 Novelia JSON"),
                h("a", { class: "btn btn-sm", href: `${API}/books/${encodeURIComponent(bookId)}/glossary/export?fmt=multilang`, download: "" }, "匯出多語 JSON"),
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: async () => {
                    await FE.api(`${API}/books/${encodeURIComponent(bookId)}/retranslate-by-terms`, { method: "POST", body: { only_missing_dst: true } });
                    toast("已啟動術語變動重翻", "info");
                    pollNtransJobs();
                  },
                }, "依術語重翻未套用段落"),
                h("button", {
                  class: "btn btn-primary btn-sm",
                  type: "button",
                  onclick: async () => {
                    const res = await FE.api(`${API}/books/${encodeURIComponent(bookId)}/glossary`, { method: "PUT", body: { tsv } });
                    entries = res.entries || []; tsv = res.tsv || "";
                    toast(`已儲存（${entries.length} 條）`, "ok");
                    draw();
                  },
                }, "儲存術語表")
              )
            ),
            h("textarea", { style: "width:100%;min-height:200px;font-family:ui-monospace,Consolas,monospace", value: tsv, oninput: (e) => { tsv = e.target.value; } })
          )
        )
      );
    }
    draw();
  });

  /* ──────────────── 4b. 譯本設定集雙語閱讀與翻譯 (#/translate/bible/:id) ──────────────── */

  nsPage("translate/bible/:id", "translate_bible", { clearBook: true }, async (ctx) => {
    const bookId = decodeURIComponent(ctx.params.id || "");
    const [bRes, biRes] = await Promise.all([
      FE.api(`${API}/books/${encodeURIComponent(bookId)}`, { signal: ctx.signal }),
      FE.api(`${API}/books/${encodeURIComponent(bookId)}/bible`, { signal: ctx.signal }),
    ]);
    const book = bRes.book;
    let docs = biRes.docs || [];
    let curId = (docs[0] && docs[0].id) || "";
    let curDoc = curId ? (await FE.api(`${API}/books/${encodeURIComponent(bookId)}/bible/${encodeURIComponent(curId)}`, { signal: ctx.signal })).doc : null;
    const jobHost = makeJobHost();

    async function selectDoc(id) {
      curId = id;
      curDoc = (await FE.api(`${API}/books/${encodeURIComponent(bookId)}/bible/${encodeURIComponent(id)}`)).doc;
      draw();
    }

    async function triggerBibleTranslate(opts = {}) {
      try {
        await FE.api(`${API}/books/${encodeURIComponent(bookId)}/bible/translate`, { method: "POST", body: opts });
        toast(opts.doc_id ? "已啟動本篇設定檔翻譯" : "已啟動全部設定集翻譯", "info");
        pollNtransJobs();
      } catch (err) {
        fail(err);
      }
    }

    function draw() {
      const doneCount = docs.filter((d) => d.translated).length;
      const groups = {};
      for (const d of docs) (groups[d.kind || "其他"] = groups[d.kind || "其他"] || []).push(d);
      const kindOrder = ["故事核心", "角色", "勢力", "世界觀", "名詞表"];
      const orderedKinds = [...kindOrder.filter((k) => groups[k]), ...Object.keys(groups).filter((k) => !kindOrder.includes(k))];

      ctx.view(
        h("div", { class: "nt-page" },
          h("div", { class: "nt-page-head" },
            h("div", null,
              h("h1", `設定集 — ${book.title_trans || book.title}`),
              h("div", { class: "nt-muted" }, `已翻譯 ${doneCount} / ${docs.length} 篇（獨立副本，絕不改動原書設定集）`)
            ),
            h("div", { class: "row nt-tight" },
              book.ns_book_id
                ? h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: async () => {
                    try {
                      await FE.api(`${API}/books/sync-from-ns/${encodeURIComponent(book.ns_book_id)}`, { method: "POST", body: { direction: book.direction } });
                      toast("已從原書重新同步最新設定集與封面", "ok");
                      FE.route();
                    } catch (err) { fail(err); }
                  },
                }, "從原書重新同步")
                : null,
              book.ns_book_id
                ? h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/b/${encodeURIComponent(book.ns_book_id)}/bible`) }, "原書設定集")
                : null,
              h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/terms/${encodeURIComponent(bookId)}`) }, "術語與專名"),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => FE.go(`#/translate/read/${encodeURIComponent(bookId)}`) }, "← 返回閱讀器")
            )
          ),
          jobHost,
          docs.length === 0
            ? h("div", { class: "nt-empty" },
                h("p", "目前還沒有同步過原書設定集。"),
                book.ns_book_id
                  ? h("button", {
                    class: "btn btn-primary",
                    type: "button",
                    onclick: async () => {
                      await FE.api(`${API}/books/sync-from-ns/${encodeURIComponent(book.ns_book_id)}`, { method: "POST", body: { direction: book.direction } });
                      FE.route();
                    },
                  }, "立即同步原書設定集")
                  : null
              )
            : h("div", { class: "nt-reader" },
                h("aside", { class: "nt-toc" },
                  h("div", { class: "nt-toc-head" }, h("strong", `設定集清單（${docs.length}）`)),
                  h("div", { class: "nt-toc-list" },
                    ...orderedKinds.flatMap((k) => [
                      h("div", { class: "nt-muted", style: "padding:8px 10px 4px;font-size:12px;font-weight:600" }, `${k}（${groups[k].length}）`),
                      ...groups[k].map((d) =>
                        h("button", {
                          type: "button",
                          class: ["nt-toc-item", d.id === curId ? "active" : ""],
                          onclick: () => selectDoc(d.id).catch(fail),
                        },
                          h("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, d.title),
                          h("span", { class: "nt-muted", style: "font-size:11px;flex:none" }, d.translated ? "✓" : "")
                        )
                      ),
                    ])
                  )
                ),
                h("main", { class: "nt-reader-main" },
                  h("div", { class: "nt-toolbar" },
                    h("strong", curDoc ? `${curDoc.kind} · ${curDoc.title}` : ""),
                    h("span", { class: "grow" }),
                    curDoc
                      ? h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => triggerBibleTranslate({ doc_id: curDoc.id, force: false }) }, curDoc.translated ? "翻譯未翻段落" : "翻譯本篇")
                      : null,
                    curDoc && curDoc.translated
                      ? h("button", { class: "btn btn-sm", type: "button", onclick: () => triggerBibleTranslate({ doc_id: curDoc.id, force: true }) }, "整篇重翻")
                      : null,
                    h("button", { class: "btn btn-sm", type: "button", onclick: () => triggerBibleTranslate({ force: false }) }, "一鍵翻譯全部設定集")
                  ),
                  curDoc
                    ? h("article", { class: "nt-article mode-both" },
                        ...(curDoc.paragraphs || []).map((p) =>
                          h("div", { class: "nt-para" },
                            h("div", { class: "nt-src" }, p.src),
                            h("div", { class: ["nt-dst", p.dst ? "" : "empty"] }, p.dst || "（尚未翻譯）")
                          )
                        )
                      )
                    : null
                )
              )
        )
      );
    }
    draw();
  });

  /* ──────────────── 5. 設定頁「翻譯與本機模型」分頁掛載 ──────────────── */

  window.renderNtransSettings = async function (host) {
    host.replaceChildren(h("div", { class: "nt-muted" }, "載入翻譯設定中…"));
    const [sData, mData] = await Promise.all([FE.api(`${API}/settings`), FE.api(`${API}/models`)]);
    const cfg = JSON.parse(JSON.stringify(sData.config || {}));
    cfg.default_targets = Object.assign({ ja: "zh-TW", en: "zh-TW", zh: "en" }, cfg.default_targets || {});
    cfg.direction_models = Object.assign({}, cfg.direction_models || {});
    cfg.llama = Object.assign({}, cfg.llama || {});
    cfg.translation = Object.assign({}, cfg.translation || {});
    let llamaStatus = sData.llama || {};
    let keys = sData.keys || [];
    let modelsInfo = mData || { recommended: [], custom: [] };
    const keyInputs = {};
    const jobHost = makeJobHost();

    async function saveCfg(silent = false) {
      const r = await FE.api(`${API}/settings`, { method: "PUT", body: cfg });
      llamaStatus = r.llama || llamaStatus;
      keys = r.keys || keys;
      if (!silent) toast("翻譯設定已儲存", "ok");
    }

    function draw() {
      const provs = cfg.providers || [];
      const ggufs = [
        ...(modelsInfo.recommended || []).filter((m) => m.exists).map((m) => ({ label: `${m.name} (${m.filename})`, path: m.path })),
        ...(modelsInfo.custom || []).map((c) => ({ label: c.filename, path: c.path })),
      ];
      const provOpts = (allowEmpty) => [
        ...(allowEmpty ? [h("option", { value: "" }, "跟隨預設 Provider")] : []),
        ...provs.map((p) => h("option", { value: p.id }, `${p.name || p.id} (${p.id})`)),
      ];

      host.replaceChildren(
        jobHost,
        h("div", { class: "row nt-tight", style: "justify-content:space-between;margin-bottom:12px" },
          h("span", { class: "nt-muted" }, "翻譯模組專用設定（存於 ntrans.config.json，金鑰與工作台共用 .env / keyring）"),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => saveCfg(false).catch(fail) }, "儲存翻譯設定")
        ),
        h("section", { class: "nt-section" },
          h("h2", "各翻譯方向指定模型（支援多本機 .gguf 自動切換）"),
          h("div", { class: "nt-dir-grid head" }, h("span", "方向"), h("span", "Provider"), h("span", "本機 .gguf"), h("span", "覆寫 API Model")),
          ...Object.entries(DIR_LABELS).map(([dirKey, label]) => {
            const entry = Object.assign({ provider_id: "", model: "", model_path: "" }, cfg.direction_models[dirKey] || {});
            cfg.direction_models[dirKey] = entry;
            return h("div", { class: "nt-dir-grid" },
              h("strong", label),
              h("select", { value: entry.provider_id, onchange: (e) => { entry.provider_id = e.target.value; } }, ...provOpts(true)),
              h("select", { value: entry.model_path, onchange: (e) => { entry.model_path = e.target.value; } },
                h("option", { value: "" }, "使用預設 llama 模型"),
                ...ggufs.map((g) => h("option", { value: g.path }, g.label))
              ),
              h("input", { value: entry.model, placeholder: "留空用預設", oninput: (e) => { entry.model = e.target.value; } })
            );
          })
        ),
        h("section", { class: "nt-section" },
          h("div", { class: "row nt-tight", style: "justify-content:space-between;flex-wrap:wrap;gap:8px" },
            h("div", null,
              h("h2", { style: "margin:0 0 4px" }, "本機 llama.cpp 與翻譯模型下載"),
              h("div", { class: "nt-muted" }, "本機 llama-server 路徑、閒置釋放 VRAM 與所有翻譯模型（Hy-MT3 / SakuraLLM）下載已統一收整至「本機引擎與模型庫」，避免重複設定。")
            ),
            h("button", {
              class: "btn btn-sm",
              type: "button",
              onclick: () => { FE.store.set("settings.tab", "runtime"); FE.route(); },
            }, "前往本機引擎與模型庫 →")
          )
        ),
        h("section", { class: "nt-section" },
          h("h2", "雲端翻譯 API（DeepSeek / Gemini / OpenAI 相容）"),
          ...provs.filter((p) => p.key_env).map((p) => {
            const kInfo = keys.find((k) => k.id === p.id) || {};
            return h("div", { style: "border-top:1px solid var(--line);padding:8px 0" },
              h("div", { class: "row nt-tight", style: "justify-content:space-between;margin-bottom:6px" },
                h("strong", `${p.name || p.id}`),
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: async () => {
                    try {
                      toast(`正在測試 ${p.name || p.id}…`, "info");
                      await saveCfg(true);
                      const r = await FE.api(`${API}/providers/test`, { method: "POST", body: { provider_id: p.id } });
                      toast(`連線成功：${r.reply || "OK"}`, "ok");
                    } catch (err) {
                      fail(err);
                    }
                  },
                }, "測試連線")
              ),
              h("div", { class: "row nt-tight" },
                h("span", { class: "nt-muted" }, `${p.key_env}：${kInfo.configured ? "已設定 (" + kInfo.source + ")" : "未設定"}`),
                h("input", { type: "password", style: "max-width:220px", placeholder: "輸入 API Key（寫入 .env）", value: keyInputs[p.id] || "", oninput: (e) => { keyInputs[p.id] = e.target.value; } }),
                h("button", { class: "btn btn-sm", type: "button", onclick: async () => { const sec = (keyInputs[p.id] || "").trim(); if (!sec) return; const r = await FE.api(`${API}/settings/key`, { method: "POST", body: { key_env: p.key_env, account: p.id, secret: sec } }); keys = r.keys || keys; keyInputs[p.id] = ""; toast("金鑰已存進 .env", "ok"); draw(); } }, "儲存金鑰")
              )
            );
          })
        )
      );
    }
    draw();
  };
})();
