/* 進階搜尋與取代（#/b/:book/replace）：正文、候選稿、大綱、設定集、追蹤一起找，
   先預覽每一處會變成什麼、逐處勾選，再取代；每次取代都可以復原（只還原之後沒再被改過的檔案）。 */
(function () {
  "use strict";

  const { h } = FE;
  const SCOPES = [["manuscript", "正文"], ["candidates", "候選稿"], ["outline", "大綱與章綱"], ["bible", "設定集"], ["tracking", "追蹤"]];

  const fmtTime = (t) => {
    const d = new Date(t * 1000);
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`;
  };

  async function render(ctx) {
    const signal = ctx.signal;
    const saved = FE.store.get("replace-opts", {}) || {};
    const findIn = h("input", { type: "text", placeholder: "要找的文字，例如：米拉", value: ctx.query.q || saved.find || "", style: "flex:1;min-width:220px" });
    const replIn = h("input", { type: "text", placeholder: "取代為（留空＝刪掉）", value: saved.replace || "", style: "flex:1;min-width:220px" });
    const scopeBoxes = SCOPES.map(([k, l]) => {
      const box = h("input", { type: "checkbox", value: k, checked: (saved.scopes || ["manuscript", "candidates", "outline", "bible"]).includes(k) });
      return [box, h("label", { class: "cb", style: "margin:0" }, box, " " + l)];
    });
    const regexBox = h("input", { type: "checkbox", checked: Boolean(saved.regex) });
    const looseBox = h("input", { type: "checkbox", checked: Boolean(saved.loose) });
    const caseBox = h("input", { type: "checkbox", checked: saved.case === false });
    const previewBtn = h("button", { class: "primary", type: "submit" }, "預覽");
    const applyBtn = h("button", { class: "primary", type: "button", disabled: true }, "取代勾選的位置");
    const resultEl = h("div", { id: "rp-result" });
    const historyEl = h("div", {});

    const opts = () => ({
      find: findIn.value, replace: replIn.value,
      scopes: scopeBoxes.filter(([b]) => b.checked).map(([b]) => b.value),
      regex: regexBox.checked, loose: looseBox.checked && !regexBox.checked, case: !caseBox.checked,
    });
    const syncOpts = () => { looseBox.disabled = regexBox.checked; };
    regexBox.addEventListener("change", syncOpts);
    syncOpts();

    let preview = null;          // 最近一次預覽（套用時要用同一組條件）
    const picks = new Map();     // 路徑 → Set(勾選的第幾處)

    const countPicked = () => [...picks.values()].reduce((n, s) => n + s.size, 0);
    const syncApply = () => {
      const n = countPicked();
      applyBtn.disabled = !n;
      applyBtn.textContent = n ? `取代勾選的 ${n} 處` : "取代勾選的位置";
    };

    function matchNode(file, m) {
      const box = h("input", { type: "checkbox", checked: picks.get(file.path).has(m.i) });
      box.addEventListener("change", () => {
        const s = picks.get(file.path);
        if (box.checked) s.add(m.i); else s.delete(m.i);
        syncApply();
        fileBox.update();
      });
      const fileBox = file._box;
      return h("label", { class: "rp-match" }, box,
        h("span", { class: "rp-ctx", lang: bookLang(), "data-i18n-skip": "" },
          (m.pre ? "…" : "") + m.before,
          h("del", {}, m.old),
          h("ins", {}, m.new || "（刪除）"),
          m.after + (m.post ? "…" : "")));
    }

    function fileCard(file) {
      picks.set(file.path, new Set(file.matches.map((m) => m.i)));
      const all = h("input", { type: "checkbox", checked: true, title: "這個檔案全部勾選／取消" });
      file._box = {
        update: () => {
          const n = picks.get(file.path).size;
          all.checked = n === file.matches.length;
          all.indeterminate = n > 0 && n < file.matches.length;
        },
      };
      const list = h("div", { class: "rp-list" });
      all.addEventListener("change", () => {
        picks.set(file.path, new Set(all.checked ? file.matches.map((m) => m.i) : []));
        list.querySelectorAll("input[type=checkbox]").forEach((b) => { b.checked = all.checked; });
        syncApply();
      });
      list.replaceChildren(...file.matches.map((m) => matchNode(file, m)));
      const label = SCOPES.find(([k]) => k === file.scope);
      const title = file.kind === "chapter" ? `第${file.no}章　${file.title}` : file.path;
      return h("div", { class: "card", style: "margin-bottom:10px;padding:10px 14px" },
        h("div", { class: "row" },
          h("label", { class: "cb", style: "margin:0" }, all,
            file.scope === "manuscript" ? null : h("span", { class: "badge" }, label ? label[1] : file.scope),
            " ", h("b", {}, title)),
          h("span", { class: "grow" }),
          h("span", { class: "muted small" }, `${file.count} 處`)),
        list);
    }

    async function runPreview() {
      const o = opts();
      if (!o.find) { FE.toast("請輸入要找的文字", "warn"); findIn.focus(); return; }
      if (!o.scopes.length) { FE.toast("至少勾選一個範圍", "warn"); return; }
      FE.store.set("replace-opts", { find: o.find, replace: o.replace, scopes: o.scopes, regex: o.regex, loose: looseBox.checked, case: o.case });
      resultEl.replaceChildren(h("div", { class: "card muted" }, "搜尋中…"));
      picks.clear();
      syncApply();
      try {
        preview = await FE.api(B("/replace/preview"), { method: "POST", body: o, signal });
      } catch (e) {
        preview = null;
        resultEl.replaceChildren();
        FE.fail(e);
        return;
      }
      preview.opts = o;
      if (!preview.files.length) {
        resultEl.replaceChildren(h("div", { class: "card empty" }, "找不到。可以勾選更多範圍，或打開「不分繁簡、大小寫」再試。"));
        return;
      }
      const summary = h("div", { class: "row", style: "margin:0 0 8px;gap:10px" },
        h("span", { class: "muted small" }, `共 ${preview.files.length} 份檔案、${preview.total} 處${preview.truncated ? "（太多了，只列前面的）" : ""}`),
        h("span", { class: "grow" }),
        h("button", { class: "ghost sm", type: "button", onclick: () => setAll(true) }, "全部勾選"),
        h("button", { class: "ghost sm", type: "button", onclick: () => setAll(false) }, "全部取消"));
      resultEl.replaceChildren(summary, ...preview.files.map(fileCard));
      syncApply();
    }

    function setAll(on) {
      if (!preview) return;
      preview.files.forEach((f) => picks.set(f.path, new Set(on ? f.matches.map((m) => m.i) : [])));
      resultEl.querySelectorAll("input[type=checkbox]").forEach((b) => { b.checked = on; b.indeterminate = false; });
      syncApply();
    }

    applyBtn.addEventListener("click", async () => {
      if (!preview) return;
      const n = countPicked();
      const o = preview.opts;
      const files = [...picks.entries()].filter(([, s]) => s.size).length;
      if (!(await FE.confirm(`把 ${files} 份檔案裡的 ${n} 處「${o.find}」換成「${o.replace || "（刪除）"}」？取代前會自動備份，之後可以在下面的紀錄復原。`))) return;
      applyBtn.disabled = true;
      try {
        const selected = {};
        const hashes = {};
        preview.files.forEach((f) => {
          const s = picks.get(f.path);
          if (s && s.size) { selected[f.path] = [...s]; hashes[f.path] = f.sha; }
        });
        const r = await FE.api(B("/replace/apply"), { method: "POST", body: Object.assign({}, o, { selected, hashes }) });
        FE.toast(`已取代 ${r.count} 處（${r.files} 份檔案）`, "ok");
        if (r.skipped.length) {
          FE.toast(`有 ${r.skipped.length} 份檔案沒有取代：${r.skipped.map((x) => x.path + "（" + x.reason + "）").join("、")}`, "warn");
        }
        preview = null;
        picks.clear();
        resultEl.replaceChildren(h("div", { class: "card muted" }, "取代完成。要再找一次請按「預覽」。"));
        syncApply();
        loadHistory();
      } catch (e) {
        FE.fail(e);
        syncApply();
      }
    });

    async function loadHistory() {
      let items = [];
      try { items = (await FE.api(B("/replace/history"), { signal })).items || []; } catch (e) { return; }
      if (!items.length) { historyEl.replaceChildren(h("div", { class: "muted small" }, "還沒有取代紀錄。")); return; }
      historyEl.replaceChildren(...items.map((it) => h("div", { class: "row rp-hist" },
        h("span", { class: "muted small", style: "min-width:6.5em" }, fmtTime(it.time)),
        h("span", { lang: bookLang(), "data-i18n-skip": "" }, "「" + it.find + "」→「" + (it.replace || "（刪除）") + "」"),
        h("span", { class: "muted small" }, `${it.count} 處、${it.files} 份檔案`),
        h("span", { class: "grow" }),
        it.undone
          ? h("span", { class: "muted small" }, "已復原")
          : h("button", {
            class: "ghost sm", type: "button",
            onclick: async () => {
              if (!(await FE.confirm("復原這次取代？取代之後又被改過的檔案會略過，不會蓋掉新的修改。"))) return;
              try {
                const r = await FE.api(B("/replace/undo"), { method: "POST", body: { id: it.id } });
                FE.toast(`已還原 ${r.restored.length} 份檔案` + (r.skipped.length ? `；${r.skipped.length} 份因為之後又被改過而略過` : ""), "ok");
                loadHistory();
              } catch (e) { FE.fail(e); }
            },
          }, "復原"))));
    }

    const form = h("form", { class: "stack", style: "gap:10px" },
      h("div", { class: "row", style: "gap:10px;flex-wrap:wrap" }, findIn, replIn),
      h("div", { class: "row", style: "gap:14px;flex-wrap:wrap" },
        h("span", { class: "muted small" }, "範圍："), ...scopeBoxes.map(([, l]) => l)),
      h("details", { class: "rp-adv" },
        h("summary", {}, "進階選項"),
        h("div", { class: "row", style: "gap:14px;flex-wrap:wrap;margin-top:6px" },
          h("label", { class: "cb", style: "margin:0", title: "例如「米拉」也會找到簡體寫法；英文不分大小寫" }, looseBox, " 不分繁簡、大小寫"),
          h("label", { class: "cb", style: "margin:0" }, caseBox, " 英文不分大小寫"),
          h("label", { class: "cb", style: "margin:0", title: "進階：用正規表示式找，取代文字可以用 \\1 引用群組" }, regexBox, " 正規表示式")),
        h("div", { class: "muted small", style: "margin-top:4px" },
          "預設只找完全相同的字。設定集的檔頭（名字、別名欄位）也會一起換；檔名不會改。")),
      h("div", { class: "row", style: "gap:10px" }, previewBtn, applyBtn,
        h("span", { class: "muted small" }, "先預覽，逐處勾選後再取代；取代前會自動備份。")));
    form.addEventListener("submit", (e) => { e.preventDefault(); runPreview(); });

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "進階搜尋與取代"),
          h("div", { class: "sub" }, "正文、候選稿、大綱、設定集、追蹤一起找；先預覽每一處會變成什麼，勾選後再取代，取代後可以復原。"))),
      h("div", { class: "card", style: "margin-bottom:14px" }, form),
      resultEl,
      h("div", { class: "card", style: "margin-top:14px" },
        h("div", { class: "card-title" }, h("h2", {}, "取代紀錄")),
        historyEl));
    loadHistory();
    if (findIn.value && ctx.query.q) runPreview();
  }

  nsPage("b/:book/replace", "replace", { book: true }, render);
})();
