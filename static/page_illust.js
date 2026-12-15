/* 插圖頁與插圖區塊（轉移計畫 §8.2.17）：從 app.js 搬 viewIllust（原 948-993）＋ renderIllust（629-901）
   ＋ imageModal（609-626）＋ pickStyles（569-607）＋ imgUrl（547）。
   對外維持 window.renderIllust：page_chapter.js（章節插圖分頁）與 page_bible.js（角色視覺卡下方）都呼叫它。
   留在 app.js 的（有別頁呼叫端，搬了會壞）：illCfg／provOptions／tagAppend／waitJob／renderCard（設定頁的視覺卡與 renderCard 在用）、
   loraRowsHtml／bindLoraRows／COMFY_KINDS（只有 renderIllSettings 在用，而 renderIllSettings 由設定頁呼叫）、
   ILL（illCfg 與 renderIllSettings 的狀態）、pickPath／attachPicker。
   全部改成 h() 節點；圖片預覽用 h("img",{src,alt})；imageModal／pickStyles 改 FE.modal；任務照舊 Panel.attach(job)；
   重新載入用 FE.route()。 */
(function () {
  "use strict";

  const { h } = FE;
  const enc = encodeURIComponent;
  const imgUrl = (path) => B("/illust/image?path=" + enc(path));

  async function ensureVramReadyForGen() {
    let chk;
    try { chk = await FE.api("/api/illust/vram-check"); } catch (_) { return true; }
    if (!chk) return true;
    const ext = Array.isArray(chk.external) ? chk.external : [];
    const managed = chk.managed || null;
    if (chk.busy_writing) {
      return await new Promise((resolve) => {
        const close = FE.modal({
          title: "本機寫作任務進行中",
          body: [h("p", {}, "目前有本機寫作或反推任務正在執行，此時出圖可能會爭搶 VRAM。確定仍要送出出圖嗎？")],
          actions: [
            h("button", { class: "btn", onclick: () => { close(); resolve(false); } }, "取消"),
            h("button", { class: "btn pri", onclick: () => { close(); resolve(true); } }, "仍要出圖"),
          ],
        });
      });
    }
    if (ext.length) {
      return await new Promise((resolve) => {
        const killablePids = ext.map((p) => p.pid).filter((pid) => Number.isInteger(pid) && pid > 0);
        const rows = ext.map((p) => h("li", {},
          h("b", {}, p.name || "本機 LLM"),
          p.pid ? `（PID ${p.pid}）` : (p.port ? `（埠 ${p.port}）` : ""),
          p.vram_gb != null ? ` — 佔用約 ${p.vram_gb} GiB VRAM` : "",
          p.model ? `（${p.model}）` : ""));
        const close = FE.modal({
          title: "偵測到外部本機 LLM 佔用 VRAM",
          body: [
            h("p", {}, "偵測到其他程式拉起的本機 LLM（例如 Chat Studio 或手動 BAT）仍在佔用顯卡，直接出圖可能會 OOM："),
            h("ul", { style: "margin:8px 0 8px 18px" }, ...rows),
            managed ? h("p", { class: "muted small" }, "（本工作台自己的本機引擎也會一併自動釋放）") : null,
          ],
          actions: [
            h("button", { class: "btn", onclick: () => { close(); resolve(false); } }, "取消"),
            h("button", {
              class: "btn",
              onclick: async () => {
                close();
                if (managed) {
                  try { await FE.api("/api/illust/vram-release", { method: "POST", body: { stop_managed: true, kill_pids: [] } }); } catch (_) {}
                }
                resolve(true);
              },
            }, "忽略，直接出圖"),
            killablePids.length ? h("button", {
              class: "btn pri",
              onclick: async () => {
                close();
                try {
                  const res = await FE.api("/api/illust/vram-release", { method: "POST", body: { stop_managed: true, kill_pids: killablePids } });
                  if (res && res.killed_pids && res.killed_pids.length) FE.toast(`已關閉外部 LLM 並釋放 VRAM（PID: ${res.killed_pids.join(", ")}）`);
                } catch (e) { FE.fail(e); }
                resolve(true);
              },
            }, "關閉並繼續出圖") : null,
          ].filter(Boolean),
        });
      });
    }
    if (managed) {
      try {
        const res = await FE.api("/api/illust/vram-release", { method: "POST", body: { stop_managed: true, kill_pids: [] } });
        if (res && res.stopped_managed) FE.toast("已自動釋放本機寫作引擎 VRAM");
      } catch (_) {}
    }
    return true;
  }

  async function pickStyles(selected, onDone) {
    let data;
    try { data = await FE.api("/api/illust/styles"); } catch (e) { return FE.fail(e); }
    if (data.missing) FE.toast("還沒設定畫風樣式表（設定 → 插畫）；目前只有內建的基本畫風", "warn");
    let sel = [...(selected || [])], cat = "", q = "";
    const BASE_TOP = "基本畫風";
    const PACK_TOP = "畫風包";
    // 基本畫風、畫風包固定排最前面
    const topsOf = (cats) => {
      const all = [...new Set(cats.map(([c]) => c.split(" > ")[0]))];
      const pinned = [BASE_TOP, PACK_TOP].filter((x) => all.includes(x));
      return [...pinned, ...all.filter((x) => !pinned.includes(x))];
    };
    const tops = topsOf(data.categories);
    const catsBox = h("div", { class: "ps-cats", id: "ps-cats" });
    const listBox = h("div", { class: "ps-list", id: "ps-list" });
    const selBox = h("span", { id: "ps-sel" });
    const qInput = h("input", { type: "text", id: "ps-q", placeholder: "搜尋名稱、中文名、提示詞", style: "flex:1" });
    const nsfwBox = h("input", { type: "checkbox", id: "ps-nsfw" });

    const label = (n) => {
      const s = data.styles.find((x) => x.name === n);
      if (!s) return n;
      if (s.pack) return s.zh + "（畫風包）";
      return s.base ? s.zh + "（" + s.prompt + "）" : n;
    };
    const renderSel = () => { selBox.textContent = sel.length ? sel.map(label).join("　＋　") : "（不套用）"; };
    const renderCats = () => {
      catsBox.replaceChildren(...[["", "全部"], ...tops.map((x) => [x, x])].map(([v, l]) => h("div", {
        class: "ps-cat" + (v === cat ? " on" : ""), "data-c": v,
        onclick: () => { cat = v; renderCats(); renderList(); },
      }, l)));
    };
    const renderList = () => {
      const ql = q.toLowerCase();
      const rows = data.styles.filter((s) => (!cat || s.categories.some((c) => c === cat || c.startsWith(cat + " >")))
        && (!ql || (s.name + s.zh + s.prompt + s.natural).toLowerCase().includes(ql))).slice(0, 300);
      listBox.replaceChildren(...(rows.length ? rows.map((s) => h("label", { class: "ps-item" },
        h("input", {
          type: "checkbox", "data-n": s.name, checked: sel.includes(s.name),
          onchange: (ev) => {
            sel = ev.target.checked ? (sel.includes(s.name) ? sel : [...sel, s.name]) : sel.filter((x) => x !== s.name);
            renderSel();
          },
        }),
        h("span", {},
          h("b", {}, s.zh || s.name), " ",
          s.base ? h("span", { class: "badge", title: "組裝提示詞時放在最前面" }, "基本・最前面")
            : s.pack ? h("span", { class: "badge", title: "MOSS 用自然語言（置頂＋筆觸），Anima 用短標籤（自動濾衝突詞）" }, "畫風包・雙模型")
            : h("span", { class: "muted small" }, s.name),
          h("br"),
          h("span", { class: "muted small" }, (s.pack ? (s.en + " ｜ Anima: " + s.prompt) : (s.prompt || s.natural)) + (s.note && !s.pack ? "　— " + s.note : ""))))) : [h("div", { class: "muted small" }, "沒有符合的畫風。")]));
    };

    const close = FE.modal({
      title: "選畫風",
      body: [
        h("div", { class: "row", style: "margin-bottom:8px" }, qInput,
          h("label", { class: "cb", style: "margin:0" }, nsfwBox, " 顯示 nsfw 分類")),
        h("div", { class: "ps-wrap" }, catsBox, listBox),
        h("div", { class: "small muted", style: "margin-top:8px" }, "已選（依順序套用）：", selBox),
      ],
      foot: (done) => [
        h("button", { class: "btn", type: "button", id: "ps-clear", onclick: () => { sel = []; renderSel(); renderList(); } }, "全部取消"),
        h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
        h("button", { class: "btn btn-primary", type: "button", id: "ps-ok", onclick: () => { done(true); onDone(sel); } }, "確定"),
      ],
    });
    qInput.oninput = (e) => { q = e.target.value; renderList(); };
    nsfwBox.onchange = async (e) => {
      const nsfw = e.target.checked;
      try { data = await FE.api("/api/illust/styles?nsfw=" + nsfw); } catch (er) { return FE.fail(er); }
      tops.splice(0, tops.length, ...topsOf(data.categories));
      renderCats(); renderList();
    };
    renderCats(); renderList(); renderSel();
    return close;
  }

  function imageModal(target, img, reload, reuse) {
    const origin = img.origin === "upload" ? "上傳"
      : img.origin === "comfy" ? "ComfyUI" + (img.comfy_profile ? `・${img.comfy_profile}` : "") : "Forge";
    const mainBtn = img.main
      ? h("span", { class: "badge b-ok" }, "主圖")
      : h("button", { class: "sm primary", id: "iv-main" }, "設為主圖");
    const copyFinalBtn = img.upsampled_prompt ? h("button", { class: "sm", id: "iv-copy-final" }, "複製最終提示詞") : null;
    const copyBtn = img.prompt ? h("button", { class: "sm", id: "iv-copy" }, img.upsampled_prompt ? "複製原始提示詞" : "複製提示詞") : null;
    const reuseBtn = img.prompt ? h("button", { class: "sm", id: "iv-reuse" }, "用這組提示詞再出圖") : null;
    const delBtn = h("button", { class: "sm danger", id: "iv-del" }, "刪除");
    const close = FE.modal({
      title: "插圖",
      body: [
        h("div", { class: "img-view" }, h("img", { src: imgUrl(img.path), alt: "" })),
        h("div", { class: "row small muted", style: "margin:8px 0" },
          img.file + "　" + (img.width ? img.width + "×" + img.height : "") + "　" + (img.seed ? "seed " + img.seed : "") + "　" + origin),
        img.upsampled_prompt
          ? h("details", { open: true },
            h("summary", { class: "small" }, "最終出圖提示詞（Upsampler 改寫後）"),
            h("pre", { class: "pre" }, img.upsampled_prompt))
          : null,
        img.prompt
          ? h("details", {},
            h("summary", { class: "small" }, img.upsampled_prompt ? "原始提示詞（Upsampler 前）" : "提示詞"),
            h("pre", { class: "pre" }, img.prompt),
            img.negative ? h("pre", { class: "pre muted" }, `負面：${img.negative}`) : null)
          : null,
      ],
      foot: (done) => [
        h("div", { class: "row", style: "margin-right:auto" },
          mainBtn, copyFinalBtn, copyBtn, reuseBtn,
          h("a", { class: "btn sm", href: imgUrl(img.path), download: img.file }, "下載")),
        h("button", { class: "btn btn-danger", type: "button", id: "iv-del2", onclick: () => done(false) }, "關閉"),
      ],
    });
    // 刪除鈕放在 body 的最後一列（與舊版一致）
    close.el.querySelector(".modal-body").append(h("div", { class: "row", style: "margin-top:10px" }, delBtn));
    if (!img.main) {
      mainBtn.onclick = async () => {
        try {
          await FE.api(B("/illust/main"), { method: "POST", body: { target, file: img.file } });
          close();
          reload();
        } catch (e) { FE.fail(e); }
      };
    }
    if (copyFinalBtn) copyFinalBtn.onclick = () => { navigator.clipboard.writeText(img.upsampled_prompt).then(() => FE.toast("已複製最終提示詞")); };
    if (copyBtn) copyBtn.onclick = () => { navigator.clipboard.writeText(img.prompt).then(() => FE.toast("已複製")); };
    if (reuseBtn) reuseBtn.onclick = () => { close(); reuse(img); };
    delBtn.onclick = async () => {
      if (!(await FE.confirm("刪除這張圖？（會移到 .studio/backup/illust）"))) return;
      try {
        await FE.api(B("/illust/delete"), { method: "POST", body: { target, file: img.file } });
        close();
        reload();
      } catch (e) { FE.fail(e); }
    };
  }

  // 記住使用者展開中的插圖目標（避免 AI 產生畫面描述結束後頁面重繪把編輯區收起來）
  const OPEN_TARGETS = new Set();
  const thumbUrl = (p) => imgUrl(p) + "&w=420";

  function blobToUploadItem(blob, fallbackName) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => {
        const s = String(fr.result || "");
        const idx = s.indexOf(",");
        const ext = (blob.type || "").includes("jpeg") ? ".jpg" : (blob.type || "").includes("webp") ? ".webp" : ".png";
        resolve({ name: (blob.name || fallbackName || ("paste" + ext)), data: idx >= 0 ? s.slice(idx + 1) : s });
      };
      fr.onerror = () => reject(new Error("讀取剪貼簿圖片失敗"));
      fr.readAsDataURL(blob);
    });
  }

  async function uploadClipboardEvent(ev, target, { isEnt = false, setMain = false, reverseVcard = false, onDone = null } = {}) {
    const cd = ev.clipboardData || window.clipboardData;
    if (!cd) return false;
    const imgFiles = [];
    for (const item of Array.from(cd.items || [])) {
      if (item.kind === "file" && item.type && item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) imgFiles.push(f);
      }
    }
    if (imgFiles.length) {
      ev.preventDefault();
      try {
        const payload = await Promise.all(imgFiles.map((f, i) => blobToUploadItem(f, `paste_${i + 1}.png`)));
        const up = await FE.api(B("/illust/upload"), { method: "POST", body: { target, files: payload } });
        const first = (up.files || [])[0];
        if (first && setMain) {
          await FE.api(B("/illust/main"), { method: "POST", body: { target, file: first } });
        }
        let vcard = null;
        if (first && reverseVcard && isEnt && target.startsWith("entity:")) {
          try {
            vcard = await FE.api(B("/illust/reverse_vcard"), {
              method: "POST",
              body: { file: target.slice(7), image_file: first, engine: "auto" },
            });
          } catch (e) { FE.toast("已貼上圖片，但反推視覺卡失敗：" + ((e && e.message) || e), "err"); }
        }
        FE.toast(vcard ? `已從剪貼簿貼上圖片並反推視覺卡（${vcard.engine}）` : `已從剪貼簿貼上 ${payload.length} 張圖片`);
        if (onDone) onDone({ file: first, vcard });
      } catch (e) { FE.fail(e); }
      return true;
    }
    const txt = (cd.getData("text/plain") || "").trim();
    if (/^https?:\/\/.+\.(?:png|jpe?g|webp|gif)(?:\?.*)?$/i.test(txt)) {
      ev.preventDefault();
      try {
        const r = await FE.api(B("/illust/ref_import"), {
          method: "POST",
          body: { target, url: txt, set_main: setMain, reverse_vcard: Boolean(reverseVcard && isEnt), engine: "auto" },
        });
        FE.toast(r.vcard ? `已下載圖片網址並反推視覺卡（${r.vcard.engine}）` : "已下載剪貼簿圖片網址");
        if (onDone) onDone(r);
      } catch (e) { FE.fail(e); }
      return true;
    }
    return false;
  }

  function openRefImageModal(target, defaultQuery, isEnt, onDone) {
    const wikiStoreKey = "ref_wiki." + S.book;
    let savedWiki = "";
    try { savedWiki = FE.store.get(wikiStoreKey) || ""; } catch (e) { /* ignore */ }
    const qIn = h("input", { type: "text", value: defaultQuery || "", placeholder: "角色名（中文、英文或日文原名皆可）", style: "flex:1" });
    const wikiIn = h("input", { type: "text", value: savedWiki, placeholder: "專屬 Wiki 網址（選填，例：https://xxx.fandom.com）", style: "flex:1" });
    const cbBgm = h("input", { type: "checkbox", checked: true });
    const cbWiki = h("input", { type: "checkbox", checked: true });
    const cbAni = h("input", { type: "checkbox", checked: true });
    const cbMal = h("input", { type: "checkbox", checked: true });
    const cbMain = h("input", { type: "checkbox", checked: true });
    const cbRev = h("input", { type: "checkbox", checked: isEnt });
    const searchBtn = h("button", { class: "sm primary", type: "button" }, "搜尋參考圖");
    const googleBtn = h("button", {
      class: "sm", type: "button", title: "開新分頁用 Google 搜尋圖片，右鍵複製圖片後回到這裡按 Ctrl+V 直接貼上",
      onclick: () => {
        const q = qIn.value.trim() || defaultQuery || "";
        window.open("https://www.google.com/search?tbm=isch&q=" + encodeURIComponent(q), "_blank", "noopener");
      },
    }, "↗ Google 搜圖");
    const grid = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;margin-top:12px;max-height:50vh;overflow-y:auto" });
    const statusEl = h("div", { class: "small muted", style: "margin-top:8px" },
      "Bangumi 原生支援中文搜角，並會自動橋接日／英原名搜 Wiki／AniList。也可按「↗ Google 搜圖」右鍵複製圖片後，在此視窗直接 Ctrl+V 貼上！");

    let closeFn = null;

    async function doSearch() {
      const q = qIn.value.trim();
      if (!q) return FE.toast("請輸入角色名稱或關鍵字", "err");
      const wikiUrl = wikiIn.value.trim();
      try { FE.store.set(wikiStoreKey, wikiUrl); } catch (e) { /* ignore */ }
      const sources = [];
      if (cbBgm.checked) sources.push("bangumi");
      if (cbWiki.checked) sources.push("wiki");
      if (cbAni.checked) sources.push("anilist");
      if (cbMal.checked) sources.push("jikan");
      if (!sources.length) return FE.toast("請至少勾選一個圖源", "err");
      searchBtn.disabled = true;
      searchBtn.textContent = "搜尋中…";
      statusEl.textContent = "正在搜尋 Bangumi / Wiki / AniList / MyAnimeList…";
      grid.replaceChildren();
      try {
        const res = await FE.api(B("/illust/ref_search"), {
          method: "POST",
          body: { query: q, wiki_url: wikiUrl, sources, limit: 12 },
        });
        if (!wikiIn.value.trim() && res.suggested_wiki) wikiIn.value = res.suggested_wiki;
        const items = res.items || [];
        const bridgeNote = (res.resolved_names && res.resolved_names.length)
          ? `（已自動橋接原名：${res.resolved_names.join(" / ")}）`
          : "";
        if (!items.length) {
          statusEl.textContent = `找不到符合的公開圖片${bridgeNote}。可改用英文／日文名，或點「↗ Google 搜圖」複製圖片後直接按 Ctrl+V 貼上。`;
          return;
        }
        statusEl.textContent = `找到 ${items.length} 張候選參考圖${bridgeNote}，點「採用」會下載存進本書插圖${cbRev.checked && isEnt ? "並自動反推視覺卡" : ""}。`;
        grid.replaceChildren(...items.map((it) => {
          const pickBtn = h("button", { class: "sm primary", type: "button", style: "width:100%" }, "採用這張");
          pickBtn.onclick = async () => {
            pickBtn.disabled = true;
            pickBtn.textContent = cbRev.checked && isEnt ? "下載與反推中…" : "下載中…";
            try {
              const r = await FE.api(B("/illust/ref_import"), {
                method: "POST",
                body: {
                  target,
                  url: it.image_url,
                  set_main: cbMain.checked,
                  reverse_vcard: Boolean(isEnt && cbRev.checked),
                  engine: "auto",
                },
              });
              if (r.vcard) FE.toast(`已下載參考圖並反推視覺卡（${r.vcard.engine}）`);
              else if (r.vcard_error) FE.toast(`已下載參考圖，但反推視覺卡失敗：${r.vcard_error}`, "err");
              else FE.toast("已下載參考圖並存進本書插圖");
              if (closeFn) closeFn();
              if (onDone) onDone(r);
            } catch (err) {
              FE.fail(err);
              pickBtn.disabled = false;
              pickBtn.textContent = "採用這張";
            }
          };
          return h("div", { class: "prov-box", style: "padding:8px;display:flex;flex-direction:column;gap:6px" },
            h("div", { style: "height:180px;display:flex;align-items:center;justify-content:center;background:var(--side);border-radius:6px;overflow:hidden" },
              h("img", { src: it.thumb_url || it.image_url, alt: it.title || "", loading: "lazy", referrerpolicy: "no-referrer", style: "max-width:100%;max-height:100%;object-fit:contain" })),
            h("div", { class: "small", style: "font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", title: it.title }, it.title),
            h("div", { class: "small muted", style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap", title: it.subtitle }, `${it.source}${it.subtitle && it.subtitle !== it.source ? " · " + it.subtitle : ""}`),
            pickBtn);
        }));
      } catch (err) {
        FE.fail(err);
        statusEl.textContent = "搜尋失敗。";
      } finally {
        searchBtn.disabled = false;
        searchBtn.textContent = "搜尋參考圖";
      }
    }

    searchBtn.onclick = doSearch;
    qIn.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doSearch(); } };

    if (!savedWiki) {
      FE.api(B("/illust/ref_search"), { method: "POST", body: { query: "" } })
        .then((r) => { if (r && r.suggested_wiki && !wikiIn.value.trim()) wikiIn.value = r.suggested_wiki; })
        .catch(() => {});
    }

    const onModalPaste = (ev) => {
      uploadClipboardEvent(ev, target, {
        isEnt,
        setMain: cbMain.checked,
        reverseVcard: Boolean(isEnt && cbRev.checked),
        onDone: (r) => { if (closeFn) closeFn(); if (onDone) onDone(r); },
      });
    };
    window.addEventListener("paste", onModalPaste);
    const cleanup = () => window.removeEventListener("paste", onModalPaste);

    const rawClose = FE.modal({
      title: "🔍 依角色名搜尋參考圖（Bangumi / Wiki / AniList / MAL）",
      body: [
        h("div", { class: "row", style: "gap:6px;margin-bottom:8px" }, qIn, searchBtn, googleBtn),
        h("div", { class: "row", style: "gap:6px;margin-bottom:8px" }, wikiIn),
        h("div", { class: "row small", style: "gap:12px;flex-wrap:wrap" },
          h("label", { class: "cb" }, cbBgm, " Bangumi（中文）"),
          h("label", { class: "cb" }, cbWiki, " Wiki / Fandom"),
          h("label", { class: "cb" }, cbAni, " AniList"),
          h("label", { class: "cb" }, cbMal, " MyAnimeList"),
          h("span", { class: "grow" }),
          h("label", { class: "cb" }, cbMain, " 設為主圖"),
          isEnt ? h("label", { class: "cb" }, cbRev, " 順便反推視覺卡（WD14）") : null),
        statusEl,
        grid,
      ],
      foot: (done) => [h("button", { class: "btn", type: "button", onclick: () => { cleanup(); done(false); } }, "關閉")],
    });
    closeFn = () => { cleanup(); if (rawClose) rawClose(); };
  }

  // 插圖區塊：target = cover | chapter:N | entity:bible/characters/X.md
  async function renderIllust(el, target, opts = {}) {
    let cfgR, info;
    try {
      [cfgR, info] = await Promise.all([
        illCfg(),
        FE.api(B("/illust?target=" + enc(target))),
      ]);
    } catch (e) {
      el.replaceChildren(h("div", { class: "card muted" }, (e && e.message) || String(e)));
      return;
    }
    const cfg = cfgR.config;
    const bs = info.style || {};
    const isCh = target.startsWith("chapter:"), isEnt = target.startsWith("entity:"), isCover = target === "cover";
    const D = Object.assign({
      passage: "", chars: [], places: [], action_tags: "", scene_tags: "", composition: "", sentences: "",
      extra: "", safety: "", format: cfg.format, styles: bs.styles || [], artist: bs.artist || "", seed: -1, count: 1,
    }, info.draft || {});
    const effBackend = D.backend || bs.backend || cfg.backend || "comfy";
    const isComfy = effBackend === "comfy";
    const profs = cfg.comfy_profiles || [];
    const mossProf = profs.find((p) => p.kind === "moss");
    if (!profs.find((p) => p.id === D.profile)) {
      D.profile = (bs.comfy_profile && profs.find((p) => p.id === bs.comfy_profile) && bs.comfy_profile)
        || (mossProf && mossProf.id) || cfg.comfy_profile || (profs[0] || {}).id;
    }
    const curProf = () => profs.find((p) => p.id === D.profile) || profs[0] || {};
    const genName = () => (isComfy ? "ComfyUI" : "Forge");
    if (!info.draft || !info.draft.styles) D.styles = bs.styles || [];
    if (!info.draft || info.draft.artist === undefined) D.artist = bs.artist || "";
    let ents = null, picks = null, zh = null, final = null;
    let open = Boolean(opts.open || OPEN_TARGETS.has(target) || (isCh && !info.images.length));
    if (open) OPEN_TARGETS.add(target);
    const sizeW = D.width || (isCover ? bs.cover_width : bs.width) || cfg.width;
    const sizeH = D.height || (isCover ? bs.cover_height : bs.height) || cfg.height;
    D.width = sizeW; D.height = sizeH;
    const reload = () => renderIllust(el, target, Object.assign({}, opts, { open }));
    if (!Array.isArray(D.texts)) D.texts = [];
    const bookName = () => ((S.books || []).find((b) => b.id === S.book) || {}).name || "";
    const TX_KIND = [["title", "標題"], ["sign", "招牌、標語"], ["bubble", "對白氣泡"], ["caption", "說明文字"], ["other", "其他"]];
    const TX_POS = [["tl", "左上"], ["t", "上方"], ["tr", "右上"], ["l", "左側"], ["c", "中央"], ["r", "右側"], ["bl", "左下"], ["b", "下方"], ["br", "右下"]];
    const TX_SIZE = [["l", "大"], ["m", "中"], ["s", "小"]];
    const TX_FONT = [["", "字體不指定"], ["brush", "書法"], ["bold", "粗黑體"], ["serif", "襯線印刷體"], ["hand", "手寫"], ["pixel", "像素字"]];
    const txSel = (i, f, list, v) => h("select", { "data-tx": String(i), "data-tf": f },
      list.map(([k, l]) => h("option", { value: k, selected: (v || "") === k }, l)));

    const textSection = () => [
      h("h3", {}, "圖中文字"),
      h("div", { class: "muted small", style: "margin-bottom:6px" },
        `MOSS-Image 會照引號裡的字畫出來，中文、英文都可以（英文最穩）。要換行就在文字裡打 ${String.fromCharCode(92)}n。最多 6 條；沒有加就不放文字。`),
      isCover
        ? h("label", {
          class: "chip" + (D.texts.some((x) => x.book) ? " on" : ""), style: "margin-bottom:6px",
        }, h("input", {
          type: "checkbox", id: "il-booktitle", checked: D.texts.some((x) => x.book),
        }), "放書名")
        : null,
      D.texts.length
        ? h("table", { class: "ill-chars" }, D.texts.map((x, i) => h("tr", {},
          h("td", {}, h("input", { type: "text", "data-tx": String(i), "data-tf": "text", value: x.text || "", placeholder: "要出現在圖上的字" })),
          h("td", {}, txSel(i, "kind", TX_KIND, x.kind || "title")),
          h("td", {}, txSel(i, "pos", TX_POS, x.pos || "t")),
          h("td", {}, txSel(i, "size", TX_SIZE, x.size || "l")),
          h("td", {}, txSel(i, "font", TX_FONT, x.font || "")),
          h("td", {}, h("input", { type: "text", "data-tx": String(i), "data-tf": "color", value: x.color || "", placeholder: "顏色（英文，例如 gold）", style: "width:9em" })),
          h("td", {}, h("button", { class: "sm", "data-txdel": String(i), title: "刪除" }, "✕")))))
        : null,
      D.texts.length < 6
        ? h("div", { class: "row", style: "margin:6px 0 10px" }, h("button", { class: "sm", id: "il-txadd" }, "＋ 加一條文字"))
        : null,
    ];

    const gallery = () => (info.images.length
      ? h("div", { class: "ill-gallery" }, info.images.map((im, i) => h("div", {
        class: "ill-thumb" + (im.main ? " main" : ""), "data-i": String(i),
      },
        h("img", { loading: "lazy", src: thumbUrl(im.path), alt: "" }),
        im.main ? h("span", { class: "badge b-ok" }, "主圖") : null)))
      : h("div", { class: "muted small" },
        `還沒有插圖。${isCh ? "可以挑一段來畫，或直接上傳。" : "可以產生提示詞送 Forge，或直接上傳。"}`));

    let entsLoading = false;
    const charRows = () => {
      // 角色、地點清單要讀整本書的設定集，數量多時很慢：按了「選擇出場角色與地點」才載入
      const pool = ents ? ents.all.filter((e) => e.kind === "角色") : [];
      const places = ents ? ents.all.filter((e) => e.kind !== "角色") : [];
      const onChars = D.chars.map((c) => c.name), onPlaces = (D.places || []).map((p) => p.name);
      const card = (name) => (ents.cards[name] || {});
      const loader = ents ? null : h("div", { class: "row", style: "margin-bottom:6px" },
        h("button", { class: "sm", id: "il-load-ents", type: "button", disabled: entsLoading },
          entsLoading ? "載入中……" : (D.chars.length || (D.places || []).length ? "更換／加入角色與地點" : "選擇出場角色與地點")),
        h("span", { class: "muted small" }, "角色、地點多的書載入要一點時間，所以按了才讀。"),
        (D.places || []).length ? h("span", { class: "small" }, "地點：" + D.places.map((p) => p.name).join("、")) : null);
      return [
        loader,
        !ents ? null : h("div", { class: "ill-chips" }, pool.length
          ? pool.map((e) => h("label", { class: "chip" + (onChars.includes(e.name) ? " on" : ""), title: card(e.name).tags || "沒有視覺卡" },
            h("input", { type: "checkbox", "data-ch": e.name, checked: onChars.includes(e.name) }),
            e.name,
            e.has_card ? null : h("span", { class: "warn-dot", title: "沒有視覺卡" }, "!")))
          : h("span", { class: "muted small" }, "這本書還沒有角色設定檔。")),
        D.chars.length
          ? h("table", { class: "ill-chars" }, D.chars.map((c, i) => {
            const entMeta = ents && (ents.all || []).find((x) => (c.file && x.file === c.file) || x.name === c.name);
            const stages = (entMeta && entMeta.stages) || (ents && ents.cards && ents.cards[c.name] && ents.cards[c.name].stages) || c.stages || [];
            const outfits = (entMeta && entMeta.outfits) || (ents && ents.cards && ents.cards[c.name] && ents.cards[c.name].outfits) || c.outfits || [];
            const extraOutfits = outfits.filter((o) => o && o.id && o.id !== "default");
            const outfitOpts = [
              ["default", "預設服裝"],
              ...extraOutfits.map((o) => [`outfit:${o.id}`, `服裝：${o.id}${o.notes ? `（${o.notes.slice(0, 12)}${o.notes.length > 12 ? "…" : ""}）` : ""}`]),
              ["custom", "場景自訂（不帶預設服）"],
              ["nude", "無衣（NSFW）"],
            ];
            const stageOpts = stages.length
              ? (isCh
                ? [["", "依章號自動"], ["base", "基底外觀（初期）"], ...stages.map((s) => [s.id, `第${s.from_chapter}章起・${s.label}`])]
                : [["", "基底外觀（初期）"], ...stages.map((s) => [s.id, `第${s.from_chapter}章起・${s.label}`])])
              : null;
            return h("tr", {},
              h("td", { class: "nm" }, c.name),
              h("td", {}, h("select", { "data-pos": String(i), title: "畫面位置" },
                [["", "自動"], ["left", "左"], ["right", "右"], ["center", "中"], ["back", "後方"]]
                  .map(([v, l]) => h("option", { value: v, selected: (c.position || "") === v }, l)))),
              h("td", {}, h("select", { "data-outfit": String(i), title: "選擇視覺卡服裝（含多套服裝）" },
                outfitOpts.map(([v, l]) => h("option", { value: v, selected: (c.outfit_mode || "default") === v }, l)))),
              stageOpts
                ? h("td", {}, h("select", { "data-stage": String(i), title: "跨卷外觀階段" },
                  stageOpts.map(([v, l]) => h("option", { value: v, selected: (c.stage_id || "") === v }, l))))
                : null,
              h("td", {}, h("input", { type: "text", "data-act": String(i), value: c.action || "", placeholder: "這張圖裡的動作、表情、當下衣著（英文標籤）" })),
              h("td", { class: "small muted" }, (c.body_tags || c.tags)
                ? (() => {
                  const raw = ((c.outfit_mode && c.outfit_mode !== "default" && c.body_tags) ? c.body_tags : (c.tags || c.body_tags));
                  return raw.length > 50 ? raw.slice(0, 50) + "…" : raw;
                })()
                : h("a", { href: "#/b/" + enc(S.book) + "/bible?t=characters&f=" + enc(c.file || "") }, "先建立視覺卡")));
          }))
          : null,
        places.length
          ? [h("div", { class: "small muted", style: "margin:8px 0 4px" }, "地點、物件（有視覺卡的會帶入場景）"),
            h("div", { class: "ill-chips" }, places.map((e) => h("label", { class: "chip" + (onPlaces.includes(e.name) ? " on" : "") },
              h("input", { type: "checkbox", "data-pl": e.name, checked: onPlaces.includes(e.name) }),
              e.name,
              e.has_card ? null : h("span", { class: "warn-dot", title: "沒有視覺卡" }, "!"))))]
          : null,
      ];
    };

    const render = () => {
      el.replaceChildren(h("div", { class: "card ill-card" },
        h("div", { class: "card-title" },
          h("h2", {}, "插圖 ", h("span", { class: "badge" }, String(info.images.length))),
          h("div", { class: "row" },
            isCh ? h("button", { class: "sm primary", id: "il-auto" }, "⚡ 自動章節插圖") : null,
            (isEnt || isCover) ? h("button", { class: "sm", id: "il-ref-find" }, "🔍 找參考圖") : null,
            h("button", { class: "sm", id: "il-paste", type: "button", title: "或直接在此分頁按 Ctrl+V 貼上剪貼簿圖片／截圖" }, "📋 貼上圖片"),
            h("label", { class: "btn sm" }, "上傳圖片",
              h("input", { type: "file", id: "il-up", accept: "image/png,image/jpeg,image/webp", multiple: true, hidden: true })),
            h("button", { class: "sm" + (open || isCh ? "" : " primary"), id: "il-toggle" }, open ? "收起出圖" : "出圖"))),
        gallery(),
        h("div", { id: "il-q", class: "small", style: "margin-top:6px" }),
        open ? h("div", { class: "ill-editor" },
          isCh ? FE.section("1. 要畫哪一段", { color: "info", id: "ns-ill-ed-passage" },
            h("div", { class: "row" },
              h("button", { class: "sm", id: "il-pick-h" }, "挑精華段落"),
              h("button", { class: "sm", id: "il-pick-a" }, "挑動作最強的段落"),
              h("button", { class: "sm", id: "il-pick-c" }, "挑角色出場段落"),
              h("span", { class: "muted small" }, "程式在本機依角色出場（主角／主要配角優先）、動作詞、畫面詞與章綱打分，不用 AI；也可以直接貼上或修改下面的文字。")),
            picks
              ? h("div", { class: "ill-picks" }, picks.map((p, i) => h("div", { class: "ill-pick", "data-p": String(i) },
                h("div", { class: "small muted" }, `分數 ${p.score}　${p.reasons}`),
                p.text.length > 160 ? p.text.slice(0, 160) + "……" : p.text)))
              : null,
            h("textarea", { id: "il-passage", rows: "4", placeholder: "要畫的片段" }, D.passage)) : null,
          FE.section(`${isCh ? "2. " : ""}出場角色與地點`, { color: "ok", id: "ns-ill-ed-chars" },
            h("div", { id: "il-chars" }, charRows())),
          FE.section(`${isCh ? "3. " : ""}畫面描述`, { color: "accent", id: "ns-ill-ed-desc" },
            h("div", { class: "row" },
              h("select", { id: "il-prov" }, provOptions(cfgR.config.provider || Panel.prov(), { claudeNote: true })),
              h("button", { class: "sm primary", id: "il-ai" }, "AI 產生畫面描述"),
              h("button", { class: "sm", id: "il-zh" }, "本機查標籤"),
              h("span", { class: "muted small" }, "AI 只寫下面幾欄（一小段 JSON）；角色外觀、品質、畫風由程式組裝。")),
            zh
              ? [h("div", { class: "ill-chips" }, zh.length
                ? zh.map((x) => h("span", { class: "chip add", "data-tag": x.tag, title: x.zh }, x.zh + " → " + x.tag))
                : h("span", { class: "muted small" }, "對照表裡沒有查到。")),
                h("div", { class: "muted small" }, "點一下加進「場景標籤」。對照表是 tagcomplete 附的中文翻譯，有些詞不準，請挑著用。")]
              : null,
            h("div", { class: "grid g2" },
              h("label", { class: "f" }, h("span", {}, "動作、互動標籤"), h("input", { type: "text", "data-k": "action_tags", value: D.action_tags || "" })),
              h("label", { class: "f" }, h("span", {}, "場景標籤（地點、時間、光線）"), h("input", { type: "text", "data-k": "scene_tags", value: D.scene_tags || "" })),
              h("label", { class: "f" }, h("span", {}, "構圖、鏡頭標籤"), h("input", { type: "text", "data-k": "composition", value: D.composition || "", placeholder: "cowboy shot, from side, close-up" })),
              h("label", { class: "f" }, h("span", {}, "額外標籤"), h("input", { type: "text", "data-k": "extra", value: D.extra || "" }))),
            h("label", { class: "f" }, h("span", {}, "英文描述（兩三句）"), h("textarea", { "data-k": "sentences", rows: "3" }, D.sentences || ""))),
          FE.section(`${isCh ? "4. " : ""}畫風與出圖`, { color: "warn", id: "ns-ill-ed-gen", sub: `${D.width}×${D.height}` },
            h("div", { class: "grid g2" },
              h("div", { class: "f" }, h("span", {}, "畫風"),
                h("div", { class: "row" },
                  h("span", { class: "small" }, D.styles.length ? D.styles.join("　＋　") : h("span", { class: "muted" }, "不套用")),
                  h("button", { class: "sm", id: "il-styles" }, "選畫風…"))),
              h("label", { class: "f" }, h("span", {}, "畫師標籤（會自動加 @）"), h("input", { type: "text", "data-k": "artist", value: D.artist || "" })),
              isComfy
                ? h("label", { class: "f" }, h("span", {}, "ComfyUI 出圖設定"),
                  h("select", { "data-k": "profile", id: "il-prof" }, profs.map((p) => h("option", {
                    value: p.id, selected: p.id === D.profile,
                  }, p.name + (p.upsampler ? "（Upsampler）" : "") + ((p.loras || []).some((x) => x.on !== false && x.name) ? "（LoRA）" : "")))))
                : null,
              (isComfy && curProf().kind === "moss")
                ? h("div", { class: "f" }, h("span", {}, "格式"), h("div", { class: "small muted" }, "MOSS-Image 用英文自然語言，不加品質、分級與畫師標籤"))
                : [
                  h("label", { class: "f" }, h("span", {}, "格式"),
                    h("select", { "data-k": "format" },
                      [["mixed", "標籤＋自然語言（Anima 建議）"], ["tags", "只有標籤"], ["natural", "自然語言為主"]]
                        .map(([v, l]) => h("option", { value: v, selected: D.format === v }, l)))),
                  h("label", { class: "f" }, h("span", {}, "分級標籤（單張覆寫）"),
                    h("select", { "data-k": "safety" },
                      [["", `跟隨全域（${cfg.safety || "無"}）`], ["safe", "safe（全年齡）"], ["sensitive", "sensitive（微露／暗示）"],
                        ["nsfw", "nsfw（成人）"], ["explicit", "explicit（露骨 NSFW）"], ["none", "不加分級標籤"]]
                        .map(([v, l]) => h("option", { value: v, selected: (D.safety || "") === v }, l)))),
                ],
              h("label", { class: "f" }, h("span", {}, "尺寸"),
                h("select", { id: "il-size" },
                  cfgR.sizes.map(([n, w, hh]) => h("option", { value: w + "x" + hh, selected: w === +D.width && hh === +D.height }, n + " " + w + "×" + hh)),
                  cfgR.sizes.some(([, w, hh]) => w === +D.width && hh === +D.height)
                    ? null
                    : h("option", { value: D.width + "x" + D.height, selected: true }, `目前 ${D.width}×${D.height}`))),
              h("label", { class: "f" }, h("span", {}, "種子（-1＝隨機）"), h("input", { type: "number", "data-k": "seed", value: String(D.seed) })),
              h("label", { class: "f" }, h("span", {}, "張數"),
                h("select", { "data-k": "count" }, [1, 2, 3, 4].map((n) => h("option", { value: String(n), selected: +D.count === n }, String(n)))))),
            (isComfy && curProf().kind === "moss") ? textSection() : null,
            h("div", { class: "row" },
              h("button", { class: "sm", id: "il-asm" }, "組裝提示詞"),
              h("span", { class: "muted small" }, `組裝後可以直接修改最終提示詞，或複製到 ${genName()} 自己用。`)),
            final ? [
              h("label", { class: "f" }, h("span", {}, "正向提示詞"), h("textarea", { id: "il-pos", rows: "7" }, final.positive)),
              h("label", { class: "f" }, h("span", {}, "負面提示詞"), h("textarea", { id: "il-neg", rows: "2" }, final.negative)),
              (final.notes && final.notes.length) ? h("div", { class: "small muted" }, `標籤檢查：${final.notes.join("；")}`) : null,
              h("div", { class: "row" },
                h("button", { class: "sm", id: "il-copy" }, "複製正向提示詞"),
                h("span", { class: "grow" }),
                h("button", { class: "primary", id: "il-gen" }, `送 ${genName()} 出圖`)),
            ] : null))
          : null));
      bind();
    };

    const collect = () => {
      el.querySelectorAll("[data-k]").forEach((i) => { D[i.dataset.k] = i.type === "number" ? parseInt(i.value, 10) : i.value; });
      const ps = el.querySelector("#il-passage");
      if (ps) D.passage = ps.value;
      el.querySelectorAll("[data-act]").forEach((i) => { D.chars[+i.dataset.act].action = i.value; });
      el.querySelectorAll("[data-pos]").forEach((i) => { D.chars[+i.dataset.pos].position = i.value; });
      el.querySelectorAll("[data-outfit]").forEach((i) => { D.chars[+i.dataset.outfit].outfit_mode = i.value; });
      el.querySelectorAll("[data-stage]").forEach((i) => { D.chars[+i.dataset.stage].stage_id = i.value; });
      el.querySelectorAll("[data-tx]").forEach((i) => { if (D.texts[+i.dataset.tx]) D.texts[+i.dataset.tx][i.dataset.tf] = i.value; });
      const sz = el.querySelector("#il-size");
      if (sz) { const [w, hh] = sz.value.split("x").map(Number); D.width = w; D.height = hh; }
    };

    const loadEnts = async () => {
      const text = isCh ? (D.passage || "") : "";
      const r = await FE.api(B("/illust/detect"), { method: "POST", body: { text, target } });
      const cards = {};
      r.entities.forEach((e) => { cards[e.name] = e.card || {}; });
      r.all.forEach((e) => { if (!cards[e.name]) cards[e.name] = null; });
      ents = { all: r.all, cards, found: r.entities };
      const full = {};
      for (const e of r.entities) full[e.name] = e;
      ents.full = full;
      if (!D.chars.length && !info.draft.chars) {
        D.chars = r.entities.filter((e) => e.kind === "角色").slice(0, 3).map((e) => ({
          name: e.name, file: e.file, tags: (e.card || {}).tags || "", description: (e.card || {}).description || "",
          body_tags: (e.card || {}).body_tags || "", outfit_tags: (e.card || {}).outfit_tags || "",
          stages: (e.card || {}).stages || [], outfits: (e.card || {}).outfits || [],
          outfit_mode: "default", stage_id: "", position: "", action: "",
        }));
        D.places = r.entities.filter((e) => e.kind !== "角色").slice(0, 2).map((e) => ({ name: e.name, file: e.file, tags: (e.card || {}).tags || "", description: (e.card || {}).description || "" }));
      } else {
        D.chars.forEach((c) => {
          const hit = r.all.find((x) => (c.file && x.file === c.file) || x.name === c.name);
          if (hit && hit.stages) c.stages = hit.stages;
          if (hit && hit.outfits) c.outfits = hit.outfits;
        });
      }
    };
    const cardOf = async (name) => {
      if (ents.full[name]) return ents.full[name];
      const e = ents.all.find((x) => x.name === name);
      const r = await FE.api(B("/illust/detect"), { method: "POST", body: { text: name, target } });
      const hit = r.entities.find((x) => x.name === name) || e;
      ents.full[name] = hit;
      return hit;
    };

    // 出圖進度輪詢：同一個區塊只跑一個；結束時重新讀圖片清單，有新圖就重畫（不用按 F5）
    let polling = false;
    const pollQueue = async (justSubmitted) => {
      if (polling) { if (justSubmitted) pollAgain = true; return; }
      polling = true;
      let idleChecks = 0;
      try {
        for (;;) {
          if (!el.isConnected || !el.querySelector(".ill-card")) return;      // 換頁或換分頁了
          let list;
          try { list = await FE.api("/api/illust/queue?book=" + enc(S.book)); } catch (e) { return; }
          const mine = list.filter((x) => x.target === target);
          const active = mine.filter((x) => x.status === "queued" || x.status === "running");
          const q = el.querySelector("#il-q");
          const others = list.filter((x) => x.target !== target && (x.status === "queued" || x.status === "running")).length;
          if (q) {
            const qNodes = [
              ...active.map((x) => (x.status === "running"
                ? (x.backend === "comfy"
                  ? h("div", { class: "ill-prog" },
                    h("span", {}, `ComfyUI ${x.phase === "pending" ? "排隊中" : "出圖中"}（${x.profile}，${x.elapsed || 0} 秒）`),
                    h("div", { class: "bar indet" }, h("i", {})),
                    h("button", { class: "sm", "data-cancel": String(x.id) }, "停止"))
                  : h("div", { class: "ill-prog" },
                    h("span", {}, `Forge 出圖中 ${Math.round(x.progress * 100)}%${x.eta ? `（約 ${Math.ceil(x.eta)} 秒）` : ""}`),
                    h("div", { class: "bar" }, h("i", { style: "width:" + Math.round(x.progress * 100) + "%" })),
                    h("button", { class: "sm", "data-cancel": String(x.id) }, "停止")))
                : h("div", {}, `排隊中（seed ${x.seed}）`, h("button", { class: "sm", "data-cancel": String(x.id) }, "取消")))),
              ...(others ? [h("div", { class: "muted" }, `另外還有 ${others} 張在排隊`)] : []),
              ...mine.filter((x) => x.status === "error" && Date.now() / 1000 - x.created < 600).slice(-1)
                .map((x) => h("div", { class: "err" }, `出圖失敗：${x.error}`)),
            ];
            q.replaceChildren(...qNodes);
            q.querySelectorAll("[data-cancel]").forEach((b) => {
              b.onclick = () => FE.api("/api/illust/queue/" + b.dataset.cancel + "/cancel", { method: "POST" });
            });
          }
          if (!active.length) {
            const fresh = await FE.api(B("/illust?target=" + enc(target)));
            const known = new Set(info.images.map((im) => im.file));
            if (fresh.images.some((im) => !known.has(im.file)) || fresh.images.length !== info.images.length) {
              collect();
              info = fresh;
              render();
            }
            // 剛送出時佇列可能還沒反應過來：多看兩次再停
            if (!(justSubmitted || pollAgain) || ++idleChecks >= 3) return;
          } else {
            idleChecks = 0;
          }
          pollAgain = false;
          await new Promise((r) => setTimeout(r, 1200));
        }
      } finally {
        polling = false;
      }
    };
    let pollAgain = false;

    const bindChars = () => {
      const lb = el.querySelector("#il-load-ents");
      if (lb) lb.onclick = async () => {
        collect();
        entsLoading = true;
        const c0 = el.querySelector("#il-chars");
        if (c0) { c0.replaceChildren(h("div", {}, charRows())); }
        try {
          await loadEnts();
        } catch (e) {
          FE.fail(e);
        } finally {
          entsLoading = false;
        }
        const c = el.querySelector("#il-chars");
        if (c) { c.replaceChildren(h("div", {}, charRows())); bindChars(); }
      };
      el.querySelectorAll("[data-ch]").forEach((cb) => {
        cb.onchange = async () => {
          collect();
          const name = cb.dataset.ch;
          if (cb.checked) {
            const e = await cardOf(name);
            D.chars.push({
              name, file: e.file, tags: (e.card || {}).tags || "", description: (e.card || {}).description || "",
              body_tags: (e.card || {}).body_tags || "", outfit_tags: (e.card || {}).outfit_tags || "",
              stages: (e.card || {}).stages || [], outfits: (e.card || {}).outfits || [],
              outfit_mode: "default", stage_id: "", position: "", action: "",
            });
          } else D.chars = D.chars.filter((c) => c.name !== name);
          final = null;
          render();
        };
      });
      el.querySelectorAll("[data-pl]").forEach((cb) => {
        cb.onchange = async () => {
          collect();
          const name = cb.dataset.pl;
          if (cb.checked) {
            const e = await cardOf(name);
            D.places = [...(D.places || []), { name, file: e.file, tags: (e.card || {}).tags || "", description: (e.card || {}).description || "" }];
          } else D.places = (D.places || []).filter((p) => p.name !== name);
          final = null;
          render();
        };
      });
    };

    const bind = () => {
      const q = (sel) => el.querySelector(sel);
      const profSel = q("#il-prof");
      if (profSel) profSel.onchange = () => { collect(); final = null; render(); };
      const txAdd = q("#il-txadd");
      if (txAdd) txAdd.onclick = () => { collect(); D.texts.push({ text: "", kind: "title", pos: "t", size: "l", font: "", color: "" }); final = null; render(); };
      el.querySelectorAll("[data-txdel]").forEach((b) => {
        b.onclick = () => { collect(); D.texts.splice(+b.dataset.txdel, 1); final = null; render(); };
      });
      const bookTitle = q("#il-booktitle");
      if (bookTitle) bookTitle.onchange = (ev) => {
        collect();
        if (ev.target.checked) D.texts.unshift({ text: bookName(), kind: "title", pos: "t", size: "l", font: "", color: "", book: true });
        else D.texts = D.texts.filter((x) => !x.book);
        D.texts = D.texts.slice(0, 6); final = null; render();
      };
      el.querySelectorAll(".ill-thumb").forEach((node) => {
        node.onclick = () => imageModal(target, info.images[+node.dataset.i], reload, (img) => {
          open = true;
          OPEN_TARGETS.add(target);
          final = { positive: img.prompt, negative: img.negative || "", notes: [] };
          D.seed = img.seed || -1;
          render();
        });
      });
      const refBtn = q("#il-ref-find");
      if (refBtn) {
        refBtn.onclick = () => openRefImageModal(target, info.label || "", isEnt, (r) => {
          reload();
          if (r && r.vcard && isEnt) FE.route();
        });
      }
      const pasteBtn = q("#il-paste");
      if (pasteBtn) {
        pasteBtn.onclick = async () => {
          if (!navigator.clipboard || !navigator.clipboard.read) {
            FE.toast("請直接按 Ctrl+V 貼上剪貼簿圖片或截圖");
            return;
          }
          try {
            const items = await navigator.clipboard.read();
            const payload = [];
            for (const item of items) {
              const imgType = item.types.find((t) => t.startsWith("image/"));
              if (imgType) {
                const blob = await item.getType(imgType);
                payload.push(await blobToUploadItem(blob, `paste_${payload.length + 1}.png`));
              }
            }
            if (!payload.length) {
              FE.toast("剪貼簿裡沒有圖片；也可以直接按 Ctrl+V 貼上圖片或圖片網址", "err");
              return;
            }
            await FE.api(B("/illust/upload"), { method: "POST", body: { target, files: payload } });
            FE.toast(`已從剪貼簿貼上 ${payload.length} 張圖片`);
            reload();
          } catch (e) {
            FE.toast("請直接按 Ctrl+V 貼上剪貼簿圖片或截圖");
          }
        };
      }
      if (!el._nsPasteBound) {
        el._nsPasteBound = true;
        const onPagePaste = (ev) => {
          if (!document.body.contains(el)) {
            window.removeEventListener("paste", onPagePaste);
            return;
          }
          if (el.offsetParent === null) return; // 隱藏在未選中子分頁時不攔截
          if (document.querySelector(".modal-box")) return; // 彈窗開啟時交給彈窗處理
          const tEl = ev.target;
          const inText = tEl && ["INPUT", "TEXTAREA"].includes(tEl.tagName);
          const hasImg = Array.from((ev.clipboardData && ev.clipboardData.items) || []).some((x) => x.kind === "file" && (x.type || "").startsWith("image/"));
          if (inText && !hasImg) return;
          uploadClipboardEvent(ev, el._nsPasteTarget, {
            isEnt: el._nsPasteIsEnt,
            setMain: false,
            reverseVcard: false,
            onDone: () => { if (el._nsPasteReload) el._nsPasteReload(); },
          });
        };
        window.addEventListener("paste", onPagePaste);
      }
      el._nsPasteTarget = target;
      el._nsPasteIsEnt = isEnt;
      el._nsPasteReload = reload;
      q("#il-up").onchange = async (ev) => {
        try {
          const files = await readFiles(ev.target);
          await FE.api(B("/illust/upload"), { method: "POST", body: { target, files } });
          FE.toast(`已上傳 ${files.length} 張`);
          reload();
        } catch (e) { FE.fail(e); }
      };
      const autoBtn = q("#il-auto");
      if (autoBtn) {
        autoBtn.onclick = async () => {
          collect();
          const setBtn = (label, busy = true) => {
            const b = q("#il-auto");
            if (b) { b.disabled = busy; b.textContent = label; }
          };
          const prov = (q("#il-prov") && q("#il-prov").value) || cfg.provider || Panel.prov();
          try {
            open = true;
            OPEN_TARGETS.add(target);
            setBtn("挑角色出場段落…");
            const pr = await FE.api(B("/illust/pick"), { method: "POST", body: { chapter: opts.chapter, mode: "character" } });
            const best = (pr.passages || [])[0];
            if (!best || !best.text || !best.text.trim()) {
              FE.toast("本章沒有可挑選的正文段落", "err");
              setBtn("⚡ 自動章節插圖", false);
              return;
            }
            D.passage = best.text;
            picks = null;
            D.chars = [];
            D.places = [];
            info.draft = {};
            setBtn("偵測角色與地點…");
            await loadEnts();
            render();
            setBtn("AI 產生畫面描述…");
            const params = { target, passage: D.passage, chars: D.chars.map((c) => c.name), places: (D.places || []).map((p) => p.name) };
            await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft: D } });
            const job = await FE.api(B("/jobs"), { method: "POST", body: { action: "illust_prompt", params, provider: prov } });
            Panel.attach(job);
            const j = await waitJob(job.id);
            if (j.status !== "done") {
              FE.toast("自動產生畫面描述失敗，詳情看右側面板", "err");
              render();
              return;
            }
            info = await FE.api(B("/illust?target=" + enc(target)));
            Object.assign(D, info.draft || {});
            setBtn("組裝提示詞並送出圖…");
            final = await FE.api(B("/illust/assemble"), { method: "POST", body: { target, draft: D, backend: effBackend, profile: isComfy ? D.profile : null } });
            await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft: D } });
            setBtn("檢查 VRAM 並送出圖…");
            if (!(await ensureVramReadyForGen())) { render(); return; }
            await FE.api(B("/illust/generate"), {
              method: "POST",
              body: {
                target, positive: final.positive, negative: final.negative, seed: -1, count: 1,
                width: D.width, height: D.height, draft: D, backend: effBackend, profile: isComfy ? D.profile : null,
              },
            });
            render();
            FE.toast(`已自動完成並送到 ${genName()} 出圖（1 張）`);
            pollQueue(true);
          } catch (e) {
            FE.fail(e);
            render();
          }
        };
      }
      q("#il-toggle").onclick = () => {
        collect();
        open = !open;
        if (open) OPEN_TARGETS.add(target);
        else OPEN_TARGETS.delete(target);
        render();
      };
      if (!open) return;
      bindChars();
      const pick = async (mode) => {
        collect();
        try {
          const r = await FE.api(B("/illust/pick"), { method: "POST", body: { chapter: opts.chapter, mode } });
          picks = r.passages;
          render();
        } catch (e) { FE.fail(e); }
      };
      const btnH = q("#il-pick-h"), btnA = q("#il-pick-a"), btnC = q("#il-pick-c");
      if (btnH) btnH.onclick = () => pick("highlight");
      if (btnA) btnA.onclick = () => pick("action");
      if (btnC) btnC.onclick = () => pick("character");
      el.querySelectorAll(".ill-pick").forEach((d) => {
        d.onclick = async () => {
          collect();
          D.passage = picks[+d.dataset.p].text;
          picks = null;
          D.chars = [];
          info.draft = {};
          await loadEnts();
          render();
        };
      });
      q("#il-zh").onclick = async () => {
        collect();
        const text = isCh ? D.passage : (opts.entityText || "");
        if (!text.trim()) return FE.toast(isCh ? "請先挑一段片段" : "沒有可以查的文字", "err");
        try {
          const r = await FE.api("/api/illust/zh", { method: "POST", body: { text } });
          if (!r.has_dict) return FE.toast("找不到中文對照表：到「設定 → 插畫」填 Forge 資料夾（會自動找 tagcomplete 的對照表）", "err");
          zh = r.tags;
          render();
        } catch (e) { FE.fail(e); }
      };
      el.querySelectorAll(".chip.add").forEach((c) => {
        c.onclick = () => { collect(); D.scene_tags = tagAppend(D.scene_tags, c.dataset.tag); render(); };
      });
      q("#il-styles").onclick = () => { collect(); pickStyles(D.styles, (sel) => { D.styles = sel; render(); }); };
      if (window.attachTagComplete) {
        el.querySelectorAll("[data-act]").forEach((inp) => attachTagComplete(inp));
        ["action_tags", "scene_tags", "composition", "extra"].forEach((k) => attachTagComplete(q(`[data-k="${k}"]`)));
        attachTagComplete(q('[data-k="artist"]'), { mode: "artist" });
        attachTagComplete(q("#il-pos"));
        attachTagComplete(q("#il-neg"));
      }
      q("#il-ai").onclick = async () => {
        collect();
        if (isCh && !D.passage.trim()) return FE.toast("請先挑一段要畫的片段", "err");
        const prov = q("#il-prov").value;
        const params = { target, passage: D.passage, chars: D.chars.map((c) => c.name), places: (D.places || []).map((p) => p.name) };
        try {
          await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft: D } });
          const job = await FE.api(B("/jobs"), { method: "POST", body: { action: "illust_prompt", params, provider: prov } });
          Panel.attach(job);
          const btn = q("#il-ai");
          if (btn) { btn.disabled = true; btn.textContent = "AI 產生中……"; }
          const j = await waitJob(job.id);
          if (j.status !== "done") { FE.toast("產生失敗，詳情看右側面板", "err"); render(); return; }
          info = await FE.api(B("/illust?target=" + enc(target)));
          Object.assign(D, info.draft || {});
          final = null;
          render();
        } catch (e) { FE.fail(e); render(); }
      };
      q("#il-asm").onclick = async () => {
        collect();
        try {
          if (isCh && D.passage && D.passage.trim() && !ents && !(D.chars && D.chars.length)) {
            await loadEnts();
          }
          final = await FE.api(B("/illust/assemble"), { method: "POST", body: { target, draft: D, backend: effBackend, profile: isComfy ? D.profile : null } });
          await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft: D } });
          render();
        } catch (e) { FE.fail(e); }
      };
      const copyBtn = q("#il-copy");
      if (copyBtn) copyBtn.onclick = () => navigator.clipboard.writeText(q("#il-pos").value).then(() => FE.toast("已複製"));
      const genBtn = q("#il-gen");
      if (genBtn) genBtn.onclick = async () => {
        collect();
        final.positive = q("#il-pos").value;
        final.negative = q("#il-neg").value;
        try {
          if (!(await ensureVramReadyForGen())) return;
          await FE.api(B("/illust/generate"), {
            method: "POST",
            body: {
              target, positive: final.positive, negative: final.negative, seed: D.seed, count: +D.count,
              width: D.width, height: D.height, draft: D, backend: effBackend, profile: isComfy ? D.profile : null,
            },
          });
          FE.toast(`已送到 ${genName()}`);
          pollQueue(true);
        } catch (e) { FE.fail(e); }
      };
    };

    render();
    pollQueue();
  }

  async function renderBookArtStyle(body, signal) {
    const [cfgR, ov] = await Promise.all([illCfg(), FE.api(B("/illust/overview"), { signal })]);
    const bs = (ov && ov.style) || {};
    let styles = bs.styles || [];
    const profs = (cfgR.config && cfgR.config.comfy_profiles) || [];
    const mossProf = profs.find((p) => p.kind === "moss");
    const draw = () => {
      const artistInput = h("input", { type: "text", id: "bs-artist", value: bs.artist || "" });
      const extraInput = h("input", { type: "text", id: "bs-extra", value: bs.extra || "" });
      const negInput = h("input", { type: "text", id: "bs-neg", value: bs.negative_extra || "" });
      const curBackend = bs.backend !== undefined ? (bs.backend || "") : "comfy";
      const backendSel = h("select", { id: "bs-backend" },
        [
          ["comfy", "ComfyUI（預設）"],
          ["forge", "Forge / WebUI"],
          ["", `跟隨全域（${(cfgR.config && cfgR.config.backend === "forge") ? "Forge" : "ComfyUI"}）`],
        ].map(([v, lbl]) => h("option", { value: v, selected: curBackend === v }, lbl)));
      const curProfId = bs.comfy_profile || (mossProf ? mossProf.id : "");
      const profSel = h("select", { id: "bs-profile" },
        h("option", { value: "", selected: !curProfId }, mossProf ? `預設（${mossProf.name}）` : "跟隨全域預設"),
        profs.map((p) => h("option", { value: p.id, selected: p.id === curProfId },
          p.name + (p.kind === "moss" ? " [MOSS]" : ""))));
      const profWrap = h("label", { class: "f" }, h("span", {}, "預設出圖設定清單（ComfyUI）"), profSel);
      const syncBackend = () => {
        const isForge = backendSel.value === "forge";
        profWrap.style.opacity = isForge ? ".5" : "";
        profSel.disabled = isForge;
      };
      backendSel.onchange = syncBackend;
      syncBackend();
      const sizeSel = h("select", { id: "bs-size" },
        h("option", { value: "" }, `用全域預設（${cfgR.config.width}×${cfgR.config.height}）`),
        cfgR.sizes.map(([n, w, hh]) => h("option", { value: w + "x" + hh, selected: w === bs.width && hh === bs.height }, n + " " + w + "×" + hh)));
      const csizeSel = h("select", { id: "bs-csize" },
        cfgR.sizes.map(([n, w, hh]) => h("option", { value: w + "x" + hh, selected: w === bs.cover_width && hh === bs.cover_height }, n + " " + w + "×" + hh)));
      const mossCleanBox = h("input", { type: "checkbox", id: "bs-moss-clean", checked: bs.moss_clean_tags !== false });
      const pickBtn = h("button", { class: "sm", id: "bs-st" }, "選畫風…");
      const saveBtn = h("button", { class: "primary", id: "bs-save" }, "儲存");
      const stylesLine = h("span", { class: "row" },
        h("span", {}, styles.length ? styles.join("　＋　") : h("span", { class: "muted" }, "不套用")),
        pickBtn);
      body.replaceChildren(FE.section("本書畫風", { color: "accent", id: "ns-ill-bookstyle", style: "max-width:820px" },
        h("p", { class: "muted small", style: "margin:0" }, "這本書所有插圖的預設值；每張圖出圖時還可以再改。品質、分級、負面提示詞的全域預設在「設定 → 插畫」。"),
        h("div", { class: "f" }, h("span", {}, "畫風"), stylesLine),
        h("div", { class: "grid g2" },
          h("label", { class: "f" }, h("span", {}, "預設出圖執行者"), backendSel),
          profWrap,
          h("label", { class: "f" }, h("span", {}, "畫師標籤（會自動加 @）"), artistInput),
          h("label", { class: "f" }, h("span", {}, "每張都加的標籤"), extraInput),
          h("label", { class: "f" }, h("span", {}, "每張都加的負面提示詞"), negInput),
          h("label", { class: "f" }, h("span", {}, "插圖尺寸"), sizeSel),
          h("label", { class: "f" }, h("span", {}, "封面尺寸"), csizeSel)),
        h("label", { class: "cb", style: "margin-top:8px" },
          mossCleanBox,
          " MOSS 精簡標籤：有「英文描述」時只保留構圖／鏡頭與額外標籤，省略重複的動作／場景標籤（不影響 Anima）"),
        h("div", { class: "row" }, h("span", { class: "grow" }), saveBtn)));
      pickBtn.onclick = () => pickStyles(styles, (sel) => { styles = sel; draw(); });
      saveBtn.onclick = async () => {
        const [w, hh] = (sizeSel.value || "x").split("x").map((x) => parseInt(x, 10) || null);
        const [cw, chh] = csizeSel.value.split("x").map(Number);
        try {
          const saved = await FE.api(B("/illust/style"), {
            method: "POST", signal,
            body: {
              styles, artist: artistInput.value.trim(), extra: extraInput.value.trim(),
              negative_extra: negInput.value.trim(), width: w, height: hh, cover_width: cw, cover_height: chh,
              backend: backendSel.value, comfy_profile: profSel.value,
              moss_clean_tags: mossCleanBox.checked,
            },
          });
          Object.assign(bs, saved || {});
          FE.toast("已儲存");
        } catch (e) { FE.fail(e); }
      };
    };
    return draw();
  }

  async function render(ctx) {
    const signal = ctx.signal;
    const t = ctx.query.t || "總覽";
    if (t === "本書畫風" || t === "art_style") {
      FE.go("#/b/" + enc(S.book) + "/bible?t=art_style");
      return;
    }
    const tabs = ["總覽", "封面"];
    const body = h("div", { id: "il-body" });
    const cfgR = await illCfg();
    const overviewP = (t === "總覽") ? FE.api(B("/illust/overview"), { signal }) : null;
    const alertNode = (!cfgR.config.forge_url || cfgR.sheet_error)
      ? h("div", { class: "alert warn", style: "margin-bottom:10px" }, h("span", { class: "t" }, cfgR.sheet_error || ""))
      : null;

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "插圖"),
          h("div", { class: "sub" }, "每章、每個角色或地點都可以有插圖，全部選用。圖存在書資料夾的 ", h("code", {}, "插圖"), " 裡（預設不進 git）"))),
      tabsNodeOf(t, tabs),
      alertNode,
      body);

    if (t === "封面") return renderIllust(body, "cover", { open: true });

    const o = await overviewP;
    const link = (it) => (it.target === "cover" ? "#/b/" + enc(S.book) + "/illust?t=" + enc("封面")
      : it.target.startsWith("chapter:") ? "#/b/" + enc(S.book) + "/ch/" + it.target.split(":")[1] + "?tab=illust"
        : "#/b/" + enc(S.book) + "/bible?t=" + enc(nsShared.normId("bible_tab", it.target.split("/")[1])) + "&f=" + enc(it.target.slice(7)));
    body.replaceChildren(o.items.length
      ? h("div", { class: "ill-overview" }, o.items.map((it) => h("a", { class: "ill-ov", href: link(it) },
        h("img", { loading: "lazy", src: thumbUrl(it.main), alt: "" }),
        h("div", {}, h("b", {}, it.label), " ", h("span", { class: "muted small" }, `${it.count} 張`)))))
      : h("div", { class: "card empty" },
        h("div", { class: "big" }, "✎"),
        "還沒有任何插圖。",
        h("br"),
        "到章節頁的「插圖」分頁、設定集的角色，或這裡的「封面」開始。"));
  }

  function tabsNodeOf(t, tabs) {
    return h("div", { class: "tabs" }, tabs.map((x) => h("button", {
      class: "tab" + (x === t ? " active" : ""),
      onclick: () => FE.go("#/b/" + enc(S.book) + "/illust?t=" + enc(x)),
    }, x)));
  }

  window.renderIllust = renderIllust;
  window.renderBookArtStyle = renderBookArtStyle;
  nsPage("b/:book/illust", "illust", { book: true }, render);
})();
