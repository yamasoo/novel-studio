/* 頁面檔的共用小工具（轉移計畫 §8.3）：單一來源，不跟 app.js 各寫一份。
   本檔在 app.js 之前載入，所以 fmtTime／fmtNum／unitCh／unitOfBook 直接轉呼叫 app.js 的同名全域
   （function 宣告是 window 的屬性，const 是全域語彙綁定，兩者在後續 script 都取得到）；
   statusBadge／jobBadge 的對照表只留在這裡（app.js 的字串版已在 P4-19b 刪掉）。 */
(function () {
  "use strict";

  const { h } = window.FE;

  // app.js:71-74 的狀態 → badge class 對照表
  const STATUS_CLASS = {
    "已寫": "b-ok", "已確認": "b-info", "草稿": "b-warn", "正式": "b-ok",
    "已回收": "b-ok", "推進中": "b-info", "已埋": "b-warn", "廢棄": "",
  };

  function statusBadgeNode(s) {
    if (!s) return null;
    return h("span", { class: "badge " + (STATUS_CLASS[s] || "") }, s);
  }

  // app.js:1808-1812 的任務狀態；不認識的狀態是純文字（舊版就是 esc(s)），不是 badge
  const JOB_BADGE = {
    running: ["b-ok", "執行中"],
    done: ["", "完成"],
    error: ["b-bad", "失敗"],
    cancelled: ["b-warn", "已停止"],
  };

  function jobBadgeNode(s) {
    const hit = JOB_BADGE[s];
    if (!hit) return document.createTextNode(s == null ? "" : String(s));
    // 舊版的字串是 class="badge"（done）與 class="badge b-*"，沒有尾隨空白，這裡照留。
    return h("span", { class: hit[0] ? "badge " + hit[0] : "badge" }, hit[1]);
  }

  // [範圍 ID（studio/ids.py 的 SEARCH_SCOPES）, 顯示文字]：搜尋頁與取代頁共用單一來源
  const SEARCH_SCOPES = [
    ["manuscript", "正文"], ["candidates", "候選稿"], ["outline", "大綱與章綱"], ["bible", "設定集"], ["tracking", "追蹤"],
  ];

  window.nsShared = {
    statusBadgeNode,
    jobBadgeNode,
    SEARCH_SCOPES,
    bookPath(rest) { return "#/b/" + encodeURIComponent(S.book) + (rest || ""); },
    soft(promise, fallback) {
      return promise.catch((e) => {
        if (e && e.name === "AbortError") throw e;
        return fallback;
      });
    },
    // 轉呼叫 app.js 的實作；本檔比 app.js 先載入，所以包一層到呼叫時才解析。
    fmtTime(t) { return fmtTime(t); },
    fmtNum(n) { return fmtNum(n); },
    unitCh(unit) { return unitCh(unit); },
    unitOfBook(id) { return unitOfBook(id); },
    // 括號依介面語言：英文用半形「 (…)」，繁中、日文照舊全形「（…）」。
    // 「已翻好的片段＋括號」接起來用這個，不要做「{0}（{1}）」這種範本鍵（太泛用，會套到書的內容）。
    // 同一段中文在不同地方要不同譯法時用：繁中照原文顯示，其他語言查另一個翻譯鍵。
    // 呼叫端的元素要標 data-i18n-skip，免得原文又被當成一般文字翻一次。
    tx(zh, key) {
      const lang = window.FE && FE.i18n && FE.i18n.lang;
      return !lang || lang === "zh-TW" ? zh : FE.t(key);
    },
    paren(s) {
      return (window.FE && FE.i18n && FE.i18n.lang === "en") ? " (" + s + ")" : "（" + s + "）";
    },
    // 舊識別值（中文 ID、v2 資料夾名稱）→ 新 ID；kind 見 studio/ids.py（bible_tab、reverse_group、search_scope、import_target）。
    // 認不得的原樣回傳，交給呼叫端判斷。
    normId(kind, v) {
      if (v === null || v === undefined) return v;
      const ids = window.NS_IDS || { aliases: {}, valid: {} };
      if ((ids.valid[kind] || []).includes(v)) return v;
      const a = ids.aliases[kind] || {};
      return Object.prototype.hasOwnProperty.call(a, v) ? a[v] : v;
    },
  };
})();
