/* 看圖說故事模組（novel-studio 原生整合版）：
 * 頁面：
 *   #/picwrite              圖文故事畫廊（封面縮圖卡片、拖圖即開新專案）
 *   #/picwrite/:id          看圖創作台（META/WD14/VLM、單圖三幕/多圖節奏、男主補足、定向改寫、版本還原、圖文賞析、EPUB3、送入寫作書候選稿）
 *   #/b/:book/picwrite      本書看圖寫稿（一鍵載入本書角色小卡，完成後安全送入本書 candidates/）
 * 嚴格使用 FE.h 構建 DOM，絕不使用 innerHTML。
 */
(function () {
  "use strict";

  const { h, toast, fail, modal, confirm: feConfirm } = FE;
  const API = "/api/picwrite";
  let healthCache = null;

  async function ensureHealth() {
    if (!healthCache) healthCache = await FE.api(`${API}/health`);
    return healthCache;
  }

  /* ── 專屬背景任務輪詢條（不干擾寫作任務面板 ns_jobs） ── */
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
            class: "btn sm",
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

  async function pollPicwriteJobs() {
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
          if (doneJob && doneJob.status === "error") toast(`看圖任務失敗：${doneJob.error || doneJob.note || ""}`, "err");
          else if (doneJob && doneJob.status === "done") toast(doneJob.title + " 完成", "ok");
        }
      }
      lastRunningIds = nowRunning;
      if (finished) {
        if (window.NSRuntime) NSRuntime.refreshTopbar();
        FE.route();
      }
      if (nowRunning.size > 0 && !jobTimer) {
        jobTimer = setInterval(pollPicwriteJobs, 1500);
      } else if (nowRunning.size === 0 && jobTimer) {
        clearInterval(jobTimer);
        jobTimer = null;
      }
    } catch (_) {}
  }

  function makeJobHost() {
    const el = h("div");
    jobHosts.add(el);
    pollPicwriteJobs();
    return el;
  }

  async function uploadRawFiles(pid, files) {
    let count = 0;
    for (const f of files || []) {
      await FE.api(`${API}/projects/${encodeURIComponent(pid)}/images`, {
        method: "POST",
        query: { filename: f.name },
        headers: { "X-Filename": encodeURIComponent(f.name) },
        body: f,
      });
      count += 1;
    }
    return count;
  }

  function openImageModal(projId, img, idx) {
    const an = img.analysis || {};
    const imgUrl = `${API}/projects/${encodeURIComponent(projId)}/images/${encodeURIComponent(img.id)}/file`;
    modal({
      title: `#${idx + 1} ${img.orig_name || img.id}`,
      body: h("div", null,
        h("img", { class: "pw-lightbox-img", src: imgUrl, alt: img.orig_name || "" }),
        h("div", { class: "row pw-tight", style: "margin-bottom:10px" },
          h("span", { class: "badge" }, `來源：${an.source || "pending"}`),
          an.generator ? h("span", { class: "badge" }, `引擎：${an.generator}`) : null,
          an.model ? h("span", { class: "badge" }, `模型：${an.model}`) : null,
          an.rating ? h("span", { class: "badge" }, `分級：${an.rating}`) : null
        ),
        (an.loras && an.loras.length) ? h("div", { class: "pw-muted", style: "margin-bottom:8px" }, `LoRA：${an.loras.join("、")}`) : null,
        an.positive ? h("div", { style: "margin-bottom:8px" }, h("div", { class: "pw-muted" }, "原始正向提示詞 / 標籤"), h("div", { class: "pw-meta-pre" }, an.positive)) : null,
        an.negative ? h("div", { style: "margin-bottom:8px" }, h("div", { class: "pw-muted" }, "原始負向提示詞"), h("div", { class: "pw-meta-pre" }, an.negative)) : null,
        an.caption ? h("div", null, h("div", { class: "pw-muted" }, "VLM 畫面描述"), h("div", { class: "pw-meta-pre" }, an.caption)) : null
      ),
    });
  }

  function openExportModal(proj) {
    const dl = (fmt, extra) => {
      const url = `${API}/projects/${encodeURIComponent(proj.id)}/export?fmt=${fmt}${extra || ""}`;
      const a = h("a", { href: url, download: "" });
      document.body.appendChild(a);
      a.click();
      a.remove();
    };
    modal({
      title: `匯出《${proj.title}》`,
      body: h("div", { class: "pw-export-grid" },
        h("div", { class: "pw-export-card" },
          h("strong", "圖文 EPUB 3（含插畫）"),
          h("div", { class: "pw-muted" }, "將組圖嵌入電子書並以首張為封面。"),
          h("button", { class: "primary", type: "button", onclick: () => dl("epub", "&with_images=1") }, "下載圖文 EPUB")
        ),
        h("div", { class: "pw-export-card" },
          h("strong", "純文字 EPUB 3"),
          h("div", { class: "pw-muted" }, "僅含排版正文。"),
          h("button", { class: "btn", type: "button", onclick: () => dl("epub", "&with_images=0") }, "下載純文 EPUB")
        ),
        h("div", { class: "pw-export-card" },
          h("strong", "Markdown（.md）"),
          h("div", { class: "pw-muted" }, "保留標題與段落格式。"),
          h("button", { class: "btn", type: "button", onclick: () => dl("md") }, "下載 Markdown")
        ),
        h("div", { class: "pw-export-card" },
          h("strong", "純文字（.txt）"),
          h("div", { class: "pw-muted" }, "UTF-8 純文字檔。"),
          h("button", { class: "btn", type: "button", onclick: () => dl("txt") }, "下載 TXT")
        )
      ),
    });
  }

  async function openSendToBookModal(proj, defaultBook) {
    let rawBooks = (window.S && S.books) || [];
    if (!rawBooks.length) {
      try {
        const res = await FE.api("/api/books");
        rawBooks = (res && res.books) || [];
        if (window.S) S.books = rawBooks;
      } catch (_) {}
    }
    const books = rawBooks.filter((b) => b.is_book && !b.needs_migration);
    if (!books.length) return toast("書庫目前沒有任何可用的寫作書", "warn");
    const validIds = new Set(books.map((b) => b.id));
    let targetBook = [defaultBook, window.S && S.book, books[0].id].find((id) => id && validIds.has(id)) || books[0].id;
    let chNo = "";
    let includeImages = true;
    const imgCount = (proj.images || []).length;
    const selectEl = h("select", { onchange: (e) => { targetBook = e.target.value; } },
      books.map((b) => h("option", { value: b.id, selected: b.id === targetBook }, b.name || b.id))
    );
    selectEl.value = targetBook;
    modal({
      title: "送入寫作書候選稿（candidates/）",
      body: (close) => h("div", { style: "display:flex;flex-direction:column;gap:10px" },
        h("div", { class: "pw-muted" }, "僅寫入目標書籍的 candidates/ch-XXXX.md（覆寫前自動備份），絕不會改動 manuscript/ 正文定稿。"),
        h("label", { class: "f" }, h("span", {}, "目標寫作書"), selectEl),
        h("label", { class: "f" }, h("span", {}, "章號（留空自動順延至下一章）"),
          h("input", { type: "number", min: "1", placeholder: "留空自動取下一章", oninput: (e) => { chNo = e.target.value; } })
        ),
        imgCount > 0
          ? h("label", { class: "row pw-tight", style: "cursor:pointer;font-size:13px" },
              h("input", {
                type: "checkbox",
                checked: true,
                onchange: (e) => { includeImages = Boolean(e.target.checked); },
              }),
              h("span", {}, `同步將本專案的 ${imgCount} 張圖片匯入該章節插圖（illust/chapters/）`)
            )
          : null,
        h("div", { class: "row", style: "justify-content:flex-end;gap:8px" },
          h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
          h("button", {
            class: "primary",
            type: "button",
            onclick: async () => {
              try {
                const chosenId = selectEl.value || targetBook;
                const chosenBook = books.find((b) => b.id === chosenId);
                const body = { include_images: includeImages };
                if (chNo) body.chapter_no = Number(chNo);
                const res = await FE.api(`${API}/projects/${encodeURIComponent(proj.id)}/send-to-ns/${encodeURIComponent(chosenId)}`, { method: "POST", body });
                close();
                const illNote = res.illustrations_added ? `（已同步匯入 ${res.illustrations_added} 張章節插圖）` : "";
                toast(`已安全送入《${(chosenBook && chosenBook.name) || chosenId}》候選稿 ${res.filename}${illNote}`, "ok");
              } catch (err) {
                fail(err);
              }
            },
          }, "送入候選稿")
        )
      ),
    });
  }

  /* ── 頁面 1：#/picwrite（看圖說故事畫廊） ── */
  FE.PAGES.picwrite = async function (ctx) {
    const data = await FE.api(`${API}/projects`);
    const projects = data.projects || [];

    async function quickDrop(files) {
      const list = Array.from(files || []);
      if (!list.length) return;
      try {
        toast(`建立專案並上傳 ${list.length} 張圖片中…`, "info");
        const proj = await FE.api(`${API}/projects`, { method: "POST", body: { title: "新看圖故事" } });
        const n = await uploadRawFiles(proj.id, list);
        toast(`已建立專案並匯入 ${n} 張圖片`, "ok");
        FE.go(`#/picwrite/${encodeURIComponent(proj.id)}`);
      } catch (err) {
        fail(err);
      }
    }

    const fileInp = h("input", {
      type: "file", accept: "image/*,.txt", multiple: true, style: "display:none",
      onchange: (e) => { quickDrop(e.target.files); e.target.value = ""; },
    });
    const dropEl = h("div", {
      class: "pw-dropzone",
      onclick: () => fileInp.click(),
      ondragover: (e) => { e.preventDefault(); dropEl.classList.add("over"); },
      ondragleave: () => dropEl.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); dropEl.classList.remove("over"); quickDrop(e.dataTransfer.files); },
    },
      fileInp,
      h("strong", {}, "拖曳圖片（可連同同名 .txt 提示詞檔一起拖入），立即開新故事"),
      h("div", { class: "pw-muted", style: "margin-top:4px" }, "同名 .txt 提示詞最優先（支援 WebUI / ComfyUI 輸出），其次讀圖片 META，無則用 WD14 / VLM 反推")
    );

    let viewMode = FE.store.get("picwrite.view", "grid") === "list" ? "list" : "grid";

    const renderGrid = () => h("div", { class: "pw-shelf-grid" },
      projects.map((p) => {
        const cover = p.cover_image_id ? `${API}/projects/${encodeURIComponent(p.id)}/images/${encodeURIComponent(p.cover_image_id)}/file` : "";
        return h("div", { class: "pw-book-card" },
          h("div", { class: "pw-cover-wrap", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) },
            cover ? h("img", { src: cover, alt: p.title }) : h("span", { class: "pw-cover-empty" }, "尚無圖片")
          ),
          h("div", { class: "pw-book-body" },
            h("div", { class: "pw-book-title", title: p.title }, p.title),
            h("div", { class: "pw-muted" }, `${p.image_count} 張圖 · ${p.story_chars || 0} 字`),
            h("div", { class: "row pw-tight", style: "margin-top:auto;padding-top:6px" },
              h("button", { class: "primary sm", type: "button", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) }, "進入創作"),
              h("button", {
                class: "btn sm",
                type: "button",
                onclick: async () => {
                  if (!(await feConfirm(`確定要刪除《${p.title}》嗎？`))) return;
                  await FE.api(`${API}/projects/${encodeURIComponent(p.id)}`, { method: "DELETE" });
                  toast("已刪除專案", "ok");
                  FE.route();
                },
              }, "刪除")
            )
          )
        );
      })
    );

    const renderList = () => h("div", { class: "nt-list" },
      projects.map((p) => {
        const cover = p.cover_image_id ? `${API}/projects/${encodeURIComponent(p.id)}/images/${encodeURIComponent(p.cover_image_id)}/file` : "";
        return h("div", { class: "nt-list-row" },
          cover
            ? h("img", { class: "nt-list-thumb", src: cover, alt: p.title, style: "cursor:pointer", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) })
            : h("div", { class: "nt-list-thumb" }, "畫"),
          h("div", { class: "nt-list-main" },
            h("div", { class: "nt-card-title", style: "-webkit-line-clamp:1" }, p.title),
            h("div", { class: "nt-card-sub" }, `${p.image_count} 張圖 · ${p.story_chars || 0} 字`)
          ),
          h("div", { class: "row nt-tight" },
            h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) }, "進入創作"),
            h("button", {
              class: "btn btn-sm",
              type: "button",
              onclick: async () => {
                if (!(await feConfirm(`確定要刪除《${p.title}》嗎？`))) return;
                await FE.api(`${API}/projects/${encodeURIComponent(p.id)}`, { method: "DELETE" });
                toast("已刪除專案", "ok");
                FE.route();
              },
            }, "刪除")
          )
        );
      })
    );

    const listHost = h("div", { style: "margin-top:14px" },
      projects.length === 0
        ? h("div", { class: "card pw-muted", style: "text-align:center;padding:28px" }, "尚未建立圖文短篇，直接拖入圖片或按右上角「＋ 新增短篇」開始（純文字也能寫）。")
        : (viewMode === "list" ? renderList() : renderGrid())
    );
    const segGridBtn = h("button", { type: "button", class: viewMode === "grid" ? "active" : "" }, "網格（封面）");
    const segListBtn = h("button", { type: "button", class: viewMode === "list" ? "active" : "" }, "列表（清單）");
    const setView = (m) => {
      viewMode = m;
      FE.store.set("picwrite.view", m);
      segGridBtn.classList.toggle("active", m === "grid");
      segListBtn.classList.toggle("active", m === "list");
      if (projects.length > 0) listHost.replaceChildren(m === "list" ? renderList() : renderGrid());
    };
    segGridBtn.onclick = () => setView("grid");
    segListBtn.onclick = () => setView("list");

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, `圖文短篇（${projects.length}）`), h("div", { class: "sub" }, "單圖／組圖反推、純文字情境直出，或圖文混搭快速生成繁中短篇草稿")),
        h("div", { class: "row nt-tight" },
          h("div", { class: "nt-seg" }, segGridBtn, segListBtn),
          h("button", {
            class: "btn btn-primary",
            type: "button",
            onclick: async () => {
              const proj = await FE.api(`${API}/projects`, { method: "POST", body: { title: "新圖文短篇" } });
              FE.go(`#/picwrite/${encodeURIComponent(proj.id)}`);
            },
          }, "＋ 新增短篇")
        )
      ),
      makeJobHost(),
      dropEl,
      listHost
    );
  };

  /* ── 頁面 2：#/picwrite/:id（看圖創作工作台） ── */
  FE.PAGES["picwrite/:id"] = async function (ctx) {
    const pid = decodeURIComponent(ctx.params.id || "");
    if (!pid) return FE.go("#/picwrite");
    const [health, cfg, proj] = await Promise.all([
      ensureHealth(),
      FE.api(`${API}/settings`),
      FE.api(`${API}/projects/${encodeURIComponent(pid)}`),
    ]);

    let analyzeEngine = "auto";
    let vlmMode = (cfg.tagger && cfg.tagger.vlm_mode) || "descriptive";
    let selectedProvider = cfg.default_provider || "local-llama";
    let storyViewMode = "edit";
    let readerFontSize = FE.store.get("pw.fontSize", 17) || 17;
    let reviseInstruction = "";
    let selectedVersionId = "";
    const globalWriting = (cfg && cfg.writing) || {};
    const opts = Object.assign(
      {
        style: "light_novel",
        pov: "third",
        rating: "auto",
        words: 1500,
        use_beat_sheet: true,
        pacing_mode: "free",
        partner_mode: "pov_me",
        partner_desc: "",
        custom_instruction: "",
        system_prompt: "",
        system_prompt_scope: globalWriting.system_prompt_scope || "local",
        system_prompt_mode: globalWriting.system_prompt_mode || "append",
      },
      proj.options || {}
    );

    async function patchProject(patch) {
      await FE.api(`${API}/projects/${encodeURIComponent(pid)}`, { method: "PATCH", body: patch });
    }

    async function runAnalyze(imageId) {
      const body = { engine: analyzeEngine, vlm_mode: vlmMode, prefer_meta: analyzeEngine === "auto" };
      if (imageId) body.image_id = imageId;
      await FE.api(`${API}/projects/${encodeURIComponent(pid)}/analyze`, { method: "POST", body });
      toast("已送出圖片反推任務", "info");
      pollPicwriteJobs();
    }

    async function runGenerate(mode, extra) {
      const body = Object.assign({ mode, provider_id: selectedProvider, options: opts, premise: proj.premise || "" }, extra || {});
      await FE.api(`${API}/projects/${encodeURIComponent(pid)}/generate`, { method: "POST", body });
      toast("已送出故事生成任務", "info");
      pollPicwriteJobs();
    }

    function renderReaderDom(text) {
      const nodes = [];
      for (const raw of String(text || "").replace(/\r\n/g, "\n").split("\n")) {
        const s = raw.trim();
        if (!s) continue;
        if (s.startsWith("### ")) nodes.push(h("h3", {}, s.slice(4).trim()));
        else if (s.startsWith("## ")) nodes.push(h("h2", {}, s.slice(3).trim()));
        else if (s.startsWith("# ")) nodes.push(h("h1", {}, s.slice(2).trim()));
        else if (s === "---" || s === "***") nodes.push(h("hr"));
        else nodes.push(h("p", {}, s));
      }
      if (!nodes.length) nodes.push(h("div", { class: "pw-muted" }, "尚未生成故事內容。"));
      return h("div", { class: "pw-reader-body", style: `font-size:${readerFontSize}px;line-height:1.95` }, nodes);
    }

    const jobBanner = makeJobHost();

    function draw() {
      const imgs = proj.images || [];
      const draftLen = (proj.story_draft || "").trim().length;
      const books = ((window.S && S.books) || []).filter((b) => b.is_book && !b.needs_migration);
      const validIds = new Set(books.map((b) => b.id));
      const curBook = (window.S && S.book && validIds.has(S.book) ? S.book : "") || (books[0] && books[0].id) || "";

      const fileInp = h("input", {
        type: "file", accept: "image/*,.txt", multiple: true, style: "display:none",
        onchange: async (e) => {
          const list = Array.from(e.target.files || []);
          e.target.value = "";
          if (!list.length) return;
          const n = await uploadRawFiles(pid, list);
          if (n) { toast(`已匯入 ${n} 個檔案`, "ok"); FE.route(); }
        },
      });
      const dropEl = h("div", {
        class: "pw-dropzone",
        onclick: () => fileInp.click(),
        ondragover: (e) => { e.preventDefault(); dropEl.classList.add("over"); },
        ondragleave: () => dropEl.classList.remove("over"),
        ondrop: async (e) => {
          e.preventDefault();
          dropEl.classList.remove("over");
          const list = Array.from(e.dataTransfer.files || []);
          if (!list.length) return;
          const n = await uploadRawFiles(pid, list);
          if (n) { toast(`已匯入 ${n} 個檔案`, "ok"); FE.route(); }
        },
      }, fileInp, h("strong", {}, "拖曳或點擊新增圖片（可連同同名 .txt 提示詞檔一起拖入，最優先讀取）"));

      const hasPremise = () => Boolean((proj.premise || "").trim());
      const canGenerate = () => imgs.length > 0 || hasPremise();
      const modeBadgeEl = h("span", { class: "badge" }, "");
      const genBtn = h("button", { class: "primary", type: "button", onclick: () => runGenerate("write").catch(fail) }, draftLen > 0 ? "✨ 從頭重新生成" : "✨ 生成小說");
      const beatBtn = h("button", { class: "btn", type: "button", onclick: () => runGenerate("beat_only").catch(fail) }, "規劃角色與節拍表");
      const syncModeUI = () => {
        const hasP = hasPremise();
        genBtn.disabled = !canGenerate();
        beatBtn.disabled = !canGenerate();
        if (imgs.length > 0 && hasP) {
          modeBadgeEl.className = "badge b-accent";
          modeBadgeEl.textContent = `🎨 圖文混搭（${imgs.length} 張圖＋情境）`;
        } else if (imgs.length > 0) {
          modeBadgeEl.className = "badge b-info";
          modeBadgeEl.textContent = `🖼️ 看圖模式（${imgs.length} 張）`;
        } else if (hasP) {
          modeBadgeEl.className = "badge b-ok";
          modeBadgeEl.textContent = "📝 純文字模式";
        } else {
          modeBadgeEl.className = "badge b-warn";
          modeBadgeEl.textContent = "請上傳圖片或輸入文字情境";
        }
      };
      syncModeUI();

      const premiseArea = h("textarea", {
        rows: "4",
        style: "width:100%",
        value: proj.premise || "",
        placeholder: "沒圖片也能寫：輸入人物、地點、衝突或一段情境構想，直接點右側「✨ 生成小說」；若有上傳圖片，這裡會作為劇情與關係主軸搭配圖片一起寫。",
        oninput: (e) => { proj.premise = e.target.value; syncModeUI(); },
        onblur: (e) => { proj.premise = e.target.value; patchProject({ premise: proj.premise }); syncModeUI(); },
      });

      const leftPane = h("section", { class: "pw-section" },
        h("div", { class: "row pw-tight", style: "justify-content:space-between" },
          h("h2", {}, `圖片序列與提示詞（${imgs.length} 張・選填）`),
          h("div", { class: "row pw-tight" },
            h("select", { value: analyzeEngine, onchange: (e) => { analyzeEngine = e.target.value; draw(); } },
              h("option", { value: "auto" }, "自動（優先 META → WD14/VLM）"),
              h("option", { value: "wd14" }, "強制 WD14 ONNX（0 VRAM）"),
              h("option", { value: "vlm" }, "強制本機 VLM（自然語言）"),
              h("option", { value: "wd14+vlm" }, "WD14 + 本機 VLM 互補"),
              h("option", { value: "forge" }, "Forge API Interrogate")
            ),
            (analyzeEngine === "vlm" || analyzeEngine === "wd14+vlm")
              ? h("select", { value: vlmMode, onchange: (e) => { vlmMode = e.target.value; } },
                  h("option", { value: "descriptive" }, "VLM：詳細英文（JoyCaption）"),
                  h("option", { value: "zh_scene" }, "VLM：繁中場景（Qwen-VL）"),
                  h("option", { value: "booru" }, "VLM：Booru 標籤")
                )
              : null,
            h("button", { class: "primary sm", type: "button", disabled: imgs.length === 0, onclick: () => runAnalyze(null).catch(fail) }, "反推全部圖片")
          )
        ),
        dropEl,
        h("div", { class: "pw-img-list" },
          imgs.map((img, idx) => {
            const an = img.analysis || {};
            const src = an.source || "pending";
            const imgUrl = `${API}/projects/${encodeURIComponent(pid)}/images/${encodeURIComponent(img.id)}/file`;
            return h("div", { class: "pw-img-card" },
              h("div", { class: "pw-thumb-box", onclick: () => openImageModal(pid, img, idx) },
                h("img", { class: "pw-thumb", src: imgUrl, alt: img.orig_name || "" })
              ),
              h("div", { style: "display:flex;flex-direction:column;gap:6px;min-width:0" },
                h("div", { class: "row pw-tight", style: "justify-content:space-between" },
                  h("div", { class: "row pw-tight" },
                    h("strong", {}, `#${idx + 1}`),
                    h("span", { class: "badge" }, src === "sidecar_txt" ? "同名 .txt" : (src === "meta" ? `META (${an.generator || "AI"})` : src)),
                    an.rating ? h("span", { class: "badge" }, an.rating) : null
                  ),
                  h("div", { class: "row pw-tight" },
                    h("button", {
                      class: "btn sm", type: "button", disabled: idx === 0,
                      onclick: async () => {
                        const order = imgs.map((x) => x.id);
                        [order[idx - 1], order[idx]] = [order[idx], order[idx - 1]];
                        await FE.api(`${API}/projects/${encodeURIComponent(pid)}/images/reorder`, { method: "POST", body: { order } });
                        FE.route();
                      },
                    }, "↑"),
                    h("button", {
                      class: "btn sm", type: "button", disabled: idx === imgs.length - 1,
                      onclick: async () => {
                        const order = imgs.map((x) => x.id);
                        [order[idx + 1], order[idx]] = [order[idx], order[idx + 1]];
                        await FE.api(`${API}/projects/${encodeURIComponent(pid)}/images/reorder`, { method: "POST", body: { order } });
                        FE.route();
                      },
                    }, "↓"),
                    h("button", { class: "btn sm", type: "button", onclick: () => openImageModal(pid, img, idx) }, "詳情"),
                    h("button", { class: "btn sm", type: "button", onclick: () => runAnalyze(img.id).catch(fail) }, "反推"),
                    h("button", {
                      class: "btn sm", type: "button",
                      onclick: async () => {
                        await FE.api(`${API}/projects/${encodeURIComponent(pid)}/images/${encodeURIComponent(img.id)}`, { method: "DELETE" });
                        FE.route();
                      },
                    }, "刪")
                  )
                ),
                h("textarea", {
                  class: "pw-prompt-area",
                  value: img.edited_prompt || "",
                  placeholder: "畫面視覺提示詞…",
                  onblur: (e) => FE.api(`${API}/projects/${encodeURIComponent(pid)}/images/${encodeURIComponent(img.id)}`, { method: "PATCH", body: { edited_prompt: e.target.value } }),
                }),
                h("input", {
                  type: "text", style: "width:100%",
                  value: img.note || "",
                  placeholder: "作者補充備註（角色名、情境或指定劇情）",
                  onblur: (e) => FE.api(`${API}/projects/${encodeURIComponent(pid)}/images/${encodeURIComponent(img.id)}`, { method: "PATCH", body: { note: e.target.value } }),
                })
              )
            );
          })
        ),
        FE.section("文字情境／故事構想（可純文字直出，或作為圖片補充）", {
          color: "accent",
          id: "ns-pw-premise",
          sub: imgs.length === 0 ? "無圖時直接依此段出文" : "搭配上方圖片一起寫",
        }, premiseArea)
      );

      const provs = cfg.providers || [];
      const rightPane = h("section", { class: "pw-section" },
        h("div", { class: "row pw-tight", style: "justify-content:space-between" },
          h("h2", {}, `小說生成與草稿（約 ${draftLen} 字）`),
          h("div", { class: "row pw-tight" },
            h("button", { class: storyViewMode === "edit" ? "primary sm" : "btn sm", type: "button", onclick: () => { storyViewMode = "edit"; draw(); } }, "編輯草稿"),
            h("button", { class: storyViewMode === "read" ? "primary sm" : "btn sm", type: "button", onclick: () => { storyViewMode = "read"; draw(); } }, "圖文賞析"),
            draftLen > 0 ? h("button", { class: "btn sm", type: "button", onclick: () => openSendToBookModal(proj, curBook) }, "送入寫作書候選稿") : null,
            draftLen > 0 ? h("button", { class: "btn sm", type: "button", onclick: () => openExportModal(proj) }, "匯出") : null
          )
        ),
        h("div", { class: "pw-grid-2" },
          h("label", { class: "f" }, h("span", {}, "寫作模型（共用全站供應商）"),
            h("select", { value: selectedProvider, onchange: (e) => { selectedProvider = e.target.value; } },
              provs.map((p) => h("option", { value: p.id }, (p.id === "local-llama" ? "[本機] " : "[雲端] ") + (p.name || p.id)))
            )
          ),
          h("label", { class: "f" }, h("span", {}, "文風預設"),
            h("select", { value: opts.style, onchange: (e) => { opts.style = e.target.value; patchProject({ options: opts }); } },
              (health.styles || []).map((s) => h("option", { value: s.id }, s.label))
            )
          ),
          h("label", { class: "f" }, h("span", {}, "敘事視角"),
            h("select", { value: opts.pov || "third", onchange: (e) => { opts.pov = e.target.value; patchProject({ options: opts }); } },
              h("option", { value: "third" }, "第三人稱有限視角"),
              h("option", { value: "first" }, "第一人稱（「我」）")
            )
          ),
          h("label", { class: "f" }, h("span", {}, "目標字數"),
            h("input", {
              type: "number", min: "300", max: "6000", step: "100",
              value: String(opts.words || 1500),
              onchange: (e) => { opts.words = Number(e.target.value) || 1500; patchProject({ options: opts }); },
            })
          ),
          h("label", { class: "f" }, h("span", {}, "創作尺度"),
            h("select", { value: opts.rating, onchange: (e) => { opts.rating = e.target.value; patchProject({ options: opts }); } },
              h("option", { value: "auto" }, "自動偵測"),
              h("option", { value: "sfw" }, "一般向（SFW）"),
              h("option", { value: "sensual" }, "微色氣浪漫（Sensual）"),
              h("option", { value: "mature" }, "成人向虛構創作（Mature）")
            )
          ),
          h("label", { class: "f" }, h("span", {}, "畫面外對手戲（男主補足）"),
            h("select", { value: opts.partner_mode || "pov_me", onchange: (e) => { opts.partner_mode = e.target.value; patchProject({ options: opts }); draw(); } },
              h("option", { value: "pov_me" }, "畫面外「我」POV 互動"),
              h("option", { value: "named" }, "指定男主角／對手戲"),
              h("option", { value: "solo" }, "純單人視角")
            )
          ),
          opts.partner_mode !== "solo"
            ? h("label", { class: "f" }, h("span", {}, "對手戲角色補充"),
                h("input", { type: "text", value: opts.partner_desc || "", placeholder: "例：男主林澈，冷靜溫柔", onblur: (e) => { opts.partner_desc = e.target.value; patchProject({ options: opts }); } })
              )
            : null,
          imgs.length >= 2
            ? h("label", { class: "f" }, h("span", {}, "多圖組圖節奏"),
                h("select", { value: opts.pacing_mode || "free", onchange: (e) => { opts.pacing_mode = e.target.value; patchProject({ options: opts }); } },
                  h("option", { value: "free" }, "關鍵分鏡自由連貫"),
                  h("option", { value: "per_image" }, "一圖一幕嚴格對應"),
                  h("option", { value: "burst" }, "同場景連拍差分合併")
                )
              )
            : null
        ),
        h("div", { class: "row pw-tight", style: "align-items:center" },
          genBtn,
          modeBadgeEl,
          beatBtn,
          h("button", { class: "btn", type: "button", disabled: draftLen === 0, onclick: () => runGenerate("continue", { revise_instruction: reviseInstruction }).catch(fail) }, "續寫"),
          h("button", { class: "btn", type: "button", disabled: draftLen === 0, onclick: () => runGenerate("polish").catch(fail) }, "潤飾去 AI 味")
        ),
        draftLen > 0
          ? h("div", { class: "pw-section", style: "padding:10px;gap:8px;background:var(--bg)" },
              h("div", { class: "row pw-tight", style: "justify-content:space-between" },
                h("strong", { style: "font-size:13px" }, "依現有草稿定向改寫／指定方向續寫"),
                (proj.draft_versions && proj.draft_versions.length)
                  ? h("div", { class: "row pw-tight" },
                      h("select", {
                        value: selectedVersionId || proj.draft_versions[0].id,
                        onchange: (e) => { selectedVersionId = e.target.value; },
                      }, proj.draft_versions.map((v, i) => h("option", { value: v.id }, `歷史 #${i + 1}：${v.label}（${v.chars} 字）`))),
                      h("button", {
                        class: "btn sm", type: "button",
                        onclick: async () => {
                          const vid = selectedVersionId || proj.draft_versions[0].id;
                          await FE.api(`${API}/projects/${encodeURIComponent(pid)}/versions/${encodeURIComponent(vid)}/restore`, { method: "POST", body: {} });
                          toast("已還原該版本", "ok");
                          FE.route();
                        },
                      }, "還原此版")
                    )
                  : null
              ),
              h("div", { class: "row pw-tight" },
                ["加深動作與肢體細節", "加強感官與情緒張力", "補入更多男主／互動對白", "縮短精簡、加快節奏", "改寫為第一人稱視角"].map((preset) =>
                  h("button", {
                    class: "chip",
                    type: "button",
                    style: "cursor:pointer",
                    onclick: () => { reviseInstruction = preset; draw(); },
                  }, preset)
                )
              ),
              h("div", { class: "row pw-tight" },
                h("input", {
                  type: "text", style: "flex:1;min-width:180px",
                  placeholder: "輸入改寫指令或下一步續寫方向（例：加深動作細節、照方向 B 推進劇情…）",
                  value: reviseInstruction,
                  oninput: (e) => { reviseInstruction = e.target.value; },
                }),
                h("button", { class: "primary sm", type: "button", onclick: () => runGenerate("revise", { revise_instruction: reviseInstruction }).catch(fail) }, "✏️ 依指令改寫"),
                h("button", { class: "btn sm", type: "button", onclick: () => runGenerate("continue", { revise_instruction: reviseInstruction }).catch(fail) }, "✍️ 依指令續寫")
              )
            )
          : null,
        FE.section("角色與專名小卡", {
          color: "info", id: "ns-pw-chars", collapsed: !(proj.character_sheet || "").trim(),
          badge: curBook
            ? h("button", {
                class: "btn sm", type: "button",
                onclick: async () => {
                  try {
                    const r = await FE.api(`${API}/projects/${encodeURIComponent(pid)}/import-ns-chars/${encodeURIComponent(curBook)}`, { method: "POST", body: {} });
                    toast(`已從《${curBook}》載入 ${r.count} 位角色`, "ok");
                    FE.route();
                  } catch (err) {
                    fail(err);
                  }
                },
              }, `從《${curBook}》載入角色`)
            : null,
        },
          h("textarea", {
            style: "width:100%;min-height:76px",
            value: proj.character_sheet || "",
            onblur: (e) => { proj.character_sheet = e.target.value; patchProject({ character_sheet: e.target.value }); },
          })
        ),
        (() => {
          const projSys = String(opts.system_prompt || "").trim();
          const globSys = String(globalWriting.system_prompt || "").trim();
          const activeSys = projSys || globSys;
          const scopeLbl = (opts.system_prompt_scope || "local") === "all" ? "全部模型" : "僅本機";
          const modeLbl = (opts.system_prompt_mode || "append") === "replace" ? "取代預設" : "附加預設";
          const statusTxt = projSys
            ? `已啟用・${scopeLbl}・${modeLbl}（${projSys.length} 字）`
            : globSys
              ? `沿用全域預設・${scopeLbl}・${modeLbl}（${globSys.length} 字）`
              : "未設定";
          return FE.section("自訂 System Prompt（本機／通用）", {
            color: "warn", id: "ns-pw-sys", collapsed: !projSys,
            badge: h("span", { class: "badge" + (activeSys ? " b-ok" : "") }, statusTxt),
          },
            h("div", { class: "row pw-tight", style: "flex-wrap:wrap" },
              h("select", {
                title: "套用對象",
                onchange: (e) => {
                  opts.system_prompt_scope = e.target.value;
                  patchProject({ options: opts });
                  draw();
                },
              },
                h("option", { value: "local", selected: (opts.system_prompt_scope || "local") === "local" }, "僅套用於本機模型（Basalt / llama.cpp）"),
                h("option", { value: "all", selected: opts.system_prompt_scope === "all" }, "套用於全部模型（含雲端 API）")
              ),
              h("select", {
                title: "套用方式",
                onchange: (e) => {
                  opts.system_prompt_mode = e.target.value;
                  patchProject({ options: opts });
                  draw();
                },
              },
                h("option", { value: "append", selected: (opts.system_prompt_mode || "append") === "append" }, "附加在系統預設之後（推薦）"),
                h("option", { value: "replace", selected: opts.system_prompt_mode === "replace" }, "完全取代系統預設 System Prompt")
              ),
              globSys && !projSys
                ? h("button", {
                    class: "btn sm",
                    type: "button",
                    title: "將目前的全域預設帶入下方編輯框，方便檢視、修改或另存",
                    onclick: () => {
                      opts.system_prompt = globSys;
                      patchProject({ options: opts });
                      toast("已帶入全域預設內容到編輯框", "ok");
                      draw();
                    },
                  }, "帶入全域預設檢視／編輯")
                : null,
              h("button", {
                class: "btn sm",
                type: "button",
                title: "存成看圖寫作的全域預設，之後新開專案留空時也會自動套用",
                onclick: async () => {
                  try {
                    const nextVal = opts.system_prompt || "";
                    if (!nextVal.trim() && globSys) {
                      if (!(await feConfirm("目前編輯框為空，確定要清除原本的全域預設 System Prompt（" + globSys.length + " 字）嗎？"))) return;
                    }
                    const saved = await FE.api(`${API}/settings`, {
                      method: "PUT",
                      body: {
                        writing: {
                          system_prompt: nextVal,
                          system_prompt_scope: opts.system_prompt_scope || "local",
                          system_prompt_mode: opts.system_prompt_mode || "append",
                        },
                      },
                    });
                    Object.assign(globalWriting, (saved && saved.writing) || {});
                    toast(nextVal.trim() ? "已將目前 System Prompt 設為看圖寫作全域預設" : "已清除全域預設 System Prompt", "ok");
                    draw();
                  } catch (err) {
                    fail(err);
                  }
                },
              }, "設為全域預設")
            ),
            h("textarea", {
              style: "width:100%;min-height:92px",
              placeholder: globSys
                ? `留空將自動沿用全域預設（${globSys.length} 字）；在此輸入可覆寫本專案專用 System Prompt…`
                : "填寫送入 role: system 的自訂指令（例如本機模型文風規範、禁用詞、人設與無審查寫作規則；新寫／改寫／續寫／潤飾全程生效）",
              value: opts.system_prompt || "",
              oninput: (e) => { opts.system_prompt = e.target.value; },
              onblur: (e) => {
                opts.system_prompt = e.target.value;
                patchProject({ options: opts });
                draw();
              },
            }),
            (!projSys && globSys)
              ? h("details", {},
                  h("summary", { class: "pw-muted", style: "cursor:pointer;font-size:12px" }, `檢視目前生效中的全域預設內容（${globSys.length} 字）`),
                  h("pre", {
                    style: "white-space:pre-wrap;word-break:break-word;max-height:200px;overflow:auto;padding:8px;margin-top:4px;border:1px solid var(--line);border-radius:6px;font-size:12px;background:var(--bg-soft, rgba(0,0,0,.03))",
                  }, globSys)
                )
              : null
          );
        })(),
        proj.beat_sheet
          ? FE.section(`角色統一表與分鏡節拍（已產生・${proj.beat_sheet.trim().length} 字）`, {
              color: "ok", id: "ns-pw-beats", collapsed: true,
              badge: h("button", {
                class: "btn sm", type: "button",
                onclick: async () => {
                  proj.character_sheet = proj.beat_sheet;
                  await patchProject({ character_sheet: proj.beat_sheet });
                  toast("已同步到角色小卡", "ok");
                  draw();
                },
              }, "同步到角色小卡"),
            },
              h("textarea", {
                style: "width:100%;min-height:130px",
                value: proj.beat_sheet || "",
                onblur: (e) => { proj.beat_sheet = e.target.value; patchProject({ beat_sheet: e.target.value }); },
              })
            )
          : null,
        storyViewMode === "read"
          ? h("div", { class: "pw-reader-box" },
              imgs.length
                ? h("div", { class: "pw-reader-gallery" },
                    imgs.map((img, idx) => h("img", {
                      src: `${API}/projects/${encodeURIComponent(pid)}/images/${encodeURIComponent(img.id)}/file`,
                      alt: img.orig_name || "",
                      onclick: () => openImageModal(pid, img, idx),
                    }))
                  )
                : null,
              renderReaderDom(proj.story_draft || "")
            )
          : h("textarea", {
              class: "pw-story-area",
              value: proj.story_draft || "",
              placeholder: "生成的看圖小說草稿會顯示在這裡…",
              onblur: (e) => { proj.story_draft = e.target.value; patchProject({ story_draft: e.target.value }); },
            })
      );

      ctx.view(
        h("div", { class: "page-head" },
          h("div", { class: "row pw-tight" },
            h("button", { class: "btn sm", type: "button", onclick: () => FE.go("#/picwrite") }, "← 返回畫廊"),
            h("h1", {}, proj.title)
          )
        ),
        jobBanner,
        h("div", { class: "pw-workspace" }, leftPane, rightPane)
      );
    }

    draw();
  };

  /* ── 頁面 3：#/b/:book/picwrite（寫作書聯動入口） ── */
  FE.PAGES["b/:book/picwrite"] = async function (ctx) {
    const book = decodeURIComponent(ctx.params.book || "");
    if (window.S) S.book = book;
    const data = await FE.api(`${API}/projects`);
    const projects = data.projects || [];

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, `本書看圖寫稿：${book}`),
          h("div", { class: "sub" }, "新開專案會自動唯讀載入本書角色設定，完成後可一鍵安全送入本書 candidates/ 候選稿")
        ),
        h("button", {
          class: "primary",
          type: "button",
          onclick: async () => {
            try {
              const proj = await FE.api(`${API}/projects`, { method: "POST", body: { title: `${book}・看圖番外` } });
              try {
                await FE.api(`${API}/projects/${encodeURIComponent(proj.id)}/import-ns-chars/${encodeURIComponent(book)}`, { method: "POST", body: {} });
              } catch (_) {}
              FE.go(`#/picwrite/${encodeURIComponent(proj.id)}`);
            } catch (err) {
              fail(err);
            }
          },
        }, "＋ 為本書開新看圖專案")
      ),
      projects.length
        ? h("div", { class: "pw-shelf-grid" },
            projects.map((p) => {
              const cover = p.cover_image_id ? `${API}/projects/${encodeURIComponent(p.id)}/images/${encodeURIComponent(p.cover_image_id)}/file` : "";
              return h("div", { class: "pw-book-card" },
                h("div", { class: "pw-cover-wrap", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) },
                  cover ? h("img", { src: cover, alt: p.title }) : h("span", { class: "pw-cover-empty" }, "尚無圖片")
                ),
                h("div", { class: "pw-book-body" },
                  h("div", { class: "pw-book-title" }, p.title),
                  h("div", { class: "pw-muted" }, `${p.image_count} 張圖 · ${p.story_chars || 0} 字`),
                  h("button", { class: "primary sm", type: "button", onclick: () => FE.go(`#/picwrite/${encodeURIComponent(p.id)}`) }, "開啟工作台")
                )
              );
            })
          )
        : h("div", { class: "card pw-muted" }, "尚無看圖專案，請點擊右上角「＋ 為本書開新看圖專案」。")
    );
  };
})();
