/* 書籍翻頁閱讀器（方案 A：原生 CSS Multi-Column 單頁／雙頁、橫排／直排、字級行距、字型、鍵盤翻頁、自動接下一章）
   純 DOM 節點（FE.h），不使用 innerHTML。 */
(function () {
  "use strict";

  const { h } = FE;
  const STORE_KEY = "bookreader.prefs";
  const LAST_KEY = "bookreader.last";

  const FONTS = [
    ["serif", "明體／宋體（襯線）", '"Noto Serif TC", "Source Han Serif TC", "PMingLiU", "Songti TC", Georgia, serif'],
    ["sans", "思源黑體／正黑", '"Noto Sans TC", "Microsoft JhengHei", "PingFang TC", system-ui, sans-serif'],
    ["kai", "標楷體（紙書古風）", '"DFKai-SB", "BiauKai", "Kaiti TC", "Noto Serif TC", serif'],
    ["round", "圓體／柔黑", '"GenSenRounded TW", "PingFang TC", "Microsoft JhengHei", sans-serif'],
    ["default", "跟隨工作台預設", "inherit"],
  ];

  const THEMES = [
    ["ivory", "象牙紙"],
    ["warm", "暖羊皮"],
    ["dark", "夜間柔黑"],
  ];

  function loadPrefs() {
    const def = { layout: "spread", writing: "horizontal", fontSize: 18, lineHeight: 1.9, font: "serif", theme: "ivory", barOpen: false, showIllust: true };
    try {
      const saved = FE.store.get(STORE_KEY);
      return Object.assign(def, saved && typeof saved === "object" ? saved : {});
    } catch (e) {
      return def;
    }
  }

  function savePrefs(p) {
    try { FE.store.set(STORE_KEY, p); } catch (e) { /* ignore */ }
  }

  function saveLast(bookId, no) {
    try {
      const m = FE.store.get(LAST_KEY) || {};
      m[bookId] = no;
      FE.store.set(LAST_KEY, m);
    } catch (e) { /* ignore */ }
  }

  function getLast(bookId) {
    try {
      const m = FE.store.get(LAST_KEY) || {};
      return m[bookId] || null;
    } catch (e) {
      return null;
    }
  }

  function stripFrontmatter(md) {
    let t = String(md || "").replace(/\r\n/g, "\n");
    if (t.startsWith("---\n")) {
      const end = t.indexOf("\n---\n", 4);
      if (end !== -1) t = t.slice(end + 5);
    }
    return t.trim();
  }

  function buildParagraphNodes(rawMd, fallbackTitle) {
    const clean = stripFrontmatter(rawMd);
    const lines = clean.split("\n");
    const nodes = [];
    let titleFound = false;
    for (const raw of lines) {
      const s = raw.trim();
      if (!s) continue;
      if (!titleFound && s.startsWith("#")) {
        titleFound = true;
        nodes.push(h("h2", { class: "br-ch-title" }, s.replace(/^#+\s*/, "")));
        continue;
      }
      if (/^[-*_]{3,}$/.test(s)) {
        nodes.push(h("hr", { class: "br-hr" }));
        continue;
      }
      if (s.startsWith("##")) {
        nodes.push(h("h3", { class: "br-sub-title" }, s.replace(/^#+\s*/, "")));
        continue;
      }
      nodes.push(h("p", { class: "br-p" }, s));
    }
    if (!titleFound && fallbackTitle) {
      nodes.unshift(h("h2", { class: "br-ch-title" }, fallbackTitle));
    }
    return nodes;
  }

  let activeCleanup = null;

  async function open(opts = {}) {
    if (activeCleanup) activeCleanup();
    const prefs = loadPrefs();
    let chs = Array.isArray(opts.chs) ? opts.chs : await FE.api(B("/chapters"));
    const readable = chs.filter((c) => c.text_file || c.candidate_file);
    if (!readable.length) {
      FE.toast("目前還沒有可閱讀的正文或候選稿", "err");
      return;
    }

    let curNo = opts.chapterNo || getLast(S.book) || readable[0].no;
    if (!readable.find((c) => c.no === curNo)) curNo = readable[0].no;
    let preferMode = opts.mode || "text"; // "text" | "candidate"

    let curPage = 0;
    let totalPages = 1;
    let stepPx = 1;
    let isVertical = prefs.writing === "vertical";
    let loading = false;
    let currentMd = "";
    let currentTitle = "";
    let currentIllustPath = null;

    const overlay = h("div", { class: "br-overlay br-theme-" + prefs.theme });
    const titleEl = h("span", { class: "br-head-title" }, "");
    const pageInfoEl = h("span", { class: "br-page-info" }, "1 / 1");
    const progFill = h("div", { class: "br-prog-fill" });

    const chSel = h("select", { class: "br-sel br-ch-sel", title: "切換章節" },
      readable.map((c) => h("option", { value: String(c.no), selected: c.no === curNo },
        `第${c.no}章 ${c.title || ""}${!c.text_file && c.candidate_file ? "（候選）" : ""}`)));

    const btnSingle = h("button", { class: "br-seg-btn", type: "button" }, "單頁");
    const btnSpread = h("button", { class: "br-seg-btn", type: "button" }, "雙頁");
    const btnHoriz = h("button", { class: "br-seg-btn", type: "button" }, "橫排");
    const btnVert = h("button", { class: "br-seg-btn", type: "button" }, "直排");

    const fontSel = h("select", { class: "br-sel", title: "字體字型" },
      FONTS.map(([id, lbl]) => h("option", { value: id, selected: prefs.font === id }, lbl)));

    const sizeVal = h("span", { class: "br-mini-val" }, `${prefs.fontSize}px`);
    const lhVal = h("span", { class: "br-mini-val" }, String(prefs.lineHeight));
    const themeSel = h("select", { class: "br-sel", title: "紙色主題" },
      THEMES.map(([id, lbl]) => h("option", { value: id, selected: prefs.theme === id }, lbl)));

    const sheet = h("div", { class: "br-sheet" });
    const spine = h("div", { class: "br-spine" });
    const viewport = h("div", { class: "br-viewport" });
    const flow = h("div", { class: "br-flow" });
    viewport.append(flow);

    const leftZone = h("button", { class: "br-nav-zone left", type: "button", title: "上一頁" }, "‹");
    const rightZone = h("button", { class: "br-nav-zone right", type: "button", title: "下一頁" }, "›");
    const footPrevBtn = h("button", { class: "br-foot-btn", type: "button" }, "← 上一頁");
    const footNextBtn = h("button", { class: "br-foot-btn", type: "button" }, "下一頁 →");
    const footHint = h("span", { class: "br-foot-hint" }, "");

    sheet.append(viewport, spine, leftZone, rightZone);

    // 版面設定預設收起來，上方只留一行（章節、標題、顯示章節圖、設定、離開）；按「Aa 版面」才展開
    const illustChk = h("input", { type: "checkbox", checked: prefs.showIllust !== false });
    const illustToggle = h("label", { class: "br-chk", title: "是否顯示本章章節插圖" }, illustChk, " 顯示章節圖");
    const barBtn = h("button", { class: "br-close-btn br-bar-toggle", type: "button", title: "顯示／收起版面設定" }, "Aa 版面");
    const controls = h("div", { class: "br-bar-group br-controls" },
        h("div", { class: "br-seg" }, btnSingle, btnSpread),
        h("div", { class: "br-seg" }, btnHoriz, btnVert),
        fontSel,
        h("div", { class: "br-stepper", title: "字級" },
          h("span", { class: "br-lbl" }, "字"),
          h("button", { type: "button", onclick: () => adjustFontSize(-1) }, "−"),
          sizeVal,
          h("button", { type: "button", onclick: () => adjustFontSize(1) }, "+")),
        h("div", { class: "br-stepper", title: "行距" },
          h("span", { class: "br-lbl" }, "距"),
          h("button", { type: "button", onclick: () => adjustLineHeight(-0.1) }, "−"),
          lhVal,
          h("button", { type: "button", onclick: () => adjustLineHeight(0.1) }, "+")),
        themeSel);
    const topBar = h("header", { class: "br-topbar" },
      h("div", { class: "br-bar-group br-bar-main" },
        chSel,
        titleEl),
      controls,
      h("div", { class: "br-bar-group br-bar-actions" },
        illustToggle,
        barBtn,
        h("button", { class: "br-close-btn", type: "button", title: "關閉閱讀模式（Esc）", onclick: () => close() }, "✕ 離開")));
    const syncBar = () => {
      controls.hidden = !prefs.barOpen;
      barBtn.classList.toggle("active", Boolean(prefs.barOpen));
      barBtn.setAttribute("aria-expanded", prefs.barOpen ? "true" : "false");
    };
    syncBar();

    const footBar = h("footer", { class: "br-footbar" },
      footPrevBtn,
      h("div", { class: "br-foot-mid" },
        pageInfoEl,
        h("div", { class: "br-prog-bar" }, progFill),
        footHint),
      footNextBtn);

    overlay.append(topBar, h("div", { class: "br-stage" }, sheet), footBar);
    document.body.append(overlay);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function fontCss() {
      const hit = FONTS.find((f) => f[0] === prefs.font) || FONTS[0];
      return hit[2];
    }

    function syncControlStates() {
      isVertical = prefs.writing === "vertical";
      btnSingle.classList.toggle("active", prefs.layout === "single");
      btnSpread.classList.toggle("active", prefs.layout === "spread");
      btnHoriz.classList.toggle("active", !isVertical);
      btnVert.classList.toggle("active", isVertical);
      sizeVal.textContent = `${prefs.fontSize}px`;
      lhVal.textContent = prefs.lineHeight.toFixed(1);
      overlay.className = `br-overlay br-theme-${prefs.theme}`;
      sheet.classList.toggle("is-spread", prefs.layout === "spread");
      sheet.classList.toggle("is-single", prefs.layout === "single");
      sheet.classList.toggle("is-vertical", isVertical);
      spine.hidden = prefs.layout !== "spread";
      if (isVertical) {
        leftZone.title = "下一頁（←）";
        rightZone.title = "上一頁（→）";
        footPrevBtn.textContent = "← 下一頁";
        footNextBtn.textContent = "上一頁 →";
        footHint.textContent = "直排右翻：← 下一頁 · → 上一頁 · 章末自動接下一章";
      } else {
        leftZone.title = "上一頁（←）";
        rightZone.title = "下一頁（→）";
        footPrevBtn.textContent = "← 上一頁";
        footNextBtn.textContent = "下一頁 →";
        footHint.textContent = "鍵盤 ← / → 翻頁 · 章末自動接下一章 · Esc 離開";
      }
    }

    function updatePageIndicator() {
      pageInfoEl.textContent = `第 ${curPage + 1} / ${totalPages} 頁`;
      const pct = totalPages > 1 ? Math.round(((curPage + 1) / totalPages) * 100) : 100;
      progFill.style.width = `${pct}%`;
    }

    function applyPagePosition(animate = true) {
      if (isVertical) {
        viewport.scrollTo({ left: -curPage * stepPx, behavior: animate ? "smooth" : "instant" });
      } else {
        flow.style.transition = animate ? "transform 0.24s cubic-bezier(.22,.61,.36,1)" : "none";
        flow.style.transform = `translate3d(${-curPage * stepPx}px, 0, 0)`;
      }
      updatePageIndicator();
    }

    function reflow(keepRatio = true, landAtEnd = false) {
      const ratio = keepRatio && totalPages > 1 ? curPage / (totalPages - 1) : 0;
      syncControlStates();

      // 套用字體／字級／行距
      flow.style.fontFamily = fontCss();
      flow.style.fontSize = `${prefs.fontSize}px`;
      flow.style.lineHeight = String(prefs.lineHeight);

      // 取得可視書頁區域精準尺寸
      const vpW = Math.max(240, Math.floor(viewport.clientWidth));
      const vpH = Math.max(200, Math.floor(viewport.clientHeight));

      if (isVertical) {
        viewport.classList.add("br-vp-vert");
        flow.style.transform = "none";
        flow.style.transition = "none";
        flow.style.columnWidth = "";
        flow.style.columnGap = "";
        flow.style.columnCount = "";
        flow.style.width = "auto";
        flow.style.minWidth = `${vpW}px`;
        flow.style.height = `${vpH}px`;
        stepPx = vpW;
        const sw = Math.max(vpW, viewport.scrollWidth);
        totalPages = Math.max(1, Math.ceil((sw - 4) / stepPx));
      } else {
        viewport.classList.remove("br-vp-vert");
        viewport.scrollLeft = 0;
        const cols = prefs.layout === "spread" && vpW >= 680 ? 2 : 1;
        const gap = cols === 2 ? 64 : 40;
        const colW = cols === 2 ? Math.floor((vpW - gap) / 2) : vpW;
        flow.style.width = `${vpW}px`;
        flow.style.minWidth = "";
        flow.style.height = `${vpH}px`;
        flow.style.columnWidth = `${colW}px`;
        flow.style.columnGap = `${gap}px`;
        flow.style.columnCount = "auto";
        flow.style.transform = "translate3d(0, 0, 0)";
        flow.style.transition = "none";
        stepPx = cols === 2 ? (colW + gap) * 2 : (colW + gap);
        const sw = Math.max(vpW, flow.scrollWidth);
        totalPages = Math.max(1, Math.ceil((sw + gap - 4) / stepPx));
      }

      if (landAtEnd) curPage = Math.max(0, totalPages - 1);
      else if (keepRatio) curPage = Math.min(totalPages - 1, Math.max(0, Math.round(ratio * (totalPages - 1))));
      else curPage = 0;

      applyPagePosition(false);
    }

    function renderChapterContent({ keepRatio = false, landAtEnd = false, announce = false } = {}) {
      const nodes = buildParagraphNodes(currentMd, currentTitle);
      if (prefs.showIllust && currentIllustPath) {
        const img = h("img", {
          src: B("/illust/image?path=" + enc(currentIllustPath) + "&w=1000"),
          alt: currentTitle || "章節插圖",
          onload: () => reflow(keepRatio, landAtEnd),
        });
        nodes.push(h("figure", { class: "br-illust" }, img));
      }
      flow.replaceChildren(...nodes);
      requestAnimationFrame(() => {
        reflow(keepRatio, landAtEnd);
        if (announce) {
          const c = readable.find((x) => x.no === curNo);
          if (c) FE.toast(`已切換至第${c.no}章${c.title ? " " + c.title : ""}`);
        }
      });
    }

    async function loadChapter(no, { landAtEnd = false, announce = false } = {}) {
      if (loading) return;
      const c = readable.find((x) => x.no === no);
      if (!c) return;
      loading = true;
      curNo = c.no;
      chSel.value = String(curNo);
      saveLast(S.book, curNo);
      const useCand = preferMode === "candidate" ? Boolean(c.candidate_file) : !c.text_file;
      const path = useCand ? c.candidate_file : c.text_file;
      titleEl.textContent = `第${c.no}章　${c.title || ""}${useCand ? "（候選稿）" : ""}`;
      flow.replaceChildren(h("div", { class: "br-loading" }, "載入章節中…"));
      try {
        const [f, ill] = await Promise.all([
          FE.api(B("/file?path=" + enc(path))),
          FE.api(B("/illust?target=" + enc("chapter:" + c.no))).catch(() => null),
        ]);
        currentMd = f.text || "";
        currentTitle = `第${c.no}章　${c.title || ""}`;
        const imgs = (ill && ill.images) || [];
        const mainObj = imgs.find((x) => x.main) || imgs[0] || null;
        currentIllustPath = mainObj ? mainObj.path : null;
        renderChapterContent({ keepRatio: false, landAtEnd, announce });
      } catch (e) {
        FE.fail(e);
      } finally {
        loading = false;
      }
    }

    function goNextPage() {
      if (loading) return;
      if (curPage < totalPages - 1) {
        curPage += 1;
        applyPagePosition(true);
        return;
      }
      const idx = readable.findIndex((x) => x.no === curNo);
      if (idx >= 0 && idx < readable.length - 1) {
        loadChapter(readable[idx + 1].no, { landAtEnd: false, announce: true });
      } else {
        FE.toast("已經是最後一章最後一頁了");
      }
    }

    function goPrevPage() {
      if (loading) return;
      if (curPage > 0) {
        curPage -= 1;
        applyPagePosition(true);
        return;
      }
      const idx = readable.findIndex((x) => x.no === curNo);
      if (idx > 0) {
        loadChapter(readable[idx - 1].no, { landAtEnd: true, announce: true });
      } else {
        FE.toast("已經是第一章第一頁了");
      }
    }

    function adjustFontSize(delta) {
      prefs.fontSize = Math.min(28, Math.max(14, prefs.fontSize + delta));
      savePrefs(prefs);
      reflow(true, false);
    }

    function adjustLineHeight(delta) {
      prefs.lineHeight = Math.round(Math.min(2.5, Math.max(1.4, prefs.lineHeight + delta)) * 10) / 10;
      savePrefs(prefs);
      reflow(true, false);
    }

    illustChk.onchange = () => {
      prefs.showIllust = illustChk.checked;
      savePrefs(prefs);
      renderChapterContent({ keepRatio: true, landAtEnd: false });
    };
    barBtn.onclick = () => { prefs.barOpen = !prefs.barOpen; savePrefs(prefs); syncBar(); reflow(true, false); };
    btnSingle.onclick = () => { prefs.layout = "single"; savePrefs(prefs); reflow(true, false); };
    btnSpread.onclick = () => { prefs.layout = "spread"; savePrefs(prefs); reflow(true, false); };
    btnHoriz.onclick = () => { prefs.writing = "horizontal"; savePrefs(prefs); reflow(true, false); };
    btnVert.onclick = () => { prefs.writing = "vertical"; savePrefs(prefs); reflow(true, false); };
    fontSel.onchange = () => { prefs.font = fontSel.value; savePrefs(prefs); reflow(true, false); };
    themeSel.onchange = () => { prefs.theme = themeSel.value; savePrefs(prefs); syncControlStates(); };
    chSel.onchange = () => loadChapter(parseInt(chSel.value, 10), { landAtEnd: false });

    leftZone.onclick = () => (isVertical ? goNextPage() : goPrevPage());
    rightZone.onclick = () => (isVertical ? goPrevPage() : goNextPage());
    footPrevBtn.onclick = () => (isVertical ? goNextPage() : goPrevPage());
    footNextBtn.onclick = () => (isVertical ? goPrevPage() : goNextPage());

    const onKeyDown = (e) => {
      if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
      if (e.key === "Escape") { e.preventDefault(); close(); return; }
      if (e.key === "ArrowRight") { e.preventDefault(); isVertical ? goPrevPage() : goNextPage(); return; }
      if (e.key === "ArrowLeft") { e.preventDefault(); isVertical ? goNextPage() : goPrevPage(); return; }
      if (e.key === "PageDown" || e.key === " ") { e.preventDefault(); goNextPage(); return; }
      if (e.key === "PageUp") { e.preventDefault(); goPrevPage(); return; }
    };
    window.addEventListener("keydown", onKeyDown);

    let resizeTimer = null;
    const onResize = () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => reflow(true, false), 120);
    };
    window.addEventListener("resize", onResize);

    function close() {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
      clearTimeout(resizeTimer);
      overlay.remove();
      document.body.style.overflow = prevOverflow;
      activeCleanup = null;
    }
    activeCleanup = close;

    syncControlStates();
    await loadChapter(curNo, { landAtEnd: false });
  }

  window.nsBookReader = { open, getLast };
})();
