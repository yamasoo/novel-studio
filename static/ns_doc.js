/* 文件檢視／編輯（轉移計畫 §8.3 的 ns_doc.js）：從 app.js 的 docView（原 708-783）＋ localizeLabels（原 694-706）搬過來。
   對外仍然叫 window.docView(el, path, opts)：頁面檔（outline／reverse／search／shared／import 之外）與還沒搬的
   bible／tracking／illust 都是直接呼叫全域，改名會一次踩碎很多頁。
   全部改成 h() 節點；Markdown 用 FE.md.render；編輯中的未存檔狀態走 FE.dirty（換頁會跳「還沒存檔」）；
   Ctrl+S 存檔；textarea 的 keydown／input 監聽用 AbortController 綁，重畫或換頁就 abort，不留 leak。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtNum, unitCh, unitOfBook } = nsShared;
  const enc = encodeURIComponent;

  // 設定檔裡的「欄位標籤」（例如「想要：」）和正文同一個文字節點，整段對不上鍵，所以要切開來翻。
  // 只改顯示，檔案內容不動；中文介面直接略過。
  function localizeLabels(root) {
    if (!root || !FE.i18n || FE.i18n.lang === "zh-TW") return;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (w.nextNode()) nodes.push(w.currentNode);
    for (const n of nodes) {
      const m = n.nodeValue.match(/^(\s*)([^：:\n]{1,30}[：:])([\s\S]*)$/);
      if (!m) continue;
      const label = FE.i18n.tr(m[2]), rest = FE.i18n.tr(m[3]);
      const next = m[1] + label + rest;
      if (next !== n.nodeValue) n.nodeValue = next;
    }
  }

  async function docView(el, path, opts = {}) {
    const signal = opts.signal;
    const fbase = opts.base || B("");
    let f;
    try {
      f = await FE.api(fbase + "/file?path=" + enc(path), { signal });
    } catch (e) {
      el.replaceChildren(h("div", { class: "card empty" }, (e && e.message) || String(e)));
      return;
    }
    let editing = false, findings = null, editorCtrl = null;
    let fm, body;
    [fm, body] = splitFM(f.text);

    const setDirty = (on) => FE.dirty.set(on);
    const stopEditor = () => { if (editorCtrl) { editorCtrl.abort(); editorCtrl = null; } };
    // 換頁時把未存檔狀態與編輯器監聽收乾淨
    if (signal) signal.addEventListener("abort", () => { stopEditor(); setDirty(false); }, { once: true });

    const findingsCard = () => {
      if (!findings) return null;
      const items = findings["問題"] || [];
      return h("div", { class: "card" },
        h("div", { class: "card-title" },
          h("h3", {}, "檢查結果"),
          h("button", { class: "ghost sm", "data-a": "closecheck" }, "✕")),
        h("div", { class: "small muted" }, `中文字數 ${fmtNum(findings["中文字數"])}`),
        h("div", { class: "findings" }, items.length
          ? items.map((x, i) => h("div", { class: "finding", "data-i": String(i) },
            h("span", { class: "ln" }, x["行"] ? `第${x["行"]}行` : "全章"),
            h("span", {},
              h("span", { class: "badge " + (x["等級"] === "必須修" ? "b-bad" : x["等級"] === "建議修" ? "b-warn" : "") }, x["等級"]),
              " ",
              x["類型"] + "：" + x["片段"],
              h("div", { class: "muted small" }, x["建議"]))))
          : h("div", { class: "muted" }, "沒有發現問題。")),
        items.length
          ? h("button", {
            class: "sm",
            style: "margin-top:8px",
            onclick: () => Panel.openForm("deslop", {
              chapter: (() => { const m = f.path.match(/(?:^|\/)ch-?0*(\d+)|第0*(\d+)章/i); return m ? parseInt(m[1] || m[2], 10) : 1; })(),
              candidate: f.path.startsWith(LAYOUT.CANDIDATES),
            }),
          }, "請 Claude 處理")
          : null);
    };

    const render = () => {
      stopEditor();
      const prose = !!opts.prose;
      const lang = bookLang();

      const bar = h("div", { class: "doc-bar" },
        h("span", { class: "path" }, f.title || f.path),   // 內建結構顯示名稱（三幕式），不是 preset:three-act.md
        prose ? h("span", { class: "badge" }, `${fmtNum(f.chars)} ${unitCh(unitOfBook())}`) : null,
        h("span", { class: "grow" }),
        opts.copyable ? h("button", {
          class: "sm", type: "button",
          onclick: async () => {
            const text = (f.text || "").trim() || (body || "").trim();
            if (!text) return FE.toast("目前沒有可複製的內容", "err");
            try {
              if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(text);
              } else {
                const tmp = document.createElement("textarea");
                tmp.value = text;
                tmp.style.position = "fixed";
                tmp.style.opacity = "0";
                document.body.appendChild(tmp);
                tmp.select();
                document.execCommand("copy");
                tmp.remove();
              }
              FE.toast("已複製全文（" + fmtNum(text.length) + " 字）");
            } catch (e) { FE.fail(e); }
          },
        }, "複製全文") : null,
        opts.checkable ? h("button", { class: "sm", "data-a": "check" }, "檢查用語與 AI 味") : null,
        (f.readonly || opts.readonly)
          ? null
          : (editing
            ? [h("button", { class: "sm", "data-a": "cancel" }, "取消"), h("button", { class: "sm primary", "data-a": "save" }, "儲存")]
            : h("button", { class: "sm", "data-a": "edit" }, "編輯")));

      // 後端給的 fm_view 是中文顯示字（鍵→類型、值→角色、章號→第3章），這裡翻成介面語言；
      // 沒有 fm_view（存檔後重讀前、舊後端）才退回直接顯示原始的鍵與值
      const sep = (FE.i18n && FE.i18n.lang === "en") ? ": " : "：";
      // 類型值跟設定集分頁共用中文（角色、勢力…），分頁的英文是複數，這裡要單數：另查專用的鍵
      const TYPE_KEY = { "角色": "角色（類型）", "勢力": "勢力（類型）", "章綱": "章綱（類型）", "角色狀態": "角色狀態（類型）" };
      const fmVal = (k, v) => (k === "類型" && TYPE_KEY[v] ? nsShared.tx(v, TYPE_KEY[v]) : FE.t(String(v)));
      const fmPairs = f.fm_view || Object.entries(fm).filter(([, v]) => v !== "" && v !== "[]");
      const fmRow = fmPairs.length
        ? h("div", { class: "fm" },
          fmPairs.map(([k, v]) => h("span", { class: "badge", "data-i18n-skip": "" }, FE.t(String(k)) + sep + fmVal(k, v))))
        : null;

      const ta = h("textarea", {
        class: "editor" + (prose ? " prose" : ""), lang, spellcheck: "false",
      }, f.text);

      let content;
      if (editing) {
        content = ta;
      } else {
        const mdNode = FE.md.render(body);
        if (prose) mdNode.classList.add("prose");
        mdNode.setAttribute("lang", lang);
        if (prose) mdNode.setAttribute("data-i18n-skip", "");
        content = [fmRow, mdNode];
      }

      const hasMergedSec = !editing && !(f.readonly || opts.readonly) && !opts.base
        && /^(?:bible|outline)\//.test(f.path || "")
        && !String(f.path || "").startsWith((LAYOUT.REVERSE_CARDS || "outline/chapters/_reverse") + "/")
        && /^##\s*(?:併入：|Merged:|統合：|從正文反推（未併入|Derived from the text \(unmerged|本文から推定（未統合)/m.test(body || "");
      const consolidateBar = hasMergedSec
        ? h("div", { class: "alert warn", style: "margin:8px 0 12px" },
          h("span", { class: "k" }, "待整理"),
          h("span", { class: "t" }, "這份檔案尾端含有合併／未併入段落，可手動整理，或請 AI 融回上方標準欄位（覆蓋前會先備份）。"),
          h("button", {
            class: "sm primary",
            onclick: async () => {
              try {
                const job = await FE.api(B("/jobs"), {
                  method: "POST",
                  body: { action: "consolidate_entry", params: { file: f.path }, provider: Panel.prov() },
                });
                Panel.attach(job);
                const j = await waitJob(job.id);
                if (j.status === "done") { FE.toast("AI 整併完成"); FE.route(); }
                else FE.toast("AI 整併失敗，詳情看右側面板", "err");
              } catch (e) { FE.fail(e); }
            },
          }, "✨ AI 整併重複段落"))
        : null;

      el.replaceChildren(h("div", { class: "doc-wrap" + (findings ? " with-side" : "") },
        h("div", { class: "card" }, bar, consolidateBar, content),
        findingsCard()));

      if (!prose && !editing) localizeLabels(el.querySelector(".md"));
      el.querySelectorAll("[data-a]").forEach((b) => { b.onclick = () => act(b.dataset.a); });
      el.querySelectorAll(".finding").forEach((d) => {
        d.onclick = () => jump(findings["問題"][d.dataset.i]["行"]);
      });
      if (editing) {
        editorCtrl = new AbortController();
        const ctrlSignal = editorCtrl.signal;
        ta.addEventListener("keydown", (e) => {
          if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); act("save"); }
        }, { signal: ctrlSignal });
        ta.addEventListener("input", () => { setDirty(ta.value !== f.text); }, { signal: ctrlSignal });
        setDirty(ta.value !== f.text);
      }
    };

    const jump = (line) => {
      if (!line) return;
      if (!editing) { editing = true; render(); }
      const ta = el.querySelector("textarea.editor");
      const lines = ta.value.split(String.fromCharCode(10));
      let start = 0;
      for (let i = 0; i < line - 1 && i < lines.length; i++) start += lines[i].length + 1;
      ta.focus();
      ta.setSelectionRange(start, start + (lines[line - 1] || "").length);
      const lh = parseFloat(getComputedStyle(ta).lineHeight) || 24;
      ta.scrollTop = Math.max(0, (line - 4) * lh);
    };

    const act = async (a) => {
      if (a === "edit") { editing = true; render(); }
      else if (a === "cancel") { editing = false; setDirty(false); render(); }
      else if (a === "closecheck") { findings = null; render(); }
      else if (a === "check") {
        try {
          findings = await FE.api(B("/check"), { method: "POST", body: { path: f.path }, signal });
          render();
        } catch (e) { FE.fail(e); }
      } else if (a === "save") {
        const text = el.querySelector("textarea.editor").value;
        try {
          const r = await FE.api(fbase + "/file", { method: "PUT", body: { path: f.path, text, mtime: f.mtime }, signal });
          FE.toast("已儲存");
          f = await FE.api(fbase + "/file?path=" + enc(path), { signal });
          [fm, body] = splitFM(f.text);
          editing = false;
          setDirty(false);
          if (findings) findings = await FE.api(B("/check"), { method: "POST", body: { path: f.path }, signal });
          render();
          if (opts.onSaved) opts.onSaved(r);
        } catch (e) { FE.fail(e); }
      }
    };

    render();
  }

  window.docView = docView;
})();
