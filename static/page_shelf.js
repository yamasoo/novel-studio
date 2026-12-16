/* 書架頁（轉移計畫 §8.2.1）：從 app.js 搬 viewShelf（原 212-270）＋ DEMO_LANGS／DEMO_INTRO／renderDemoCard（272-288）
   ＋ newBookDialog（290-351）＋ spinoffDialog（353-371）＋ spinoffGenerate（373-437）。
   註冊 key 用 "home"：fekit 的 matchPage 對空路徑會用 router.home（預設 "home"）去比對
   （core.js:574「const wanted = parts.length ? parts : [router.home]」），所以 #/、#、直接開網址都落在這裡。
   **spinoffDialog 保留 window 全域**：page_outline.js:155 與 page_overview.js:89 在呼叫它（與 docView／pipeModal 同一種模式）。
   initFolder 仍留在 app.js 的 window.initFolder（書庫裡「不是小說專案」的資料夾用它開書）。
   新書對話框、骨架進度視窗全部改 FE.modal＋h 表單；attachPicker／pickPath 照舊呼叫全域（P5 才換 FE.filepicker）。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtNum, fmtTime } = nsShared;
  const enc = encodeURIComponent;

  const DEMO_LANGS = { "zh-TW": "繁體中文", en: "English", ja: "日本語" };   // i18n-skip
  const DEMO_INTRO = {
    "zh-TW": "可以先放一本示範書《退婚之後》進書架，看看各頁面長什麼樣子。示範書只是資料夾，隨時可以刪掉。",
    en: "可以先放一本示範書《The Lantern Road》進書架，看看各頁面長什麼樣子。示範書只是資料夾，隨時可以刪掉。",
    ja: "可以先放一本示範書《辺境の薬師と竜の約束》進書架，看看各頁面長什麼樣子。示範書只是資料夾，隨時可以刪掉。",
  };

  function renderDemoCard(card) {
    if (!card) return;
    let lang = (FE.i18n && FE.i18n.lang) || "zh-TW";
    if (!DEMO_INTRO[lang]) lang = "zh-TW";
    const langSel = h("select", { id: "demo-lang" }, Object.keys(DEMO_INTRO).map((l) =>
      h("option", { value: l, selected: l === lang }, DEMO_LANGS[l])));
    const addBtn = h("button", { id: "add-demo" }, "加入示範書");
    card.replaceChildren(
      h("h3", {}, "第一次使用？"),
      h("p", { class: "muted" }, DEMO_INTRO[lang]),
      h("div", { class: "row" }, langSel, addBtn));
    langSel.onchange = (ev) => {
      lang = ev.target.value;
      renderDemoCard(card);
    };
    addBtn.onclick = async () => {
      try {
        await FE.api("/api/demo", { method: "POST", body: { lang } });
        FE.toast("已加入示範書");
        FE.route();
      } catch (e) { FE.fail(e); }
    };
  }

  function newBookDialog() {
    const others = (S.books || []).map((b) => h("option", { value: b.name }, b.title || b.name));
    const nameInput = h("input", { type: "text", id: "nb-name", placeholder: "例如：退婚之後" });
    const langSel = h("select", { id: "nb-lang" },
      h("option", { value: "zh-TW" }, "繁體中文"), h("option", { value: "en" }, "English"), h("option", { value: "ja" }, "日本語"));
    const ideaArea = h("textarea", { id: "nb-idea", rows: "2", placeholder: "一句話就好，訪談會接著問" });
    const refSel = h("select", { id: "nb-ref" }, h("option", { value: "" }, "（不參考）"), others);
    const kbModeSel = h("select", { id: "nb-kb-mode", style: "width:auto" },
      h("option", { value: "mount" }, "掛載（唯讀）"),
      h("option", { value: "clone" }, "Clone 進本書"));
    const kbChecks = new Map();
    const kbListBox = h("div", {
      id: "nb-kbs",
      style: "max-height:140px;overflow-y:auto;display:flex;flex-direction:column;gap:4px;padding:6px 8px;border:1px solid var(--line);border-radius:6px",
    }, h("span", { class: "muted small" }, "載入中…"));
    const genBox = h("input", { type: "checkbox", id: "nb-gen" });
    const hint = h("p", { class: "muted small", id: "nb-mode-hint" });
    const errBox = h("div", { class: "alert warn", id: "nb-err", style: "display:none;margin-top:8px" });
    const genRow = h("label", { class: "f", id: "nb-gen-row" }, genBox, " 順便產生故事骨架草稿（用上面的參考書，1–2 分鐘；不會自動套用）");
    const goBtn = h("button", { class: "primary", id: "nb-go" }, "開始開書");

    const close = FE.modal({
      title: "開新書",
      body: [
        h("label", { class: "f" }, h("span", {}, "書名（也是資料夾名稱）"), nameInput),
        h("label", { class: "f" }, h("span", {}, "一句話構想（選填）"), ideaArea),
        h("label", { class: "f" }, h("span", {}, "寫作語言"), langSel),
        h("details", { id: "nb-adv" },
          h("summary", {}, "進階選項"),
          h("label", { class: "f" }, h("span", {}, "參考書（選填；用骨架直接開書時必選）"), refSel),
          h("p", { class: "muted small" }, "只沿用參考書的文風指標與章節結構（數字），不會帶入名字或情節。"),
          genRow,
          h("div", { class: "f", style: "margin-top:8px" },
            h("div", { class: "row", style: "justify-content:space-between;align-items:center;margin-bottom:4px" },
              h("span", {}, "從 Chat Studio 掛載或 Clone 知識庫"),
              kbModeSel),
            kbListBox),
          h("p", { class: "muted small" }, "「掛載」直接唯讀共用 Chat Studio 索引（零複製）；「Clone」完整複製一份進本書獨立維護。"),
          h("label", { class: "f" }, h("span", {}, "開書方式")),
          h("div", { class: "seg compact", id: "nb-mode" },
            h("label", {}, h("input", { type: "radio", name: "nb-mode", value: "interview", checked: true }), h("span", {}, "開書訪談（推薦）")),
            h("label", {}, h("input", { type: "radio", name: "nb-mode", value: "skeleton" }), h("span", {}, "用參考書骨架直接開書"))),
          hint),
        errBox,
      ],
      foot: (done) => [
        h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
        goBtn,
      ],
    });

    // P5 起改讀 FE.i18n，不再寫入舊的 ns_lang 偏好。
    const ul = FE.i18n && FE.i18n.lang;
    if (ul) langSel.value = ul;
    nameInput.focus();
    FE.api("/api/kb/cs").then((res) => {
      const list = (res && res.cs_kbs) || [];
      if (!list.length) {
        kbListBox.replaceChildren(h("span", { class: "muted small" }, "（無）"));
        return;
      }
      kbListBox.replaceChildren(...list.map((ck) => {
        const cb = h("input", { type: "checkbox", value: ck.id });
        kbChecks.set(ck.id, cb);
        return h("label", { class: "cb", style: "margin:0;align-items:center;gap:6px" },
          cb,
          h("span", { "data-i18n-skip": "" }, ck.name),
          h("span", { class: "muted small" }, ck.indexed ? `（${ck.files} 檔 · ${ck.chunks} 段）` : "（尚未索引）"));
      }));
    }).catch(() => {
      kbListBox.replaceChildren(h("span", { class: "muted small" }, "（無）"));
    });
    const showErr = (msg) => {
      if (!msg) { errBox.style.display = "none"; errBox.textContent = ""; return; }
      errBox.style.display = "";
      errBox.textContent = FE.t(msg);
    };
    const syncMode = () => {
      const mode = close.el.querySelector('input[name="nb-mode"]:checked').value;
      const skeleton = mode === "skeleton";
      const needApi = skeleton || genBox.checked;
      genRow.style.display = skeleton ? "none" : "";
      hint.textContent = skeleton
        ? FE.t("需要選一本參考書。會先產生骨架（約 1–2 分鐘），然後直接寫入 CLAUDE.md、故事核心、全書大綱與卷綱，跳過開書訪談；骨架沒提到的欄位會標「待補」。")
        : FE.t("建立後直接在右側面板問兩輪（題目有選項，點就好）。上面也可以順便產生一份骨架草稿，但草稿不會自動套用。");
      goBtn.textContent = skeleton ? FE.t("建立並用骨架開書") : FE.t("開始開書");
      if (needApi && Panel.isClaude()) {
        showErr("用參考書產生骨架需要 API 執行者，請先在右側面板切到 API 執行者（不能用 Claude Code）。");
        goBtn.disabled = skeleton;
      } else {
        showErr("");
        goBtn.disabled = false;
      }
    };
    close.el.querySelectorAll('input[name="nb-mode"]').forEach((r) => { r.onchange = syncMode; });
    genBox.onchange = syncMode;
    syncMode();

    goBtn.onclick = async () => {
      const name = nameInput.value;
      const lang = langSel.value;
      const ref = refSel.value;
      const cs_kbs = Array.from(kbChecks.entries()).filter(([, cb]) => cb.checked).map(([id]) => id);
      const cs_kb_mode = kbModeSel.value;
      const mode = close.el.querySelector('input[name="nb-mode"]:checked').value;
      const gen = mode !== "skeleton" && genBox.checked;
      const idea = ideaArea.value;
      if (mode === "skeleton" && !ref) { showErr("用骨架直接開書要先選一本參考書"); return; }
      if ((mode === "skeleton" || gen) && Panel.isClaude()) {
        showErr("用參考書產生骨架需要 API 執行者，請先在右側面板切到 API 執行者（不能用 Claude Code）。");
        return;
      }
      showErr("");
      goBtn.disabled = true;
      const origLabel = goBtn.textContent;
      goBtn.textContent = FE.t("建立中…");
      try {
        const r = await FE.api("/api/books", { method: "POST", body: { name, idea, lang, provider: Panel.prov(), ref, mode, cs_kbs, cs_kb_mode } });
        S.books = (await FE.api("/api/books")).books;
        close();
        if (mode === "skeleton") {
          // 不要先跳書頁：那會短暫顯示「不是小說專案」的兩個按鈕，看起來像又要開一次訪談。
          spinoffGenerate(r.id, ref, idea, { apply: true });
          return;
        }
        FE.go("#/b/" + enc(r.id));
        if (r.job) Panel.attach(r.job);
        Panel.toggle(true);
        S.justCreated = r.id;
        S.setupJob = r.job ? r.job.id : null;
        if (r.seeded && r.seeded.length) FE.toast("已沿用參考書的文風指標與章節結構");
        if (gen && ref) spinoffGenerate(r.id, ref, idea);
        else if (gen && !ref) FE.toast("要先選一本參考書", "err");
      } catch (e) {
        goBtn.disabled = false;
        goBtn.textContent = origLabel;
        showErr((e && e.message) ? e.message : String(e));
      }
    };
  }

  function spinoffDialog() {
    if (!S.book) return;
    const others = (S.books || []).filter((b) => b.name !== S.book);
    if (!others.length) { FE.toast("書庫裡沒有其他書可以參考", "err"); return; }
    const refSel = h("select", { id: "sp-ref" }, others.map((b) => h("option", { value: b.name }, b.title || b.name)));
    const noteArea = h("textarea", { id: "sp-note", rows: "2", placeholder: "例如：換成校園背景、主角改成女性" });
    const applyBox = h("input", { type: "checkbox", id: "sp-apply" });
    const needApi = Panel.isClaude();
    const spErr = needApi
      ? h("div", { class: "alert warn", id: "sp-err", style: "margin-top:8px" },
        "用參考書產生骨架需要 API 執行者，請先在右側面板切到 API 執行者（不能用 Claude Code）。")
      : null;
    const goBtn = h("button", { class: "primary", id: "sp-go", disabled: needApi }, "產生骨架");
    const close = FE.modal({
      title: "用參考書產生故事骨架",
      body: [
        h("p", { class: "muted small" }, "只沿用參考書的抽象特徵（文風、結構、視角、章節節奏），不會帶入名字或情節。請只用你自有或公有領域的作品。"),
        h("label", { class: "f" }, h("span", {}, "參考書"), refSel),
        h("label", { class: "f" }, h("span", {}, "補充要求（選填）"), noteArea),
        h("label", { class: "cb" }, applyBox, " 重套骨架到這本書：只補缺少的檔案、不覆蓋既有內容（不再只產生草稿）"),
        h("p", { class: "muted small" }, "用右側目前的執行者生（約 3 次呼叫、1–2 分鐘）。Claude Code 不行，要先切成 API 執行者。"),
        spErr,
      ],
      foot: (done) => [
        h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
        goBtn,
      ],
    });
    goBtn.onclick = () => {
      if (Panel.isClaude()) return;
      const ref = refSel.value, note = noteArea.value;
      close();
      if (applyBox.checked) spinoffGenerate(S.book, ref, note, { apply: true, fill_missing: true });
      else spinoffGenerate(S.book, ref, note);
    };
  }

  async function spinoffGenerate(id, source, note, opts) {
    const o = opts || {};
    const applyMode = !!o.apply;
    const fillMissing = applyMode && !!o.fill_missing;
    const t0 = Date.now();
    let background = false;
    const stageEl = h("b", { id: "sp-stage" }, "排隊中…");
    const elapsedEl = h("span", { class: "muted small", id: "sp-elapsed" }, FE.t("已 {0} 秒", 0));
    const bgBtn = applyMode ? null : h("button", { id: "sp-bg" }, "背景執行");
    const close = FE.modal({
      title: "正在產生故事骨架",
      body: [
        h("p", { class: "muted small" }, `用《${source}》的文風指紋與結構 DNA 產生；約 1–2 分鐘（大書量指紋會久一點）。`),
        h("p", {}, stageEl, " ", elapsedEl),
        h("p", { class: "muted small" }, applyMode
          ? (fillMissing
            ? "正在把骨架補進缺少的檔案，請稍待…完成後只會補上缺少的檔案，既有內容不會被覆蓋。"
            : "正在建立專案，請稍待…完成後會直接寫入設定與大綱。")
          : ["這個視窗可以留著看進度；草稿會寫到 ", h("code", {}, "candidates/spinoff/"), "，不會自動套用。"]),
        bgBtn ? h("div", { class: "row" }, h("span", { class: "grow" }), bgBtn) : null,
      ],
      foot: () => [],
    });
    if (bgBtn) bgBtn.onclick = () => { background = true; close(); };
    const alive = () => !!document.querySelector("#sp-stage");
    const setStage = (s) => { const el = document.querySelector("#sp-stage"); if (el) el.textContent = s; };
    const tick = setInterval(() => {
      const el = document.querySelector("#sp-elapsed");
      if (el) el.textContent = FE.t("已 {0} 秒", Math.floor((Date.now() - t0) / 1000));
    }, 500);
    try {
      const start = await FE.api("/api/books/" + enc(id) + "/spinoff", {
        method: "POST",
        body: { source, note, provider: Panel.prov(), apply: applyMode, ...(applyMode ? { fill_missing: fillMissing } : {}) },
      });
      setStage(start.stage || "執行中…");
      let st = { status: "running" };
      while (st.status === "running") {
        await new Promise((r) => setTimeout(r, 1200));
        if (!alive()) background = true;   // 視窗被關掉（按背景或點外面）就不要再彈結果視窗
        st = await FE.api("/api/books/" + enc(id) + "/spinoff/" + enc(start.task));
        setStage(st.stage || "執行中…");
      }
      clearInterval(tick);
      if (!alive()) background = true;
      if (background) {
        if (st.status === "error") FE.toast(`骨架沒有產生：${st.error || "未知錯誤"}`, "err");
        else if (applyMode) { if (S.book === id) FE.route(); FE.toast(fillMissing ? "已把骨架補進缺少的檔案" : "已用骨架開書"); }
        else { FE.route(); FE.toast("骨架草稿已產生"); }
        return;
      }
      const r = st.result || {};
      const bad = (r.guard && r.guard.name_hits) || [];
      if (st.status === "error") {
        const retryBtn = h("button", { class: "primary", id: "sp-retry" }, "重試");
        const c2 = FE.modal({
          title: "產生失敗",
          body: [
            h("p", { style: "color:#b45309" }, st.error || "未知錯誤"),
            h("p", { class: "muted small" }, "可以按「重試」再跑一次；一直失敗的話，把右側執行者換成另一個 API 模型再試。"),
          ],
          foot: (done) => [
            h("span", { class: "grow" }),
            h("button", { class: "btn", type: "button", onclick: () => done(false) }, "知道了"),
            retryBtn,
          ],
        });
        retryBtn.onclick = () => { c2(); spinoffGenerate(id, source, note, opts); };
        FE.toast("骨架沒有產生", "err");
        return;
      }
      if (applyMode) {
        const applied = r.applied || {};
        const files = applied.files || [];
        const skipped = applied.skipped || [];
        FE.go("#/b/" + enc(id));
        FE.modal({
          title: fillMissing ? "已把骨架補進缺少的檔案" : "已用骨架開書",
          body: [
            h("p", { class: "muted small" }, files.length
              ? `${fillMissing ? "已補進" : "已寫入"} ${files.length} 個檔案：${files.join("、")}。`
              : (fillMissing ? "沒有缺少的檔案要補。" : "已寫入設定與大綱。")),
            skipped.length ? h("p", { class: "muted small", style: "color:#b45309" }, `略過既有 ${skipped.length} 檔：${skipped.join("、")}`) : null,
            bad.length ? h("p", { class: "muted small", style: "color:#b45309" }, `護欄：有名字和參考書重複（${bad.join("、")}），請手動改掉。`) : null,
            h("p", { class: "muted small" }, "目標讀者、平台、篇幅、讀者契約等骨架沒提到的欄位已標「待補」，可在「設定 → 故事核心」補；章綱請用「卷先行 → 排這一卷的章綱」。"),
          ],
          foot: (done) => [
            h("span", { class: "grow" }),
            h("button", { class: "btn btn-primary", type: "button", onclick: () => { done(true); FE.route(); } }, "進入這本書"),
          ],
        });
        FE.route();
        FE.toast(fillMissing ? "已把骨架補進缺少的檔案" : "已用骨架開書");
        return;
      }
      const previewMd = FE.md.render(r.preview || "");
      FE.modal({
        title: "故事骨架草稿",
        body: [
          h("p", { class: "muted small" }, ["已寫到 ", h("code", {}, r.draft || ""), "。這只是草稿，不會改動設定或大綱；滿意再手動貼進「設定」與「大綱」。"]),
          bad.length ? h("p", { class: "muted small", style: "color:#b45309" }, `護欄：有名字和參考書重複（${bad.join("、")}），請手動改掉。`) : null,
          previewMd,
        ],
        foot: (done) => [
          h("span", { class: "grow" }),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => { done(true); FE.route(); } }, "知道了"),
        ],
      });
      FE.route();
      FE.toast(bad.length ? "骨架生成了，但有撞名要處理" : "骨架草稿已產生", bad.length > 0 ? "err" : undefined);
    } catch (e) { clearInterval(tick); FE.fail(e); }
  }

  async function render(ctx) {
    const signal = ctx.signal;
    const data = await FE.api("/api/books", { signal });
    S.books = data.books;

    if (!data.library) {
      const libInput = h("input", { type: "text", id: "lib-path", value: data.suggested || "" });
      const okBtn = h("button", { class: "primary", id: "lib-ok" }, "使用這個資料夾");
      ctx.view(
        h("div", { class: "page-head" },
          h("div", {}, h("h1", {}, "歡迎使用小說工作台"), h("div", { class: "sub" }, "先選一個資料夾當「書庫」"))),
        h("div", { class: "card" },
          h("p", {}, "書庫是放所有小說專案的資料夾，每本書是裡面的一個子資料夾；共用庫和插圖也會放在這裡。工作台程式和書庫是分開的，更新或重新下載工作台都不會動到你的書。"),
          h("label", { class: "f" }, h("span", {}, "書庫資料夾"), libInput),
          h("div", { class: "muted small", style: "margin:-6px 0 12px" },
            data.suggested_exists ? "這個資料夾已經存在，裡面的書會出現在書架上。" : "資料夾不存在時會自動建立。",
            "之後可以在「設定」改。"),
          h("div", { class: "row" }, okBtn)));
      attachPicker(libInput, { mode: "dir", title: "選擇書庫資料夾" });
      okBtn.onclick = async () => {
        const p = libInput.value.trim();
        if (!p) return FE.toast("請選擇資料夾", "err");
        try { await FE.api("/api/config", { method: "POST", body: { library: p, create_library: true } }); FE.route(); } catch (e) { FE.fail(e); }
      };
      return;
    }

    if (!data.exists) {
      const mkBtn = h("button", { class: "primary", id: "mk-lib" }, "建立這個資料夾");
      ctx.view(
        h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "書架"), h("div", { class: "sub" }, "還沒有書庫資料夾"))),
        h("div", { class: "card" },
          h("p", {}, "書庫是放所有小說專案的資料夾，每本書是裡面的一個子資料夾。目前設定的位置："),
          h("p", {}, h("code", {}, data.library || "（未設定）")),
          h("div", { class: "row" },
            mkBtn,
            h("button", { onclick: () => FE.go("#/settings") }, "改用其他位置"))));
      mkBtn.onclick = async () => {
        try { await FE.api("/api/config", { method: "POST", body: { create_library: true } }); FE.route(); } catch (e) { FE.fail(e); }
      };
      return;
    }

    const books = data.books.filter((b) => b.is_book && !b.needs_migration);
    const others = data.books.filter((b) => !b.is_book);
    const oldBooks = data.books.filter((b) => b.needs_migration);
    const newCard = h("div", { class: "card book new", id: "new-book", onclick: newBookDialog },
      h("div", { class: "plus" }, "＋"), h("div", {}, "開新書"), h("div", { class: "muted small" }, "可參考另一本書"));
    const demoCard = books.length ? null : h("div", { class: "card", style: "margin-top:16px", id: "demo-card" });

    let viewMode = FE.store.get("shelf.view", "grid") === "list" ? "list" : "grid";
    const coverUrl = (b) => b.cover
      ? `/api/books/${enc(b.id)}/illust/image?path=${enc(b.cover)}&v=${b.cover_mtime || 0}`
      : "";

    const renderGrid = () => h("div", { class: "shelf" },
      books.map((b) => {
        const cov = coverUrl(b);
        return h("div", { class: "card book", onclick: () => FE.go("#/b/" + enc(b.id)) },
          h("div", { class: "book-top" },
            cov
              ? h("img", { class: "book-cover", src: cov, alt: b.name, loading: "lazy" })
              : h("div", { class: "book-cover empty" }, (b.name || "書").slice(0, 6)),
            h("div", { class: "book-info" },
              h("div", { class: "title" }, b.name),
              h("div", { class: "hook" }, b.hook || "（還沒有一句話鉤子）")
            )
          ),
          h("div", { class: "meta" },
            h("span", {}, `已寫 ${b.chapters_written} 章`),
            h("span", {}, `${fmtNum(b.chars)} ${unitCh(b.unit)}`),
            b.pending_candidates ? h("span", { class: "badge b-accent" }, `${b.pending_candidates} 份候選稿`) : null),
          h("div", { class: "meta" }, `更新於 ${fmtTime(b.updated) || "—"}`));
      }),
      newCard);

    const renderList = () => h("div", { class: "nt-list" },
      books.map((b) => {
        const cov = coverUrl(b);
        return h("div", { class: "nt-list-row", style: "cursor:pointer", onclick: () => FE.go("#/b/" + enc(b.id)) },
          cov
            ? h("img", { class: "nt-list-thumb", src: cov, alt: b.name, loading: "lazy" })
            : h("div", { class: "nt-list-thumb" }, "書"),
          h("div", { class: "nt-list-main" },
            h("div", { class: "nt-card-title", style: "-webkit-line-clamp:1" }, b.name),
            h("div", { class: "nt-card-sub" }, b.hook || "（還沒有一句話鉤子）")
          ),
          h("div", { class: "muted small", style: "white-space:nowrap" }, `已寫 ${b.chapters_written} 章 · ${fmtNum(b.chars)} ${unitCh(b.unit)}`),
          b.pending_candidates ? h("span", { class: "badge b-accent" }, `${b.pending_candidates} 份候選稿`) : null,
          h("span", { class: "muted small", style: "white-space:nowrap" }, fmtTime(b.updated) || "—"),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: (e) => { e.stopPropagation(); FE.go("#/b/" + enc(b.id)); } }, "進入")
        );
      })
    );

    const shelvesHost = h("div", {}, viewMode === "list" ? renderList() : renderGrid());
    const segGridBtn = h("button", { type: "button", class: viewMode === "grid" ? "active" : "" }, "網格（卡片）");
    const segListBtn = h("button", { type: "button", class: viewMode === "list" ? "active" : "" }, "列表（清單）");
    const setViewMode = (m) => {
      viewMode = m;
      FE.store.set("shelf.view", m);
      segGridBtn.classList.toggle("active", m === "grid");
      segListBtn.classList.toggle("active", m === "list");
      shelvesHost.replaceChildren(m === "list" ? renderList() : renderGrid());
    };
    segGridBtn.onclick = () => setViewMode("grid");
    segListBtn.onclick = () => setViewMode("list");
    const shelves = shelvesHost;

    // 舊格式（v2：中文資料夾名稱）的書：要先轉換才能開
    const oldNode = oldBooks.length
      ? h("div", { class: "alert warn", style: "margin-bottom:14px; display:block" },
        h("div", {}, h("span", { class: "k" }, "需要轉換格式"),
          h("span", { class: "t" }, "這幾本書是舊版的資料夾格式，轉換成新格式後才能開啟。轉換前會先整本備份，內容不會改動。")),
        h("div", { class: "row", style: "margin-top:8px" },
          oldBooks.map((o) => [
            h("span", { class: "badge" }, o.name),
            h("button", { class: "sm", onclick: () => migrateDialog(o.id) }, "轉換"),
          ])))
      : null;
    const sharedNode = data.shared_needs_migration
      ? h("div", { class: "alert warn", style: "margin-bottom:14px" },
        h("span", { class: "k" }, "共用資料夾需要轉換"),
        h("span", { class: "t" }, "書庫裡的「_共用」要改名成「_shared」，共用文風、章節結構與作者偏好才看得到。"),
        h("button", { class: "sm", onclick: migrateShared }, "轉換"))
      : null;

    const othersNode = others.length
      ? [h("hr", { class: "sep" }),
        h("div", { class: "muted small" }, "書庫裡還有這些資料夾（沒有 CLAUDE.md，不是小說專案）："),
        h("div", { class: "row", style: "margin-top:6px" },
          others.map((o) => [
            h("span", { class: "badge" }, o.name),
            h("button", { class: "sm", onclick: () => initFolder(o.id) }, "在這裡開書"),
          ]))]
      : null;

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, `創作書架（${books.length}）`),
          h("div", { class: "sub" }, `${books.length} 本書　·　書庫：`, h("code", {}, data.library))),
        h("div", { class: "row nt-tight" },
          h("div", { class: "nt-seg" }, segGridBtn, segListBtn),
          h("button", { class: "btn btn-primary", type: "button", onclick: newBookDialog }, "＋ 開新書"),
          h("button", { class: "btn", type: "button", onclick: () => FE.go("#/import") }, "＋ 匯入舊稿"),
          h("button", { class: "btn", type: "button", onclick: () => FE.go("#/shared") }, "❖ 共用庫"),
          h("button", { class: "btn", type: "button", onclick: () => FE.go("#/guide") }, "使用說明"))),
      S.claudeFound
        ? null
        : h("div", { class: "alert warn", style: "margin-bottom:14px" },
          h("span", { class: "k" }, "找不到 Claude Code"),
          h("span", { class: "t" }, "按鈕會無法執行。請安裝 Claude Code，或到設定填入 claude 的路徑。"),
          h("button", { class: "sm", onclick: () => FE.go("#/settings") }, "設定")),
      sharedNode,
      oldNode,
      shelves,
      demoCard,
      othersNode);

    newCard.onclick = newBookDialog;
    if (demoCard) renderDemoCard(demoCard);
  }

  // ---------------------------------------------------------------------------
  // 格式移轉：先試跑列出要做什麼，作者確認後才轉換
  // ---------------------------------------------------------------------------
  async function migrateDialog(id) {
    let plan;
    try { plan = await FE.api("/api/books/" + enc(id) + "/migrate", { method: "POST", body: { dry_run: true } }); } catch (e) { return FE.fail(e); }
    if (plan.status === "skipped") { FE.toast("這本書已經是新格式"); return FE.route(); }
    const stats = Object.entries(plan.stats || {}).map(([k, v]) => k + " " + v).join("、");
    const goBtn = h("button", { class: "primary", id: "mg-go" }, "開始轉換");
    const close = FE.modal({
      title: FE.t("轉換「{0}」", id),
      body: [
        h("p", { class: "muted small" }, "會先把整本書壓縮備份到 .studio/migrate/，再搬動資料夾、改檔名；正文與設定的內容不會改動。轉換前後會比對下面的統計，對不上就自動還原。"),
        (plan.steps || []).map((st) => h("div", { style: "margin-top:8px" },
          h("b", {}, st.title),
          h("ul", { class: "small" }, (st.changes || []).map((c) => h("li", {}, c))))),
        (plan.library || []).length ? h("div", { style: "margin-top:8px" }, h("b", {}, "書庫共用資料夾"),
          h("ul", { class: "small" }, plan.library.map((c) => h("li", {}, c)))) : null,
        h("p", { class: "muted small", style: "margin-top:8px" }, FE.t("內容統計：{0}", stats)),
      ],
      foot: (done) => [
        h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
        goBtn,
      ],
    });
    goBtn.onclick = async () => {
      goBtn.disabled = true;
      let r;
      try { r = await FE.api("/api/books/" + enc(id) + "/migrate", { method: "POST", body: {} }); } catch (e) { goBtn.disabled = false; return FE.fail(e); }
      close();
      if (r.status === "done") FE.toast(FE.t("已轉換「{0}」；備份在 {1}", id, r.backup));
      else if (r.status === "skipped") FE.toast("這本書已經是新格式");
      else FE.toast(FE.t("轉換失敗，已還原：{0}", r.message || ""), "err");
      FE.route();
    };
  }

  async function migrateShared() {
    try {
      const r = await FE.api("/api/library/migrate", { method: "POST", body: {} });
      FE.toast(FE.t("共用資料夾已轉換：{0}", (r.library || []).join("、")));
    } catch (e) { return FE.fail(e); }
    FE.route();
  }

  window.spinoffDialog = spinoffDialog;
  nsPage("home", "shelf", { clearBook: true }, render);
})();
