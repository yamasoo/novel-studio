/* 大綱頁（轉移計畫 §8.2.6）：從 app.js 搬 viewOutline（原 1196-1220）、volCard（1099-1120）、
   bindVol（1148-1195）、showRevision（1121-1135）、applyRevision（1137-1146）。
   這五個只有大綱頁在用，所以整組留在本檔；bindVol 的綁定改在 volCard 建節點時直接掛 onclick，
   data-* 屬性照留（語意與舊版相同）。
   docView／Panel／S／B() 仍是 app.js 全域（docView 那批還沒搬），這裡直接呼叫並傳節點。 */
(function () {
  "use strict";

  const { h } = FE;
  const { bookPath, soft } = nsShared;

  const outlineHash = (file) => bookPath("/outline?f=" + encodeURIComponent(file));

  async function outlineSync(no, signal) {
    try {
      const r = await FE.api(B("/volumes/outline-sync"), { method: "POST", body: { volume: no }, signal });
      const warn = (r && r.warnings) || [];
      if (warn.length) FE.toast(warn.join("；"), "err");
      else FE.toast(FE.t("已同步全書大綱"));
      await FE.route();
    } catch (e) { FE.fail(e); }
  }

  async function adoptVolume(no, signal) {
    try {
      const r = await FE.api(B("/volumes/adopt"), { method: "POST", body: { volume: no }, signal });
      const warn = (r && r.warnings) || [];
      if (warn.length) FE.toast(warn.join("；"), "err");
      else FE.toast(FE.t("已採用第 {0} 卷卷綱", no));
      await FE.route();
    } catch (e) { FE.fail(e); }
  }

  async function cardCheck(a, z, signal) {
    try {
      const r = await FE.api(B("/card-check?from=" + a + "&to=" + z), { signal });
      const rows = r.findings || [];
      FE.modal({
        title: `${FE.t("章綱體檢")}（第 ${a}–${z} 章）`,
        body: rows.length
          ? h("div", { class: "card" },
            h("div", { class: "small muted" }, FE.t("把設定和章綱對照：提前登場（劇透風險）與久別重逢（設定說已退場）。")),
            rows.map((f) => h("div", { class: "row", style: "align-items:flex-start" },
              h("span", { class: "badge" }, f.kind),
              h("span", {}, FE.t("第 {0} 章", f.chapter) + "「" + f.name + "」：" + f.detail))))
          : h("div", { class: "card" }, h("p", {}, FE.t("章綱沒有發現衝突。"))),
        foot: (done) => [h("button", { class: "btn btn-primary", type: "button", onclick: () => done(true) }, FE.t("知道了"))],
      });
    } catch (e) { FE.fail(e); }
  }

  async function applyRevision(no, signal, close, choices) {
    if (!(await FE.confirm(FE.t("套用後會覆蓋正式卷綱（會先備份），確定嗎？")))) return;
    try {
      const body = choices ? { volume: no, choices } : { volume: no };
      const r = await FE.api(B("/volumes/revision/apply"), { method: "POST", body, signal });
      const warn = (r && r.warnings) || [];
      if (close) close();
      FE.toast(warn.length ? warn.join("；") : FE.t("已套用卷綱修訂"), warn.length ? "err" : undefined);
      await FE.route();
    } catch (e) { FE.fail(e); }
  }

  async function showRevision(no, signal) {
    try {
      const r = await FE.api(B("/volumes/revision/" + no), { signal });
      const choices = {};
      const blocks = NSRevision.blocksNode(r.blocks || [], choices, {
        leftLabel: FE.t("正式卷綱"), rightLabel: FE.t("修訂草稿"),
      });
      const allNew = h("button", { class: "btn sm", type: "button", onclick: () => blocks._pickAll("new") }, FE.t("全部採用修訂"));
      const allOld = h("button", { class: "btn sm", type: "button", onclick: () => blocks._pickAll("old") }, FE.t("全部保留原文"));
      let close = null;
      close = FE.modal({
        title: `${FE.t("卷綱修訂差異")}（第 ${no} 卷）`,
        wide: true,
        body: [
          h("p", { class: "muted small" }, FE.t("左右對照正式卷綱與修訂草稿。點左右任一邊選要保留的版本，按「套用修訂」才會覆蓋正式檔（會先備份）。")),
          r.stale ? NSRevision.staleBadge(true, r.official ? { rel: r.official, onAck: () => FE.route() } : {}) : null,
          h("div", { class: "row", style: "gap:6px;margin-bottom:8px" }, allNew, allOld),
          h("div", { style: "max-height:55vh;overflow:auto" }, blocks),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, FE.t("取消")),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: () => { done(true); applyRevision(no, signal, close, choices); },
          }, FE.t("套用修訂")),
        ],
      });
    } catch (e) { FE.fail(e); }
  }

  function volCard(v, signal) {
    const dim = (x) => h("span", { class: "muted small" }, FE.t("第 {0}–{1} 章", x.lo, x.hi) + (x.status ? nsShared.paren(FE.t(x.status)) : ""));
    const vols = (v.volumes || []).map((x) => h("div", { class: "row" },
      h("span", {}, x.name, " ", dim(x)),
      NSRevision.staleBadge(x.stale, { rel: x.rel, onAck: () => FE.route() }),
      h("span", { class: "grow" }),
      x.kind === "卷" ? [
        h("button", { class: "sm ai", "data-revise": String(x.no), onclick: () => Panel.openForm("volume_revise", { volume: String(x.no) }) }, nsShared.tx("修訂", "修訂（動作）")),
        h("button", { class: "sm", "data-sync": String(x.no), onclick: () => outlineSync(Number(x.no), signal) }, FE.t("同步大綱")),
      ] : null,
      h("button", { class: "sm", "data-check": x.lo + "-" + x.hi, onclick: () => cardCheck(Number(x.lo), Number(x.hi), signal) }, FE.t("章綱體檢")),
      h("button", { class: "sm ai", "data-card": x.lo + "-" + x.hi, onclick: () => Panel.openForm("chapter_cards", { from: Number(x.lo), to: Number(x.hi) }) }, FE.t("排這一卷的章綱"))));
    const drafts = (v.drafts || []).map((x) => h("div", { class: "row" },
      h("span", {}, FE.t("草稿") + "：" + x.name + " ", dim(x)),
      h("span", { class: "grow" }),
      h("button", { class: "sm", "data-open": x.rel, onclick: () => FE.go(outlineHash(x.rel)) }, FE.t("編輯")),
      h("button", { class: "sm ok", "data-adopt": String(x.no), onclick: () => adoptVolume(Number(x.no), signal) }, FE.t("採用"))));
    const revs = (v.revisions || []).map((x) => h("div", { class: "row" },
      h("span", {}, FE.t("卷綱修訂草稿") + "：" + x.name + " ", dim(x)),
      h("span", { class: "grow" }),
      h("button", { class: "sm", "data-open": x.rel, onclick: () => FE.go(outlineHash(x.rel)) }, FE.t("編輯")),
      h("button", { class: "sm", "data-diff": String(x.no), onclick: () => showRevision(Number(x.no), signal) }, FE.t("看差異")),
      h("button", { class: "sm ok", "data-revapply": String(x.no), onclick: () => applyRevision(Number(x.no), signal, null) }, FE.t("套用修訂"))));
    const plans = (v.plans || []).map((x) => h("div", { class: "row" },
      h("span", {}, FE.t("卷綱更新草稿") + "：" + x.name + " ", dim(x)),
      h("span", { class: "grow" }),
      h("button", { class: "sm", "data-open": x.rel, onclick: () => FE.go(outlineHash(x.rel)) }, FE.t("編輯"))));

    const formalVols = (v.volumes || []).filter((x) => x.kind !== "幕" && x.lo && x.hi);
    const lastVol = formalVols.length ? formalVols[formalVols.length - 1] : null;
    const nextSpan = lastVol ? Math.max(1, Number(lastVol.hi) - Number(lastVol.lo) + 1) : 10;

    return FE.section(FE.t("卷況"), {
      color: "accent", id: "ns-ol-vol", attrs: { id: "vol-card" },
      badge: h("button", { class: "primary sm", id: "vol-new", onclick: () => Panel.openForm("volume_draft", { volume: v.next, from: v.from, to: v.from + nextSpan - 1 }) }, FE.t("開新卷")),
    },
      h("div", { class: "muted small" }, FE.t("卷綱決定這一卷的邊界；不在任何卷綱範圍內的章節，整章自動流程會拒絕。")),
      h("div", {},
        vols.length ? vols : h("div", { class: "muted" }, FE.t("還沒有卷綱。")),
        drafts, revs, plans),
      drafts.length ? h("div", { class: "muted small" }, FE.t("採用後會寫到正式卷綱（狀態改成「已確認」），草稿會被移除。")) : null,
      revs.length ? h("div", { class: "muted small" }, FE.t("修訂會先產生草稿；看過差異按「套用修訂」才覆蓋正式卷綱（會先備份）。")) : null);
  }

  function reverseCardsCard(cards, signal) {
    const open = (c) => {
      const box = h("div", { style: "max-height:70vh;overflow:auto" });
      FE.modal({
        title: `反推章綱：${c.no ? `第${c.no}章 ` : ""}${c.name}`,
        wide: true,
        body: box,
        foot: (done) => [h("button", { class: "btn", type: "button", onclick: () => done(true) }, "關閉")],
      });
      docView(box, c.rel, { readonly: true, signal });
    };
    return FE.section("反推章綱", {
      color: "info", id: "ns-ol-rev", collapsed: true,
      sub: "唯讀對照；正式章綱不受影響",
      badge: h("span", { class: "badge" }, `${cards.length} 份`),
      attrs: { id: "rv-cards-card" },
    },
      h("div", { class: "muted small" },
        "從正文反推的章綱存在 outline/chapters/_reverse/。這裡只給你看，不會改到 outline/chapters/ch-NNNN.md。"),
      h("div", {}, cards.map((c) => h("div", { class: "row", style: "padding:4px 0" },
        h("span", {}, (c.no ? `第${c.no}章 ` : "") + c.name),
        h("span", { class: "grow" }),
        h("button", { class: "sm", onclick: () => open(c) }, "看")))));
  }

  async function render(ctx) {
    const signal = ctx.signal;
    const files = await FE.api(B("/outline"), { signal });
    const vol = await soft(FE.api(B("/volumes"), { signal }), null);
    const chs = await soft(FE.api(B("/chapters"), { signal }), []);
    const revCards = (await soft(FE.api(B("/reverse/cards"), { signal }), { cards: [] })).cards || [];
    const stale = await soft(FE.api(B("/stale"), { signal }), { items: [] });
    const staleByRel = {};
    ((stale && stale.items) || []).forEach((x) => { staleByRel[x.rel] = !!x.stale; });
    const nextNo = chs.length ? Math.max(...chs.map((c) => c.no)) + 1 : 1;
    // 故事核心擺在最上方（故事核心 → 全書大綱 → 卷綱 → 草稿），直接在大綱頁檢視與編輯
    const coreEntry = [{ name: "故事核心", file: LAYOUT.STORY_CORE, stale: !!staleByRel[LAYOUT.STORY_CORE] }];
    const drafts = ((vol && vol.drafts) || []).map((x) => ({ name: x.name + "（" + FE.t("草稿") + "）", file: x.rel }));
    const plans = ((vol && vol.plans) || []).map((x) => ({ name: x.name, file: x.rel }));
    const all = coreEntry.concat(files).concat(drafts).concat(plans);
    const file = ctx.query.f || (files.length ? files[0].file : (all.length ? all[0].file : ""));
    const curStale = !!file && (!!staleByRel[file] || !!(all.find((x) => x.file === file) || {}).stale);
    const canRevise = !!file && !file.startsWith(LAYOUT.VOLUME_DRAFTS + "/");
    const docBar = file && (canRevise || curStale)
      ? h("div", { class: "row", style: "gap:6px;margin-bottom:8px;flex-wrap:wrap" },
        canRevise ? h("button", {
          class: "sm ai", type: "button",
          onclick: () => NSRevision.reviseDialog(file, { onDone: () => FE.route() }),
        }, FE.t("✨ 修訂這份文件")) : null,
        NSRevision.staleBadge(curStale, { rel: file, onAck: () => FE.route() }))
      : null;
    const revHost = h("div", { id: "doc-revision" });
    const docEl = h("div", { id: "doc" });

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, "大綱"), h("div", { class: "sub" }, "故事核心、全書大綱與卷綱。章綱在「章節」頁；從正文反推的章綱在下方唯讀對照。")),
        h("div", { class: "row" },
          h("button", { class: "ai", onclick: () => Panel.openForm("concept") }, "✨ 故事核心診斷"),
          h("button", { class: "ai", onclick: () => Panel.openForm("master_outline") }, "✨ 全書大綱"),
          h("button", { class: "ai", onclick: () => spinoffDialog() }, "✨ 參考書骨架"))),
      vol ? volCard(vol, signal) : null,
      revCards.length ? reverseCardsCard(revCards, signal) : null,
      h("div", { class: "split" },
        h("div", { class: "list" },
          all.length
            ? all.map((x) => h("div", {
              class: "item" + (x.file === file ? " active" : ""),
              onclick: () => FE.go(outlineHash(x.file)),
            }, h("div", { class: "row" },
              h("span", { class: "nm" }, FE.t(x.name) + (x.title ? "《" + x.title + "》" : "")),   // 只翻「第N卷」；卷名是書的內容
              NSRevision.staleBadge(x.stale, { rel: x.file, onAck: () => FE.route() }))))
            : h("div", { class: "muted" }, "還沒有大綱。")),
        file
          ? h("div", {}, docBar, revHost, docEl)
          : h("div", { class: "card empty" }, h("div", { class: "big" }, "⌘"), "還沒有大綱。可以先做「故事核心診斷」，再規劃全書大綱。")));

    if (file) {
      await docView(docEl, file, { copyable: true, signal, onSaved: () => FE.route() });
      await NSRevision.show(revHost, file, { signal, onDone: () => FE.route() });
    }
  }

  nsPage("b/:book/outline", "outline", { book: true }, render);
})();
