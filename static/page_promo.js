/* 宣傳頁：圖卡（PNG）與提案簡報（單檔 HTML）。
   文字與圖片位置由 studio/promo.py 從書的設定整理，不呼叫 AI；使用者可以先改字再出。
   圖卡：預覽與輸出用同一份 DOM。預覽放在 shadow DOM（不受本站樣式影響），輸出時包進 SVG foreignObject 畫到 canvas。
   簡報由後端寫進書的 export/，播放走 /exports/{name}?view=1（回應帶 CSP sandbox）。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtTime } = nsShared;
  const enc = encodeURIComponent;

  const SIZES = { square: [1080, 1080, "方形 1080×1080"], portrait: [1080, 1350, "直式 1080×1350"], story: [1080, 1920, "限時動態 1080×1920"], wide: [1200, 675, "橫式 1200×675"] };
  const KINDS = { hook: "一句話介紹", quote: "金句", character: "角色", points: "賣點", update: "新章通知" };

  const CARD_CSS = `*{box-sizing:border-box;margin:0}
.pc{position:relative;display:grid;grid-template-columns:76px 1fr;background:var(--bg);color:var(--ink);overflow:hidden;font-family:"Noto Serif TC","Source Han Serif TC","PMingLiU","Yu Mincho",Georgia,serif}
.sp{background:var(--spine);color:var(--on);writing-mode:vertical-rl;display:flex;align-items:center;justify-content:space-between;padding:56px 0;font-size:26px;line-height:1;letter-spacing:.16em;white-space:nowrap;overflow:hidden}
.in{display:grid;min-height:0;min-width:0;height:100%}
.pic{width:100%;height:100%;object-fit:cover;object-position:50% 20%;display:block}
.has .in{grid-template-rows:58fr 42fr}.has .in>*{min-height:0;min-width:0}
.wide.has .in{grid-template-rows:none;grid-template-columns:1fr 44%}.wide.has .pic{order:2;height:675px}
.m{display:flex;flex-direction:column;justify-content:center;padding:76px 84px;overflow:hidden;min-height:0}
.has .m{padding:40px 64px}
.hd{font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC","Yu Gothic",system-ui,sans-serif;color:var(--accent);font-size:calc(var(--fs)*.62);line-height:1.4;font-weight:600;margin-block-end:.7em}
.character .hd{font-family:inherit;font-size:calc(var(--fs)*1.5);line-height:1.2;margin-block-end:.45em}
.bg{font-size:var(--fs);line-height:1.6;font-weight:500;text-wrap:balance}
.bg p+p{margin-block-start:.35em}
.points .bg p+p{border-block-start:2px solid color-mix(in srgb,var(--ink) 18%,transparent);padding-block-start:.5em;margin-block-start:.5em}
.ft{font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC","Yu Gothic",system-ui,sans-serif;color:var(--sub);font-size:max(20px,calc(var(--fs)*.42));line-height:1.5;margin-block-start:1.6em}
.v .m{writing-mode:vertical-rl;justify-content:center}.n{text-combine-upright:all}`;

  const dataUrl = (blob) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(blob); });
  const pick = (map, cur, fn) => h("select", { onchange: (e) => fn(e.target.value) }, Object.entries(map).map(([k, v]) => h("option", { value: k, selected: k === cur }, v)));

  async function render(ctx) {
    const signal = ctx.signal;
    const d = await FE.api(B("/promo"), { signal });
    const themes = Object.fromEntries(Object.entries(d.themes).map(([k, v]) => [k, v.label]));
    const last = d.chapters[d.chapters.length - 1];
    const card = { kind: "hook", size: "square", theme: d.saved.theme || "vermilion", image: "", vertical: false, head: "", text: "", foot: "" };
    const imgCache = {};

    // ── 圖卡 ──
    const host = h("div", { id: "pm-preview", style: "position:relative;overflow:hidden;border:1px solid var(--line)" });
    const root = host.attachShadow({ mode: "open" });

    function build() {
      const [w, ht] = SIZES[card.size];
      const t = d.themes[card.theme];
      const el = document.createElement("div");
      el.className = ["pc", card.kind, card.size, card.image && imgCache[card.image] ? "has" : "", card.vertical ? "v" : ""].join(" ");
      el.style.cssText = `width:${w}px;height:${ht}px;` + ["bg", "ink", "sub", "spine", "on", "accent"].map((k) => `--${k}:${t[k]}`).join(";");
      // 直排時一到三位的數字立起來（第12章），不要躺著
      const put = (x, text) => (card.vertical ? text.split(/(?<!\d)(\d{1,3})(?!\d)/) : [text]).forEach((s, i) => {
        if (i % 2) { const n = document.createElement("span"); n.className = "n"; n.textContent = s; x.append(n); } else x.append(s);
      });
      const mk = (cls, parent, text) => { const x = document.createElement("div"); x.className = cls; if (text) put(x, text); parent.append(x); return x; };
      const sp = mk("sp", el);
      [d.title, d.author].filter(Boolean).forEach((x) => { const s = document.createElement("span"); s.textContent = x; sp.append(s); });
      const inner = mk("in", el);
      if (card.image && imgCache[card.image]) { const im = document.createElement("img"); im.className = "pic"; im.src = imgCache[card.image]; inner.append(im); }
      const m = mk("m", inner);
      if (card.head.trim()) mk("hd", m, card.head.trim());
      const big = mk("bg", m);
      card.text.split("\n").map((x) => x.trim()).filter(Boolean).forEach((x) => { const p = document.createElement("p"); put(p, x); big.append(p); });
      if (card.foot.trim()) mk("ft", m, card.foot.trim());
      return el;
    }
    // 字級從大往小試，直到裝得下
    function fit(el) {
      const m = el.querySelector(".m");
      let n = card.size === "wide" ? 54 : 76;
      for (;;) {
        el.style.setProperty("--fs", n + "px");
        if ((m.scrollHeight <= m.clientHeight && m.scrollWidth <= m.clientWidth) || n <= 18) break;
        n -= 2;
      }
      return n > 18 || (m.scrollHeight <= m.clientHeight && m.scrollWidth <= m.clientWidth);
    }
    const tight = h("div", { class: "muted small", hidden: true }, "字太多，放不下。請刪短內文或換大一點的尺寸。");
    function draw() {
      const [w, ht] = SIZES[card.size];
      const el = build();
      const style = document.createElement("style");
      style.textContent = CARD_CSS;
      const k = Math.min((host.parentElement ? host.parentElement.clientWidth : 480) / w, 620 / ht);
      host.style.width = w * k + "px";
      host.style.height = ht * k + "px";
      const wrap = document.createElement("div");
      wrap.style.cssText = `transform:scale(${k});transform-origin:0 0;width:${w}px;height:${ht}px`;
      wrap.append(el);
      root.replaceChildren(style, wrap);
      tight.hidden = fit(el);
    }
    async function toPng() {
      const [w, ht] = SIZES[card.size];
      const el = root.querySelector(".pc").cloneNode(true);
      const box = document.createElement("div");
      const style = document.createElement("style");
      style.textContent = CARD_CSS;
      box.append(style, el);
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${ht}"><foreignObject width="100%" height="100%">${new XMLSerializer().serializeToString(box)}</foreignObject></svg>`;
      const im = new Image();
      im.src = "data:image/svg+xml;charset=utf-8," + enc(svg);
      await im.decode();
      const c = document.createElement("canvas");
      c.width = w; c.height = ht;
      c.getContext("2d").drawImage(im, 0, 0);
      return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error(FE.t("圖卡轉成 PNG 失敗")))), "image/png"));
    }

    const headIn = h("input", { type: "text", id: "pm-head", oninput: (e) => { card.head = e.target.value; draw(); } });
    const textIn = h("textarea", { id: "pm-text", rows: 5, oninput: (e) => { card.text = e.target.value; draw(); } });
    const footIn = h("input", { type: "text", id: "pm-foot", oninput: (e) => { card.foot = e.target.value; draw(); } });
    const setText = (head, text, foot) => {
      Object.assign(card, { head, text, foot });
      headIn.value = head; textIn.value = text; footIn.value = foot;
      draw();
    };
    const imgSel = h("select", { id: "pm-image", disabled: !d.images.length }, h("option", { value: "" }, d.images.length ? "不放圖" : "這本書還沒有主圖"),
      d.images.map((x) => h("option", { value: x.target }, x.label)));
    async function setImage(target) {
      const it = d.images.find((x) => x.target === target);
      if (it && !imgCache[target]) {
        try {
          const r = await fetch(B("/illust/image?path=" + enc(it.path)), { signal });
          if (!r.ok) throw new Error(FE.t("讀不到圖片") + " " + it.path);
          imgCache[target] = await dataUrl(await r.blob());
        } catch (e) { if (!signal.aborted) FE.fail(e); return; }
      }
      card.image = it ? target : "";
      imgSel.value = card.image;
      draw();
    }
    imgSel.onchange = () => setImage(imgSel.value);

    const picker = h("div", { id: "pm-picker" });
    const quoteList = h("div", { id: "pm-quotes", style: "max-height:240px;overflow:auto;border:1px solid var(--line);margin-top:6px" });
    async function loadQuotes(no) {
      try {
        const ch = d.chapters.find((x) => x.no === no);
        const r = await FE.api(B("/promo/quotes/" + no), { signal });
        quoteList.replaceChildren(...(r.quotes.length ? r.quotes.map((q) => h("button", {
          type: "button", class: "ghost", style: "display:block;width:100%;text-align:start;white-space:normal;height:auto;border-radius:0",
          onclick: () => setText("", q, ch.label),
        }, q)) : [h("div", { class: "muted small", style: "padding:8px" }, "這一章沒有長度合適的句子，可以自己貼。")]));
      } catch (e) { FE.fail(e); }
    }
    const chSelect = (cur, fn) => h("select", { onchange: (e) => fn(parseInt(e.target.value, 10)) },
      d.chapters.map((c) => h("option", { value: String(c.no), selected: c.no === cur }, c.label)));
    const noText = () => h("div", { class: "muted small" }, "還沒有採用的正文。");
    function setKind(kind) {
      card.kind = kind;
      picker.replaceChildren();
      if (kind === "hook") setText("", d.hook, "");
      else if (kind === "points") setText("", d.selling.join("\n"), "");
      else if (kind === "character") {
        const use = (i) => { const c = d.characters[i]; setText(c.name, c.line, ""); setImage(c.target); };
        if (!d.characters.length) { setText("", "", ""); picker.append(h("div", { class: "muted small" }, "設定集裡還沒有寫了「一句話」的角色。")); return; }
        picker.append(h("label", { class: "f" }, h("span", {}, "哪個角色"),
          h("select", { onchange: (e) => use(parseInt(e.target.value, 10)) }, d.characters.map((c, i) => h("option", { value: String(i) }, c.name)))));
        use(0);
      } else if (!last) { setText("", "", ""); picker.append(noText()); }
      else if (kind === "quote") {
        setText("", "", last.label);
        picker.append(h("label", { class: "f" }, h("span", {}, "從哪一章挑句子"), chSelect(last.no, loadQuotes)), quoteList);
        loadQuotes(last.no);
      } else {
        const use = (no) => setText(d.chapters.find((c) => c.no === no).label, d.hook, d.author);
        picker.append(h("label", { class: "f" }, h("span", {}, "哪一章"), chSelect(last.no, use)));
        use(last.no);
      }
    }
    const pngBtn = h("button", { class: "primary", id: "pm-png" }, "下載 PNG");
    pngBtn.onclick = async () => {
      if (!card.text.trim() && !card.head.trim()) { FE.toast("先填上要放的文字", "err"); return; }
      pngBtn.disabled = true;
      try {
        const url = URL.createObjectURL(await toPng());
        h("a", { href: url, download: `${d.title}_${card.kind}_${SIZES[card.size][0]}x${SIZES[card.size][1]}.png`.replace(/[\\/:*?"<>|]/g, "") }).click();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      } catch (e) { FE.fail(e); } finally { pngBtn.disabled = false; }
    };

    // ── 提案簡報 ──
    const saved = d.saved.slides && d.saved.slides.length ? d.saved : null;
    let slides = saved ? saved.slides : d.slides.map((s) => Object.assign({ on: true }, s));
    const slideBox = h("div", { id: "pm-slides" });
    const spoil = h("input", { type: "checkbox", id: "pm-spoil", checked: !!(saved && saved.spoilers) });
    const deckImg = h("input", { type: "checkbox", id: "pm-dimg", checked: !saved || saved.images !== false });
    const deckTitle = h("input", { type: "text", id: "pm-title", value: (saved && saved.title) || d.title });
    const deckAuthor = h("input", { type: "text", id: "pm-author", value: (saved && saved.author) || d.author });
    let deckTheme = card.theme;
    const result = h("div", { id: "pm-result" });
    const drawSlides = () => slideBox.replaceChildren(...slides.map((s, i) => h("div", { style: "display:grid;grid-template-columns:200px minmax(0,1fr);gap:12px;padding:10px 0;border-top:1px solid var(--line)" },
      h("div", {},
        h("label", { class: "cb" }, h("input", { type: "checkbox", checked: s.on !== false, "data-slide": s.id, onchange: (e) => { s.on = e.target.checked; } }), " " + (i + 1)),
        s.id === "cover" ? h("div", { class: "muted small" }, "封面") : h("input", { type: "text", "aria-label": "投影片標題", value: s.title, oninput: (e) => { s.title = e.target.value; } })),
      h("textarea", { rows: Math.min(8, Math.max(2, s.text.split("\n").length + 1)), "aria-label": "投影片內容", oninput: (e) => { s.text = e.target.value; } }, s.text))));
    const reload = async () => {
      try {
        slides = (await FE.api(B("/promo?spoilers=" + (spoil.checked ? 1 : 0)), { signal })).slides.map((s) => Object.assign({ on: true }, s));
        drawSlides();
        return true;
      } catch (e) { FE.fail(e); return false; }
    };
    let edited = !!saved;
    slideBox.addEventListener("input", () => { edited = true; });
    const askReload = async () => {
      if (edited && !(await FE.confirm("重新從設定帶入？你在下面改過的文字會被換掉。"))) return false;
      if (!(await reload())) return false;
      edited = false;
      return true;
    };
    spoil.onchange = async () => { if (!(await askReload())) spoil.checked = !spoil.checked; };
    const goBtn = h("button", { class: "primary", id: "pm-deck" }, "產生簡報");
    goBtn.onclick = async () => {
      goBtn.disabled = true;
      try {
        const r = await FE.api(B("/promo/deck"), { method: "POST", signal, body: { slides, theme: deckTheme, images: deckImg.checked, spoilers: spoil.checked, title: deckTitle.value.trim(), author: deckAuthor.value.trim() } });
        const url = B("/exports/" + enc(r.file));
        result.replaceChildren(h("div", { class: "alert ok", style: "margin-top:12px" },
          h("span", { class: "k" }, "完成"), h("span", { class: "t" }, r.file, "（", FE.t(`${r.slides} 張投影片`), "，", fmtTime(Date.now() / 1000), "）"),
          h("a", { class: "btn sm primary", href: url + "?view=1", target: "_blank", rel: "noopener" }, "播放"), " ",
          h("a", { class: "btn sm", href: url, download: r.file }, "下載")));
      } catch (e) { FE.fail(e); } finally { goBtn.disabled = false; }
    };

    ctx.view(
      h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "宣傳"),
        h("div", { class: "sub" }, "用故事核心、設定集和正文做圖卡與提案簡報。文字直接取自這本書，不呼叫 AI。"))),
      FE.section("圖卡", { color: "accent", id: "ns-promo-card" },
        h("div", { style: "display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:24px;align-items:start" },
          h("div", {},
            h("div", { class: "grid g2" },
              h("label", { class: "f" }, h("span", {}, "種類"), pick(KINDS, card.kind, setKind)),
              h("label", { class: "f" }, h("span", {}, "尺寸"), pick(Object.fromEntries(Object.entries(SIZES).map(([k, v]) => [k, v[2]])), card.size, (v) => { card.size = v; draw(); })),
              h("label", { class: "f" }, h("span", {}, "配色"), pick(themes, card.theme, (v) => { card.theme = v; draw(); })),
              h("label", { class: "f" }, h("span", {}, "圖片"), imgSel)),
            d.lang === "en" ? null : h("label", { class: "cb" }, h("input", { type: "checkbox", id: "pm-vert", onchange: (e) => { card.vertical = e.target.checked; draw(); } }), " 直排"),
            picker,
            h("label", { class: "f" }, h("span", {}, "標題（選填）"), headIn),
            h("label", { class: "f" }, h("span", {}, "內文"), textIn),
            h("label", { class: "f" }, h("span", {}, "落款（選填）"), footIn),
            h("div", { class: "row", style: "margin-top:8px" }, pngBtn)),
          h("div", {}, host, tight))),
      FE.section("提案簡報", { color: "info", id: "ns-promo-deck" },
        h("p", { class: "muted small" }, "給編輯、平台或合作對象看的簡報。產生一個 HTML 檔，離線也能播放；用瀏覽器列印可以存成 PDF。"),
        h("div", { class: "grid g2" },
          h("label", { class: "f" }, h("span", {}, "書名"), deckTitle),
          h("label", { class: "f" }, h("span", {}, "作者（選填）"), deckAuthor),
          h("label", { class: "f" }, h("span", {}, "配色"), pick(themes, deckTheme, (v) => { deckTheme = v; }))),
        h("label", { class: "cb" }, deckImg, " 放入封面與角色主圖"),
        h("label", { class: "cb" }, spoil, " 包含結局與關鍵真相（會劇透）"),
        h("div", { class: "row", style: "margin:8px 0" }, h("span", { class: "muted small grow" }, "可以先改字；寫成「名稱：內容」的行會分兩欄。取消勾選的那張不會放進簡報。"),
          h("button", { class: "sm", type: "button", id: "pm-reload", onclick: askReload }, "重新從設定帶入")),
        slideBox,
        h("div", { class: "row", style: "margin-top:12px" }, h("span", { class: "grow" }), goBtn),
        result));
    drawSlides();
    setKind("hook");
  }

  nsPage("b/:book/promo", "promo", { book: true }, render);
})();
