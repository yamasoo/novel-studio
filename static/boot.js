/* 小說工作台 啟動：store 遷移 → i18n → 資料 → 面板 → 路由（轉移計畫 §5.4、§6.3）。
   P5 換上 FE.shell 三欄外殼，index.html 的 #sidebar／#main／#panel 已刪除。
   S／api／fail／Panel／sideSearch 都是 app.js 的全域；本檔在 app.js 之後載入，抓得到。 */
"use strict";

/* 舊 localStorage 遷移進 FE.store（實際 key 以 meta fe-app 為前綴，即 novel-studio.*）。
   只在 store 還沒有值時寫，才不會蓋掉使用者後來調的狀態；壞值跳過，不影響啟動。
   i18n 與 shell 都會讀 store（語言、面板開關、寬度），所以要在 init／mount 之前跑完。 */
function migrateStore() {
  try {
    // ns_lang → lang 要趕在 FE.i18n.init 之前生效，否則英文／日文介面會退回中文
    const lang = localStorage.getItem("ns_lang");
    if (lang && FE.store.get("lang", undefined) === undefined) FE.store.set("lang", lang);

    const provider = localStorage.getItem("provider");
    if (provider !== null && FE.store.get("provider", undefined) === undefined) FE.store.set("provider", provider);

    const acts = localStorage.getItem("actsCollapsed");
    if (acts !== null && FE.store.get("actsCollapsed", undefined) === undefined) FE.store.set("actsCollapsed", acts === "1");

    const scopes = localStorage.getItem("search-scopes");
    if (scopes !== null && FE.store.get("search-scopes", undefined) === undefined) FE.store.set("search-scopes", JSON.parse(scopes));

    // 舊版面板預設收起：panelOpen 是 "1" 才算開著的，換成 shell 的 shell.off.panel。
    if (FE.store.get("shell.off.panel", undefined) === undefined) {
      FE.store.set("shell.off.panel", localStorage.getItem("panelOpen") !== "1");
    }

    if (FE.store.get("shell.w.panel", undefined) === undefined) {
      const w = parseInt(localStorage.getItem("panelW"), 10);
      if (Number.isFinite(w) && w > 0) FE.store.set("shell.w.panel", w);
    }
  } catch (e) { /* 舊值壞掉就維持預設 */ }

  // 遷移完就把舊 key 刪掉（backlog ⑬）：只在 store 已經有對應值時才刪，刪不到的一律留著，
  // 之後也不再掃（legacy.pruned 標記）。代價：日後回退到 P4 版，語言／執行者／面板寬度會回預設。
  try {
    if (FE.store.get("legacy.pruned", false)) return;
    const pairs = [
      ["lang", "ns_lang"], ["provider", "provider"], ["actsCollapsed", "actsCollapsed"],
      ["search-scopes", "search-scopes"], ["shell.off.panel", "panelOpen"], ["shell.w.panel", "panelW"],
    ];
    pairs.forEach(([key, old]) => {
      if (FE.store.get(key, undefined) !== undefined) localStorage.removeItem(old);
    });
    FE.store.set("legacy.pruned", true);
  } catch (e) { /* localStorage 不可用就留著 */ }
}

// 舊 i18n 會包住原生對話框；墊片照做，直到 P4 把頁面換成 FE.confirm／FE.modal（§6.3）。
function wrapNativeDialogs() {
  const nativeConfirm = window.confirm.bind(window);
  const nativeAlert = window.alert.bind(window);
  const nativePrompt = window.prompt.bind(window);
  window.confirm = (message) => nativeConfirm(FE.t(String(message)));
  window.alert = (message) => nativeAlert(FE.t(String(message)));
  window.prompt = (message, value) => nativePrompt(FE.t(String(message)), value);
}

/* 導覽項目：依使用頻率由上到下分成「寫作 → 產出與工具 → 工作台」。
   說明／關於／GitHub／回報問題收進左下角 nav_foot，讓主選單免捲動一覽無遺。 */
function navItems() {
  const items = [];
  if (S.book) {
    const base = "#/b/" + enc(S.book);
    items.push(
      { group: "寫作" },
      { label: "總覽", icon: "◉", href: base, page: ["b/:book", "b/:book/overview"] },
      { label: "參考知識庫", icon: "庫", href: base + "/kb", page: "b/:book/kb" },
      { label: "大綱", icon: "⌘", href: base + "/outline", page: "b/:book/outline" },
      { label: "設定集", icon: "✦", href: base + "/bible", page: "b/:book/bible" },
      { label: "章節", icon: "☰", href: base + "/chapters", page: ["b/:book/chapters", "b/:book/ch/:no"] },
      { label: "伏筆與時間線", icon: "⟲", href: base + "/tracking", page: "b/:book/tracking" },
      { group: "產出與工具" },
      { label: "插圖", icon: "✎", href: base + "/illust", page: "b/:book/illust" },
      { label: "搜尋與取代", icon: "⇋", href: base + "/replace", page: "b/:book/replace" },
      { label: "本書看圖寫稿", icon: "畫", href: base + "/picwrite", page: "b/:book/picwrite" },
      { label: "翻譯本書", icon: "文", href: base + "/translate", page: "b/:book/translate" },
      { label: "匯出", icon: "⇩", href: base + "/export", page: "b/:book/export" },
      { label: "宣傳", icon: "宣", href: base + "/promo", page: "b/:book/promo" },
      { label: "卷末體檢", icon: "△", href: base + "/drift", page: "b/:book/drift" },
      { label: "從正文建立設定", icon: "⇄", href: base + "/reverse", page: "b/:book/reverse" },
      { label: "任務紀錄", icon: "◷", href: base + "/jobs", page: "b/:book/jobs" },
      { label: "備份與還原", icon: "↺", href: base + "/backup", page: "b/:book/backup" },
      { group: "工作台" });
  }
  items.push(
    { label: "創作書架", icon: "▤", href: "#/", page: ["home", "shared", "import"] },
    { label: "場景沙盒", icon: "棋", href: "#/sandbox", page: ["sandbox", "sandbox/:id"] },
    { label: "翻譯工具箱", icon: "譯", href: "#/translate", page: ["translate", "translate/read/:id", "translate/terms/:id"] },
    { label: "圖文短篇", icon: "畫", href: "#/picwrite", page: ["picwrite", "picwrite/:id"] },
    { label: "硬體與模型現況", icon: "⚡", href: "#/runtime", page: "runtime" },
    { label: "設定", icon: "⚙", href: "#/settings", page: "settings" });
  return items;
}

(async function boot() {
  migrateStore();
  if (window.NSThemes) NSThemes.init();

  // 若由 t2x-suite Portal 帶 ?lang=... 進入，寫入本機偏好並清掉 query
  const supportedLangs = ["zh-TW", "en", "ja"];
  const urlParams = new URLSearchParams(window.location.search);
  const queryLang = urlParams.get("lang");
  if (queryLang && supportedLangs.includes(queryLang)) {
    FE.store.set("lang", queryLang);
    urlParams.delete("lang");
    const qs = urlParams.toString();
    window.history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : "") + window.location.hash);
  }
  const storedLang = FE.store.get("lang", undefined);
  const metaLang = (document.querySelector('meta[name="fe-default-lang"]') || {}).content || "";
  const i18nOpts = {
    base: "/static/locales",
    langs: [["zh-TW", "繁體中文"], ["en", "English"], ["ja", "日本語"]],
  };
  if (storedLang === undefined && metaLang && supportedLangs.includes(metaLang)) {
    i18nOpts.lang = metaLang;
  }

  // 語言檔是 fetch（非同步）；一定要在 FE.start() 之前 await，否則第一次路由會先以中文出現。
  await FE.i18n.init(i18nOpts);
  wrapNativeDialogs();

  try {
    const [cfg, acts, books] = await Promise.all([
      api("GET", "/api/config"),
      api("GET", "/api/actions"),
      api("GET", "/api/books"),
    ]);
    S.config = cfg.config;
    S.claudeFound = cfg.claude_found;
    S.suite = cfg.suite || {};
    S.actions = acts;
    S.books = books.books;
  } catch (e) {
    fail(e);
  }

  // P3：面板本體是 FE.jobs.panel（轉移計畫 §7.4）；P5 把它放進 shell 的右欄。
  await FE.md.load();

  // 前文搜尋放左欄上方：沒有書時整塊隱藏，由 renderNav() 開關。
  const searchForm = FE.h("form", {
    class: "side-search",
    onsubmit: (ev) => { ev.preventDefault(); sideSearch(ev.target.q.value); },
  }, FE.h("input", { id: "side-q", name: "q", type: "search", placeholder: "搜尋前文（Ctrl+K）" }));

  // 語言選單與執行者選單放頂列；語言選單由 FE.i18n 維護，不再寫 localStorage.ns_lang。
  const shell = FE.shell.mount({
    root: "#app",
    brand: { label: "小說工作台", mark: "書", href: "#/" },
    nav: navItems,
    panel: (el) => {
      el.append(FE.h("div", { id: "panel-actions" }), FE.h("div", { id: "panel-form" }));
      Panel.mount(el);
      return null;
    },
    panel_label: "AI",
    sizes: { panel: { min: 340, max: 900, width: 420 } },
    slots: {
      top: FE.h("div", { class: "row" },
        window.NSRuntime ? NSRuntime.topbarControls() : null,
        window.NSThemes ? NSThemes.button("btn sm") : null,
        FE.h("a", {
          id: "suite-portal-link", class: "btn sm",
          href: (S.suite && S.suite.suite_url) ? (S.suite.suite_url + "/") : "#",
          target: "t2x_portal", rel: "noopener",
          hidden: !(S.suite && S.suite.suite_url),
          "data-i18n-skip": "",
        }, "Portal ↗"),
        FE.h("a", {
          id: "suite-t2vn-link", class: "btn sm",
          href: (S.suite && S.suite.t2vn_url) ? (S.suite.t2vn_url + "/") : "#",
          target: "t2vn_studio", rel: "noopener",
          hidden: !(S.suite && S.suite.t2vn_url),
          "data-i18n-skip": "",
        }, "T2VN ↗"),
        FE.h("a", {
          id: "suite-ms-link", class: "btn sm",
          href: (S.suite && S.suite.ms_url) ? (S.suite.ms_url + "/") : "#",
          target: "manga_studio", rel: "noopener",
          hidden: !(S.suite && S.suite.ms_url),
          "data-i18n-skip": "",
        }, "Manga Studio ↗"),
        FE.i18n.select({
          id: "lang-select", class: "lang-select",
          title: "Language / 言語 / 語言", "aria-label": "Language", "data-i18n-skip": "",
        }),
        FE.h("select", { id: "prov-sel", title: "執行者" })),
      nav_head: FE.h("div", { class: "shell-nav-head" },
        FE.h("select", { id: "book-switch", title: "切換書" }),
        searchForm),
      nav_foot: FE.h("div", { class: "nav-foot-links" },
        FE.h("a", { href: "#/guide", title: "說明" }, "? ", FE.h("span", {}, "說明")),
        FE.h("a", { href: "#/about", title: "關於" }, "ⓘ ", FE.h("span", {}, "關於")),
        FE.h("a", { href: "https://github.com/yamasoo/novel-studio", target: "_blank", rel: "noopener", title: "GitHub 專案" }, "GitHub"),
        FE.h("a", { href: "https://github.com/yamasoo/novel-studio/issues/new", target: "_blank", rel: "noopener", title: "回報問題" }, "回報問題"),
        window.NSUpdate ? NSUpdate.badgeButton() : null),
    },
    start: false,
  });

  S.provider = FE.store.get("provider", null);
  if (S.provider && !provChoices().find((p) => p.id === S.provider)) S.provider = null;
  Panel.renderProv();
  Panel.renderActions();

  const provSel = document.querySelector("#prov-sel");
  if (provSel) provSel.onchange = (ev) => Panel.setProv(ev.target.value);

  // P4：PAGES 沒登記的路徑不再交給舊 route()（已刪）。fekit 在 PAGES.not_found 不存在時會自己畫 notFoundView()。
  await FE.start({ root: shell.view_el, crumbs: shell.crumbs_el });
  // FE.start 之後再 resume，避免和第一次路由的 setBook 搶
  Panel.resume().catch(() => {});
  if (window.NSUpdate) NSUpdate.check(false, { silent: true }).catch(() => {});
})();
