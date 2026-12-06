/* 本書外部參考知識庫頁：開同人小說／考據、掛載或 Clone Chat Studio 知識庫、抓線上 Wiki、試查 */
(function () {
  "use strict";

  const { h } = FE;
  const enc = encodeURIComponent;

  function kbCard(item, supportedExt, reload) {
    const st = item.stats || {};
    const isMount = item.mode === "cs_mount";
    const enabled = item.enabled !== false;

    const toggleBtn = h("button", {
      class: "btn btn-sm " + (enabled ? "primary" : ""),
      type: "button",
      title: "啟用時，開書六步與寫章節會自動檢索此知識庫（本書設定永遠優先於外部庫）",
      onclick: async () => {
        try {
          await FE.api(B("/kb/" + enc(item.id)), { method: "PUT", body: { enabled: !enabled } });
          reload();
        } catch (e) { fail(e); }
      },
    }, enabled ? "已啟用" : "已停用");

    const delBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        if (!(await FE.confirm("移除知識庫「" + item.name + "」？" + (isMount ? "只會解除掛載，不會動到 Chat Studio 原庫。" : "本書內的上傳檔與索引會刪除。"), { danger: true, ok: "刪除" }))) return;
        try {
          await FE.api(B("/kb/" + enc(item.id)), { method: "DELETE" });
          reload();
        } catch (e) { fail(e); }
      },
    }, "刪除");

    const indexBtn = isMount ? null : h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        indexBtn.disabled = true;
        try {
          const r = await FE.api(B("/kb/" + enc(item.id) + "/index"), { method: "POST", body: { full: false } });
          toast("索引完成：" + r.stats.files + " 個檔案、" + r.stats.chunks + " 段");
          reload();
        } catch (e) { fail(e); }
        finally { indexBtn.disabled = false; }
      },
    }, "更新索引");

    // 展開管理區（僅本地庫可上傳、設資料夾、抓 Wiki）
    let detail = null;
    if (!isMount) {
      const fileInp = h("input", { type: "file", multiple: true, accept: supportedExt.join(",") });
      const upBtn = h("button", {
        class: "btn btn-sm", type: "button",
        onclick: async () => {
          const files = Array.from(fileInp.files || []);
          if (!files.length) return toast("請先選取檔案", true);
          for (const f of files) {
            try { await FE.upload(B("/kb/" + enc(item.id) + "/upload"), f); } catch (e) { fail(e); }
          }
          toast("已上傳 " + files.length + " 個檔案，正在更新索引…");
          try { await FE.api(B("/kb/" + enc(item.id) + "/index"), { method: "POST", body: { full: false } }); } catch (e) { fail(e); }
          reload();
        },
      }, "上傳並索引");

      const folderInp = h("input", {
        placeholder: "貼上本機資料夾完整路徑（只讀，不改原檔）",
        style: "flex:1",
      });
      const addFolderBtn = h("button", {
        class: "btn btn-sm", type: "button",
        onclick: async () => {
          const p = folderInp.value.trim();
          if (!p) return;
          const srcs = (item.sources || []).concat([{ path: p, recursive: true }]);
          try {
            await FE.api(B("/kb/" + enc(item.id)), { method: "PUT", body: { sources: srcs } });
            await FE.api(B("/kb/" + enc(item.id) + "/index"), { method: "POST", body: { full: false } });
            toast("已掛載資料夾並更新索引");
            reload();
          } catch (e) { fail(e); }
        },
      }, "＋ 掛載資料夾");

      const wikiInp = h("textarea", {
        rows: 2,
        placeholder: "每行一個 Wiki 網址（Wikipedia、Fandom、萌娘百科、分類頁 Category:/分類:）",
      });
      const wikiMax = h("input", { type: "number", value: 20, min: 1, max: 100, style: "width:5.5em" });
      const wikiBtn = h("button", {
        class: "btn btn-sm primary", type: "button",
        onclick: async () => {
          if (!wikiInp.value.trim()) return toast("請先貼上 Wiki 網址", true);
          wikiBtn.disabled = true;
          try {
            const r = await FE.api(B("/kb/" + enc(item.id) + "/import-wiki"), {
              method: "POST",
              body: { urls: wikiInp.value, max_pages: Number(wikiMax.value) || 20, reindex: true },
            });
            toast("已抓取 " + r.count + " 頁並更新索引");
            reload();
          } catch (e) { fail(e); }
          finally { wikiBtn.disabled = false; }
        },
      }, "抓取 Wiki");

      detail = h("details", { style: "margin-top:10px" },
        h("summary", { class: "small muted" }, "管理檔案、資料夾與 Wiki 匯入"),
        h("div", { class: "stack", style: "margin-top:8px;gap:10px" },
          h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, fileInp, upBtn),
          ...(item.files || []).map((f) => h("div", { class: "row small", style: "gap:8px" },
            h("span", { class: "grow", "data-i18n-skip": "" }, f),
            h("button", {
              class: "btn btn-sm", type: "button",
              onclick: async () => {
                await FE.api(B("/kb/" + enc(item.id) + "/files/" + enc(f)), { method: "DELETE" });
                reload();
              },
            }, "移除"))),
          h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, folderInp, addFolderBtn),
          ...(item.sources || []).map((s, idx) => h("div", { class: "row small muted", style: "gap:8px" },
            h("span", { class: "grow", "data-i18n-skip": "" }, "資料夾：" + s.path),
            h("button", {
              class: "btn btn-sm", type: "button",
              onclick: async () => {
                const next = (item.sources || []).filter((_, i) => i !== idx);
                await FE.api(B("/kb/" + enc(item.id)), { method: "PUT", body: { sources: next } });
                reload();
              },
            }, "移除"))),
          h("div", { class: "stack", style: "gap:6px" },
            wikiInp,
            h("div", { class: "row small", style: "gap:8px;align-items:center" },
              h("span", {}, "分類頁上限"), wikiMax, h("span", {}, "頁"),
              h("span", { class: "grow" }), wikiBtn))));
    }

    const statTxt = st.indexed_at
      ? (st.files + " 個檔案 · " + st.chunks + " 段")
      : (isMount ? (item.cs_exists ? "已連結 Chat Studio 索引" : "Chat Studio 尚未建立索引") : "尚未建立索引");

    return h("div", { class: "card", style: "margin-bottom:10px" },
      h("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center" },
        h("strong", { "data-i18n-skip": "" }, item.name),
        h("span", { class: "badge" }, isMount ? "CS 掛載" : "本書獨立"),
        h("span", { class: "small muted" }, statTxt),
        h("span", { class: "grow" }),
        toggleBtn, indexBtn, delBtn),
      item.description ? h("div", { class: "small muted", style: "margin-top:4px", "data-i18n-skip": "" }, item.description) : null,
      detail);
  }

  async function render(ctx) {
    const data = await FE.api(B("/kb"), { signal: ctx.signal });
    const reload = () => FE.route();

    const nameInp = h("input", { placeholder: "新知識庫名稱，例如：原著世界觀與角色考據", style: "flex:1" });
    const createBtn = h("button", {
      class: "btn primary", type: "button",
      onclick: async () => {
        if (!nameInp.value.trim()) return toast("請填知識庫名稱", true);
        try {
          await FE.api(B("/kb"), { method: "POST", body: { name: nameInp.value.trim() } });
          reload();
        } catch (e) { fail(e); }
      },
    }, "＋ 建立知識庫");

    const csSection = (data.cs_kbs || []).length ? h("div", { class: "card", style: "margin-bottom:14px" },
      h("h3", { style: "margin:0 0 6px" }, "從 Chat Studio 掛載或 Clone 知識庫"),
      h("div", { class: "small muted", style: "margin-bottom:10px" }, "「掛載」直接唯讀共用 Chat Studio 索引（零複製）；「Clone」完整複製一份進本書獨立維護。"),
      ...(data.cs_kbs || []).map((ck) => h("div", { class: "row", style: "gap:8px;padding:6px 0;border-top:1px dashed var(--line);flex-wrap:wrap;align-items:center" },
        h("strong", { "data-i18n-skip": "" }, ck.name),
        h("span", { class: "small muted" }, ck.indexed ? (ck.files + " 檔 · " + ck.chunks + " 段") : "尚未索引"),
        h("span", { class: "grow" }),
        h("button", {
          class: "btn btn-sm", type: "button",
          onclick: async () => {
            try {
              await FE.api(B("/kb/from-cs"), { method: "POST", body: { cs_kb_id: ck.id, mode: "mount" } });
              toast("已掛載「" + ck.name + "」");
              reload();
            } catch (e) { fail(e); }
          },
        }, "掛載（唯讀）"),
        h("button", {
          class: "btn btn-sm", type: "button",
          onclick: async () => {
            try {
              await FE.api(B("/kb/from-cs"), { method: "POST", body: { cs_kb_id: ck.id, mode: "clone" } });
              toast("已 Clone「" + ck.name + "」到本書");
              reload();
            } catch (e) { fail(e); }
          },
        }, "Clone 進本書")))) : null;

    const qInp = h("input", { placeholder: "試查：輸入原著角色名、招式或事件，看開書與寫稿會查到哪些條目", style: "flex:1" });
    const hitsBox = h("div", { class: "stack", style: "margin-top:8px;gap:8px" });
    const doSearch = async () => {
      if (!qInp.value.trim()) return;
      try {
        const r = await FE.api(B("/kb/search?q=" + enc(qInp.value.trim()) + "&k=5"));
        hitsBox.replaceChildren(...(r.hits.length ? r.hits.map((x, i) => h("div", { class: "card small", "data-i18n-skip": "" },
          h("div", { style: "font-weight:600" }, "[" + (i + 1) + "] " + x.title + " · " + x.kb_name),
          h("div", { class: "muted", style: "margin:4px 0;white-space:pre-wrap" }, x.text)))
          : [h("div", { class: "muted small" }, "查無相關段落。")]));
      } catch (e) { fail(e); }
    };
    qInp.addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "外部參考知識庫"),
          h("div", { class: "sub" }, "適合開同人小說與專業考據：啟用後，開書六步（訪談、大綱、長設定草稿）與寫章節會自動檢索，且本書設定永遠優先於外部庫。"))),
      h("div", { class: "card row", style: "gap:8px;margin-bottom:14px" }, nameInp, createBtn),
      csSection,
      ...(data.items.length
        ? data.items.map((item) => kbCard(item, data.supported_ext || [], reload))
        : [h("div", { class: "card empty", style: "margin-bottom:14px" }, "本書還沒有外部參考知識庫。可以新建後抓線上 Wiki，或直接從上方掛載／Clone Chat Studio 的知識庫。")]),
      h("div", { class: "card" },
        h("h3", { style: "margin:0 0 8px" }, "試查本書知識庫"),
        h("div", { class: "row", style: "gap:8px" }, qInp, h("button", { class: "btn btn-sm", type: "button", onclick: doSearch }, "查詢")),
        hitsBox));
  }

  nsPage("b/:book/kb", "kb", { book: true }, render);
})();
