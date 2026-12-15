/* 章節頁（轉移計畫 §8.2.4）：從 app.js 的 viewChapters 搬過來（原本 723-743，含區塊標頭 722）。
   Panel.openForm 是面板門面；pipeModal／renderPipe 還在 app.js（跟 PIPE 一起在單章那批才搬），這裡直接呼叫全域。
   列用 h("tr",{onclick})，不留 inline onclick。 */
(function () {
  "use strict";

  const { h } = FE;
  const { fmtNum, unitCh, unitOfBook, statusBadgeNode } = nsShared;

  function chapterThumbUrl(c) {
    if (!c || !c.cover || !c.cover.path) return "";
    return "/api/books/" + enc(S.book) + "/illust/image?path=" + enc(c.cover.path) + "&w=360&v=" + (c.cover.mtime || 0);
  }

  const CARD_DONE_STATUS = ["已確認", "已寫"];

  function cardNeedsApprove(c) {
    return !!c.card_file && CARD_DONE_STATUS.indexOf(c.card_status) < 0;
  }

  function orphanBadgeNode(c) {
    if (!c.orphan_card) return null;
    return h("span", { class: "badge b-warn", title: "章號不在任何卷綱範圍內" }, "孤兒章綱");
  }

  function cardStaleNode(c) {
    if (!c.card_stale || !c.card_file) return null;
    return NSRevision.staleBadge(true, { rel: c.card_file, onAck: () => FE.route() });
  }

  async function approveCards(nos, singleLabel) {
    let r;
    try {
      r = await FE.api(B("/cards/approve"), { method: "POST", body: { nos } });
    } catch (e) { FE.fail(e); return; }
    const ok = (r && r.approved) || [];
    const miss = (r && r.missing) || [];
    let msg = singleLabel || `已核可 ${ok.length} 章`;
    if (miss.length) msg += `；其中 ${miss.length} 章找不到章綱，沒有核可`;
    FE.toast(msg, miss.length ? "warn" : "ok");
    FE.route();
  }

  function approveBtnNode(c) {
    return h("button", {
      class: "sm",
      type: "button",
      title: "把這章的章綱標為已確認",
      onclick: (e) => { e.stopPropagation(); approveCards([c.no], `已核可第${c.no}章章綱`); },
    }, "核可");
  }

  function orphanRemoveBtnNode(c) {
    return h("button", {
      class: "sm danger",
      type: "button",
      title: "先備份，再把這份孤兒章綱移出正式章綱",
      onclick: (e) => {
        e.stopPropagation();
        (async () => {
          if (!(await FE.confirm(`確定把第${c.no}章的孤兒章綱移到備份？（會先備份，再移除正式章綱檔）`))) return;
          try {
            const r = await FE.api(B("/cards/orphan/remove"), { method: "POST", body: { no: c.no } });
            FE.toast(`已把第${c.no}章的孤兒章綱移到備份` + (r && r.backup ? `（${r.backup}）` : ""), "ok");
            FE.route();
          } catch (err) { FE.fail(err); }
        })();
      },
    }, "移孤兒章綱到備份");
  }

  function cardCellNodes(c) {
    return h("span", { class: "row", style: "gap:4px;display:inline-flex;flex-wrap:wrap;align-items:center" },
      c.card_file
        ? statusBadgeNode(c.card_status || "草稿")
        : h("span", { class: "badge b-bad" }, "無"),
      orphanBadgeNode(c),
      cardStaleNode(c),
      cardNeedsApprove(c) ? approveBtnNode(c) : null,
      c.orphan_card ? orphanRemoveBtnNode(c) : null);
  }

  const CARD_REL_RE = /^outline\/chapters\/ch-(\d+)\.md$/;

  function cardRevMeta(x) {
    const m = CARD_REL_RE.exec(x.rel || "");
    return m ? { rel: x.rel, no: parseInt(m[1], 10) } : null;
  }

  // 逐章看差異、套用修訂（修訂草稿存在 .studio/revisions/docs/，原檔還沒被改動）。
  async function revisionsModal(rels) {
    if (!rels.length) { FE.toast("目前沒有待確認的章綱修訂草稿", "warn"); return; }
    const items = rels.map((rel) => ({ rel, no: parseInt(CARD_REL_RE.exec(rel)[1], 10) }));
    const showOne = (rel, no) => {
      const box = h("div", {});
      let close = null;
      close = FE.modal({
        title: `章綱修訂：第${no}章`,
        wide: true,
        body: box,
        foot: () => [h("span", { class: "grow" }),
          h("button", { class: "btn", type: "button", onclick: () => { if (close) close(); } }, "關閉")],
      });
      NSRevision.show(box, rel, { onDone: () => { if (close) close(); FE.route(); } });
    };
    FE.modal({
      title: `章綱修訂草稿（${items.length} 份）`,
      wide: true,
      body: [
        h("p", { class: "muted small" }, "每章一份修訂草稿，原檔還沒被改動。點「看差異」逐段選擇要保留原文或採用修訂，再按「套用」；套用後章綱會回到草稿狀態，請記得再按「核可章綱」。"),
        ...items.map((it) => h("div", { class: "row", style: "gap:8px;align-items:center;padding:4px 0" },
          h("span", {}, `第${it.no}章`),
          h("span", { class: "grow" }),
          h("button", { class: "sm primary", type: "button", onclick: () => showOne(it.rel, it.no) }, "看差異"))),
      ],
      foot: (done) => [h("span", { class: "grow" }),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => done(true) }, "知道了")],
    });
  }

  // 列出待確認的章綱修訂（noses 有給就只列這幾個章號；null＝全部章綱修訂）。
  async function openCardRevisions(noses) {
    let pending = [];
    try { pending = ((await FE.api(B("/doc-revision"))).pending) || []; } catch (e) { FE.fail(e); return; }
    const want = noses ? new Set(noses.map((n) => String(n))) : null;
    const rels = pending.map((x) => cardRevMeta(x)).filter((x) => x && (!want || want.has(String(x.no)))).map((x) => x.rel);
    await revisionsModal(rels);
  }

  // 批次修訂章綱：選章 → （可只挑上游已變更的）→ 產生每章一份修訂草稿 → 逐章看差異套用。
  function reviseCardsDialog(cards) {
    if (!cards.length) { FE.toast("勾選的章節裡沒有章綱可以修訂", "warn"); return; }
    const stale = cards.filter((c) => c.card_stale);
    const staleN = stale.map((c) => c.no).join("、");
    const noteArea = h("textarea", { rows: 3, placeholder: "想怎麼改（選填，套用到這次選的章節）：例如 依新設定調整出場角色與伏筆操作" });
    const onlyChk = h("input", { type: "checkbox", checked: stale.length > 0 });
    const go = h("button", { class: "btn btn-primary", type: "button" }, "開始修訂");
    const close = FE.modal({
      title: "✨ 修訂章綱（批次）",
      body: [
        h("p", { class: "muted small" }, `已選 ${cards.length} 章（第 ${cards.map((c) => c.no).join("、")} 章）。AI 只會依目前的故事核心／全書大綱／卷綱／設定產生每章一份修訂草稿，原檔不會被改動；完成後再逐章看差異、選擇要保留的段落套用。`),
        stale.length
          ? h("div", { class: "alert warn", style: "margin:6px 0" },
            h("span", { class: "t" }, `其中 ${stale.length} 章的章綱顯示「上游已變更」（第 ${staleN} 章）。`),
            h("label", { class: "row small", style: "gap:5px;cursor:pointer;user-select:none;margin-left:8px" }, onlyChk, `只修訂「上游已變更」的章節（${stale.length} 章）`))
          : null,
        !stale.length && cards.some((c) => !c.card_stale)
          ? h("p", { class: "muted small" }, "選中的章綱目前都沒有「上游已變更」；需要的話仍可批次修訂。")
          : null,
        h("label", { class: "f" }, h("span", {}, "想怎麼改（選填）"), noteArea),
      ],
      foot: () => [h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"), go],
    });
    go.onclick = async () => {
      const onlyStale = stale.length > 0 && onlyChk.checked;
      const nos = (onlyStale ? stale : cards).map((c) => c.no);
      go.disabled = true;
      try {
        const job = await FE.api(B("/jobs"), {
          method: "POST",
          body: { action: "doc_revise_batch", params: { noses: nos, notes: (noteArea.value || "").trim(), only_stale: onlyStale }, provider: Panel.prov() },
        });
        close();
        Panel.attach(job);
        Panel.toggle(true);
        if (FE.jobs && FE.jobs.onend) {
          const off = FE.jobs.onend((j) => {
            if (!j || j.id !== job.id) return;
            if (typeof off === "function") off();
            if (j.status === "done") openCardRevisions(nos);
          });
        }
      } catch (e) { go.disabled = false; FE.fail(e); }
    };
  }

  function chapterRow(c, wu, selected, onToggle) {
    const chk = h("input", {
      type: "checkbox",
      checked: selected.has(c.no),
      onchange: (e) => onToggle(c.no, e.target.checked),
    });
    return h("tr", {
      class: "click",
      onclick: () => FE.go(FE.hash("b", S.book, "ch", c.no)),
    },
      h("td", {
        style: "width:34px;text-align:center",
        onclick: (e) => e.stopPropagation(),
      }, chk),
      h("td", {}, `第${c.no}章`),
      h("td", {}, c.title),
      h("td", { class: "muted" }, c.func),
      h("td", {}, cardCellNodes(c)),
      h("td", { class: "num" }, c.text_file ? fmtNum(c.chars) : h("span", { class: "muted" }, "—")),
      h("td", {}, c.candidate_file
        ? h("span", { class: "badge b-accent" }, `待審 ${fmtNum(c.candidate_chars)} ${unitCh(wu)}`)
        : null));
  }

  function chapterCard(c, wu, selected, onToggle) {
    const isSel = selected.has(c.no);
    const chk = h("input", {
      type: "checkbox",
      checked: isSel,
      onchange: (e) => onToggle(c.no, e.target.checked),
    });
    const thumb = chapterThumbUrl(c);
    const coverNode = thumb
      ? h("img", { src: thumb, loading: "lazy", decoding: "async", alt: "" })
      : h("div", { class: "ch-card-ph" },
        h("div", { class: "no" }, `第${c.no}章`),
        h("div", { class: "sub" }, "尚未選定封面圖"));
    const card = h("div", {
      class: "ch-card" + (isSel ? " selected" : ""),
      onclick: () => FE.go(FE.hash("b", S.book, "ch", c.no)),
    },
      h("div", { class: "ch-card-cover" },
        coverNode,
        h("label", { class: "ch-card-chk", title: "勾選此章", onclick: (e) => e.stopPropagation() }, chk),
        h("div", { class: "ch-card-tags" },
          c.candidate_file ? h("span", { class: "badge b-accent" }, `待審 ${fmtNum(c.candidate_chars)} ${unitCh(wu)}`) : null,
          orphanBadgeNode(c),
          cardStaleNode(c))),
      h("div", { class: "ch-card-body" },
        h("div", { class: "ch-card-title", title: `第${c.no}章 ${c.title || ""}` },
          `第${c.no}章`, c.title ? `　${c.title}` : ""),
        c.func ? h("div", { class: "ch-card-func", title: c.func }, c.func) : null,
        h("div", { class: "ch-card-foot" },
          h("span", {}, c.text_file ? `${fmtNum(c.chars)} ${unitCh(wu)}` : "未定稿"),
          h("span", { class: "grow" }),
          c.card_file
            ? statusBadgeNode(c.card_status || "草稿")
            : h("span", { class: "badge b-bad" }, "無")),
        (cardNeedsApprove(c) || c.orphan_card)
          ? h("div", { class: "row", style: "gap:4px;flex-wrap:wrap" },
            cardNeedsApprove(c) ? approveBtnNode(c) : null,
            c.orphan_card ? orphanRemoveBtnNode(c) : null)
          : null));
    chk.onchange = (e) => {
      card.classList.toggle("selected", e.target.checked);
      onToggle(c.no, e.target.checked);
    };
    return card;
  }

  function buildVolumeGroups(chs, vols) {
    const ranged = (vols || []).filter((v) => v.lo != null && v.hi != null);
    const mainVols = ranged.some((v) => v.kind === "卷")
      ? ranged.filter((v) => v.kind === "卷")
      : ranged;
    if (!mainVols.length) return null;
    const buckets = mainVols.map((v, i) => ({
      key: v.rel || ("vol-" + (v.no || i + 1)),
      title: v.name || `第${v.no || i + 1}卷`,
      lo: v.lo,
      hi: v.hi,
      items: [],
    }));
    const rest = [];
    for (const c of chs) {
      const b = buckets.find((x) => c.no >= x.lo && c.no <= x.hi);
      if (b) b.items.push(c);
      else rest.push(c);
    }
    const groups = buckets.filter((b) => b.items.length > 0);
    if (rest.length) {
      groups.push({ key: "__unassigned__", title: "未分卷", lo: null, hi: null, items: rest });
    }
    return groups.length ? groups : null;
  }

  async function render(ctx) {
    const [chs, volData, docRevs] = await Promise.all([
      FE.api(B("/chapters"), { signal: ctx.signal }),
      FE.api(B("/volumes"), { signal: ctx.signal }).catch(() => ({ volumes: [] })),
      FE.api(B("/doc-revision"), { signal: ctx.signal }).catch(() => ({ pending: [] })),
    ]);
    const wu = unitOfBook();
    const nextNo = chs.length ? Math.max(...chs.map((c) => c.no)) + 1 : 1;
    const byNo = Object.fromEntries(chs.map((c) => [c.no, c]));
    const volGroups = buildVolumeGroups(chs, (volData && volData.volumes) || []);
    const selected = new Set();
    let busy = false;
    let stopped = false;
    let curJobId = null;

    let viewMode = FE.store.get("chapters.view", "list") === "card" ? "card" : "list";
    let byVol = volGroups ? FE.store.get("chapters.byVol", true) !== false : false;
    const colStoreKey = "chapters.volCollapse." + S.book;
    const savedCol = FE.store.get(colStoreKey, null);
    const volCollapsed = {};
    if (volGroups) {
      let activeKey = volGroups[volGroups.length - 1].key;
      for (let i = volGroups.length - 1; i >= 0; i--) {
        if (volGroups[i].items.some((c) => c.text_file || c.candidate_file)) {
          activeKey = volGroups[i].key;
          break;
        }
      }
      volGroups.forEach((g) => {
        if (savedCol && typeof savedCol[g.key] === "boolean") {
          volCollapsed[g.key] = savedCol[g.key];
        } else {
          // 超過 2 卷時預設只展開最新進度卷，其餘折疊以加速載入
          volCollapsed[g.key] = volGroups.length >= 3 && g.key !== activeKey;
        }
      });
    }
    const saveCollapse = () => FE.store.set(colStoreKey, volCollapsed);

    const statusHost = h("div", { id: "ch-batch-status" });
    const countLabel = h("span", { class: "small muted" }, "已選 0 章");
    const masterChk = h("input", { type: "checkbox", title: "全選／取消全選" });

    const btnAccept = h("button", { class: "ok sm", type: "button", disabled: true }, "採用");
    const btnReject = h("button", { class: "sm", type: "button", disabled: true }, "退回重寫");
    const btnDeslop = h("button", { class: "sm", type: "button", disabled: true }, "去 AI 味");
    const btnIllust = h("button", { class: "sm", type: "button", disabled: true }, "🎨 產生章節圖");
    const btnDiscard = h("button", { class: "sm danger", type: "button", disabled: true }, "捨棄");
    const btnPickCand = h("button", { class: "sm", type: "button" }, "全選候選稿");
    const btnApprove = h("button", { class: "sm", type: "button", disabled: true, title: "把勾選章節的章綱標為已確認" }, "核可章綱");
    const btnRevise = h("button", { class: "sm ai", type: "button", disabled: true, title: "對勾選的章節批次修訂章綱（上游已變更時特別好用）：先產生每章一份修訂草稿，看過差異再套用" }, "✨ 修訂章綱");
    const btnPendingRev = h("button", { class: "sm", type: "button", hidden: true, title: "看目前待確認的章綱修訂草稿" }, "修訂草稿");
    {
      const pendingCards = ((docRevs && docRevs.pending) || []).filter((x) => CARD_REL_RE.test(x.rel || ""));
      if (pendingCards.length) {
        btnPendingRev.hidden = false;
        btnPendingRev.textContent = `修訂草稿（${pendingCards.length}）`;
      }
    }
    const btnClear = h("button", { class: "sm", type: "button", disabled: true }, "清除");
    const btnList = h("button", { type: "button", title: "列表檢視", "aria-pressed": viewMode === "list" ? "true" : "false" }, "☰ 列表");
    const btnCard = h("button", { type: "button", title: "卡片檢視（顯示章節選定封面圖）", "aria-pressed": viewMode === "card" ? "true" : "false" }, "▦ 卡片");
    const btnToggleAllVol = h("button", { class: "sm ghost", type: "button" }, "全部展開");
    const byVolChk = h("input", { type: "checkbox", checked: byVol });
    const contentHost = h("div", { id: "ch-content-host" });
    const volChkMap = new Map();

    function selectedList() {
      return [...selected].sort((a, b) => a - b).map((no) => byNo[no]).filter(Boolean);
    }

    function syncBar() {
      const n = selected.size;
      const list = selectedList();
      const candCount = list.filter((c) => c.candidate_file).length;
      const readableCount = list.filter((c) => c.candidate_file || c.text_file).length;
      countLabel.textContent = n ? `已選 ${n} 章（候選稿 ${candCount}）` : "已選 0 章";
      masterChk.checked = chs.length > 0 && n === chs.length;
      masterChk.indeterminate = n > 0 && n < chs.length;
      btnAccept.disabled = busy || candCount === 0;
      btnReject.disabled = busy || candCount === 0;
      btnDeslop.disabled = busy || readableCount === 0;
      btnIllust.disabled = busy || readableCount === 0;
      btnDiscard.disabled = busy || candCount === 0;
      btnClear.disabled = busy || n === 0;
      btnApprove.disabled = busy || n === 0;
      btnRevise.disabled = busy || !list.some((c) => c.card_file);
      btnPickCand.disabled = busy || !chs.some((c) => c.candidate_file);
      btnList.classList.toggle("active", viewMode === "list");
      btnCard.classList.toggle("active", viewMode === "card");
      btnList.setAttribute("aria-pressed", viewMode === "list" ? "true" : "false");
      btnCard.setAttribute("aria-pressed", viewMode === "card" ? "true" : "false");
      if (volGroups) {
        const anyCol = volGroups.some((g) => volCollapsed[g.key]);
        btnToggleAllVol.textContent = anyCol ? "全部展開" : "全部折疊";
        btnToggleAllVol.hidden = !byVol;
        for (const g of volGroups) {
          const vc = volChkMap.get(g.key);
          if (!vc) continue;
          const cnt = g.items.filter((c) => selected.has(c.no)).length;
          vc.checked = g.items.length > 0 && cnt === g.items.length;
          vc.indeterminate = cnt > 0 && cnt < g.items.length;
        }
      }
    }

    function toggleOne(no, checked) {
      if (checked) selected.add(no);
      else selected.delete(no);
      syncBar();
    }

    function renderTable(items) {
      return h("div", { class: "table-wrap" },
        h("table", {},
          h("thead", {}, h("tr", {},
            h("th", { style: "width:34px;text-align:center" }, ""),
            h("th", { "data-i18n-skip": "" }, nsShared.tx("章", "章（表頭）")),   // 單獨的「章」是範圍表單的片段（日文譯「章まで」）
            h("th", {}, "章名"),
            h("th", {}, "功能"),
            h("th", {}, "章綱"),
            h("th", { style: "text-align:right" }, wu === "words" ? "正文詞數" : "正文字數"),
            h("th", {}, "候選稿"))),
          h("tbody", {}, items.map((c) => chapterRow(c, wu, selected, toggleOne)))));
    }

    function renderCards(items) {
      return h("div", { class: "ch-grid" }, items.map((c) => chapterCard(c, wu, selected, toggleOne)));
    }

    const QUICK_PICK_FILTERS = {
      unwritten: (c) => !c.text_file && !c.candidate_file,
      unfinal: (c) => !c.text_file,
      cand: (c) => !!c.candidate_file,
      no_illust_written: (c) => !!(c.text_file || c.candidate_file) && !(c.cover && c.cover.path),
      no_illust: (c) => !(c.cover && c.cover.path),
      all: () => true,
    };

    function buildQuickPickSelect(items, scopeLabel, replaceAll) {
      const cnt = (k) => items.filter(QUICK_PICK_FILTERS[k]).length;
      const sel = h("select", {
        class: "sm",
        style: "width:auto;padding:2px 6px;font-size:12px",
        title: `依類型勾選${scopeLabel}章節`,
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => {
          const mode = e.target.value;
          e.target.value = "";
          if (!mode) return;
          if (mode === "none") {
            if (replaceAll) selected.clear();
            else items.forEach((c) => selected.delete(c.no));
            drawRows();
            return;
          }
          const fn = QUICK_PICK_FILTERS[mode];
          if (!fn) return;
          if (replaceAll) selected.clear();
          else items.forEach((c) => selected.delete(c.no));
          let added = 0;
          items.forEach((c) => {
            if (fn(c)) { selected.add(c.no); added++; }
          });
          if (!added) FE.toast(`${scopeLabel}沒有符合條件的章節`, "warn");
          drawRows();
        },
      },
        h("option", { value: "" }, `${scopeLabel}快速勾選…`),
        h("option", { value: "unwritten" }, `還沒寫（${cnt("unwritten")}）`),
        h("option", { value: "unfinal" }, `還沒定稿（${cnt("unfinal")}）`),
        h("option", { value: "cand" }, `候選稿待審（${cnt("cand")}）`),
        h("option", { value: "no_illust_written" }, `無插圖・已寫（${cnt("no_illust_written")}）`),
        h("option", { value: "no_illust" }, `無插圖・全部（${cnt("no_illust")}）`),
        h("option", { value: "all" }, `全選${scopeLabel}（${items.length}）`),
        h("option", { value: "none" }, `取消${scopeLabel}勾選`));
      return sel;
    }

    function renderGroup(g) {
      const collapsed = !!volCollapsed[g.key];
      const written = g.items.filter((c) => c.text_file).length;
      const cands = g.items.filter((c) => c.candidate_file).length;
      const totalChars = g.items.reduce((a, c) => a + (c.text_file ? (c.chars || 0) : 0), 0);
      const vChk = h("input", {
        type: "checkbox",
        title: "勾選／取消整卷",
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => {
          g.items.forEach((c) => (e.target.checked ? selected.add(c.no) : selected.delete(c.no)));
          drawRows();
        },
      });
      volChkMap.set(g.key, vChk);
      const volQuickPick = buildQuickPickSelect(g.items, "本卷", false);
      const rangeText = g.lo != null && g.hi != null ? `第 ${g.lo}–${g.hi} 章` : `${g.items.length} 章`;
      const statText = `已寫 ${written}/${g.items.length} 章${totalChars ? ` · ${fmtNum(totalChars)} ${unitCh(wu)}` : ""}`;
      return h("div", { class: "ch-vol-group" },
        h("div", {
          class: "ch-vol-head",
          onclick: () => {
            volCollapsed[g.key] = !volCollapsed[g.key];
            saveCollapse();
            drawRows();
          },
        },
          h("span", { class: "ch-vol-chev" }, collapsed ? "▸" : "▾"),
          vChk,
          h("span", { class: "ch-vol-title" }, g.title),
          h("span", { class: "muted small" }, rangeText),
          h("span", { class: "grow" }),
          volQuickPick,
          cands ? h("span", { class: "badge b-accent" }, `待審 ${cands}`) : null,
          h("span", { class: "muted small" }, statText)),
        collapsed
          ? null
          : h("div", { class: "ch-vol-body" + (viewMode === "list" ? " is-table" : "") },
            viewMode === "card" ? renderCards(g.items) : renderTable(g.items)));
    }

    function drawRows() {
      volChkMap.clear();
      if (byVol && volGroups) {
        contentHost.replaceChildren(...volGroups.map((g) => renderGroup(g)));
      } else {
        contentHost.replaceChildren(viewMode === "card" ? renderCards(chs) : renderTable(chs));
      }
      syncBar();
    }

    btnList.onclick = () => {
      if (viewMode === "list") return;
      viewMode = "list";
      FE.store.set("chapters.view", "list");
      drawRows();
    };
    btnCard.onclick = () => {
      if (viewMode === "card") return;
      viewMode = "card";
      FE.store.set("chapters.view", "card");
      drawRows();
    };
    byVolChk.onchange = () => {
      byVol = byVolChk.checked;
      FE.store.set("chapters.byVol", byVol);
      drawRows();
    };
    btnToggleAllVol.onclick = () => {
      if (!volGroups) return;
      const anyCol = volGroups.some((g) => volCollapsed[g.key]);
      volGroups.forEach((g) => { volCollapsed[g.key] = !anyCol; });
      saveCollapse();
      drawRows();
    };

    masterChk.onchange = () => {
      if (masterChk.checked) chs.forEach((c) => selected.add(c.no));
      else selected.clear();
      drawRows();
    };
    btnPickCand.onclick = () => {
      selected.clear();
      chs.forEach((c) => { if (c.candidate_file) selected.add(c.no); });
      drawRows();
    };
    btnApprove.onclick = () => {
      const targets = selectedList().filter((c) => c.card_file);
      if (!targets.length) return FE.toast("勾選的章節裡沒有章綱可以核可", "warn");
      approveCards(targets.map((c) => c.no), null);
    };
    btnRevise.onclick = () => reviseCardsDialog(selectedList().filter((c) => c.card_file));
    btnPendingRev.onclick = () => openCardRevisions(null);
    btnClear.onclick = () => {
      selected.clear();
      drawRows();
    };

    function showProgress(idx, total, label) {
      statusHost.replaceChildren(h("div", { class: "alert info", style: "margin:8px 0" },
        h("span", { class: "k" }, `${idx}/${total}`),
        h("span", { class: "t" }, label),
        h("button", {
          class: "sm danger",
          type: "button",
          onclick: async () => {
            stopped = true;
            if (curJobId) {
              try { await FE.api("/api/jobs/" + enc(curJobId) + "/cancel", { method: "POST" }); } catch (e) { /* ignore */ }
            }
          },
        }, "停止")));
    }

    async function runBatch(targets, label, fn) {
      busy = true;
      stopped = false;
      curJobId = null;
      syncBar();
      let ok = 0, bad = 0;
      try {
        for (let i = 0; i < targets.length; i++) {
          if (stopped) break;
          const c = targets[i];
          showProgress(i + 1, targets.length, `${label}：第${c.no}章 ${c.title || ""}…`);
          try {
            const st = await fn(c);
            if (st === "cancelled") { stopped = true; break; }
            if (st === "ok") ok++;
            else bad++;
          } catch (e) {
            bad++;
          }
          curJobId = null;
        }
      } finally {
        busy = false;
        curJobId = null;
        statusHost.replaceChildren();
        syncBar();
      }
      const msg = stopped
        ? `已停止批次${label}（完成 ${ok} 章${bad ? `、失敗 ${bad} 章` : ""}）`
        : `批次${label}完成：成功 ${ok} 章${bad ? `、失敗 ${bad} 章` : ""}`;
      FE.toast(msg, bad ? "err" : undefined);
      FE.route();
    }

    btnAccept.onclick = async () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      const prov = stepProv("accept");
      if (!(await FE.confirm(`確定批次採用 ${targets.length} 章（${nos}）？候選稿會依序移入正文並回寫追蹤資料。`))) return;
      await runBatch(targets, "採用", async (c) => {
        const r = await FE.api(B("/candidate/" + c.no + "/accept?provider=" + enc(prov)), { method: "POST" });
        if (r && r.job) {
          curJobId = r.job.id;
          Panel.attach(r.job);
          const j = await waitJob(r.job.id);
          if (j.status === "cancelled") return "cancelled";
          return j.status === "done" ? "ok" : "err";
        }
        return "ok";
      });
    };

    btnReject.onclick = () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      const noteArea = h("textarea", { rows: "5", placeholder: "輸入統一的退回改寫意見（將依序套用到勾選的每一章候選稿）" });
      const provSel = h("select", {});
      provSel.replaceChildren(...provOptions(stepProv("write") || Panel.prov()));
      FE.modal({
        title: `批次退回重寫（${targets.length} 章）`,
        body: [
          h("p", { class: "small muted" }, `對象：${nos}`),
          h("label", { class: "f" }, h("span", {}, "執行者"), provSel),
          h("label", { class: "f" }, h("span", {}, "要怎麼改？寫得越具體越好"), noteArea),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              const note = noteArea.value;
              const provider = provSel.value;
              done(true);
              await runBatch(targets, "退回重寫", async (c) => {
                const r = await FE.api(B("/candidate/" + c.no + "/reject"), {
                  method: "POST", body: { note, provider },
                });
                if (r && r.job) {
                  curJobId = r.job.id;
                  Panel.attach(r.job);
                  const j = await waitJob(r.job.id);
                  if (j.status === "cancelled") return "cancelled";
                  return j.status === "done" ? "ok" : "err";
                }
                return "ok";
              });
            },
          }, "開始批次退回重寫"),
        ],
      });
    };

    btnDeslop.onclick = () => {
      const targets = selectedList().filter((c) => c.candidate_file || c.text_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有正文或候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章${c.candidate_file ? "（候選）" : "（正文）"}`).join("、");
      const provSel = h("select", {});
      provSel.replaceChildren(...provOptions(stepProv("deslop") || Panel.prov()));
      FE.modal({
        title: `批次去 AI 味（${targets.length} 章）`,
        body: [
          h("p", { class: "small muted" }, `將依序對勾選章節產生去 AI 味修訂對照（有候選稿優先對候選稿，否則對正文）：${nos}`),
          h("label", { class: "f" }, h("span", {}, "執行者"), provSel),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              const provider = provSel.value;
              done(true);
              await runBatch(targets, "去 AI 味", async (c) => {
                const job = await FE.api(B("/jobs"), {
                  method: "POST",
                  body: { action: "deslop", params: { chapter: c.no, candidate: Boolean(c.candidate_file) }, provider },
                });
                curJobId = job.id;
                Panel.attach(job);
                const j = await waitJob(job.id);
                if (j.status === "cancelled") return "cancelled";
                return j.status === "done" ? "ok" : "err";
              });
            },
          }, "開始批次去 AI 味"),
        ],
      });
    };

    btnIllust.onclick = async () => {
      const targets = selectedList().filter((c) => c.candidate_file || c.text_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有正文或候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      let illCfg = null, bookStyle = {};
      try {
        const [cr, ov] = await Promise.all([
          FE.api("/api/illust/config"),
          FE.api(B("/illust/overview")),
        ]);
        illCfg = (cr && cr.config) || {};
        bookStyle = (ov && ov.style) || {};
      } catch (e) { illCfg = {}; }
      const profs = illCfg.comfy_profiles || [];
      const mossProf = profs.find((p) => p.kind === "moss");
      const effBackend = bookStyle.backend || illCfg.backend || "comfy";
      const effProf = effBackend === "comfy"
        ? (profs.find((p) => p.id === bookStyle.comfy_profile) || mossProf || profs.find((p) => p.id === illCfg.comfy_profile) || profs[0] || null)
        : null;
      const backendLabel = effBackend === "comfy"
        ? `ComfyUI${effProf ? `（${effProf.name}）` : ""}`
        : "Forge / WebUI";
      const provSel = h("select", {});
      provSel.replaceChildren(...provOptions(illCfg.provider || Panel.prov()));
      FE.modal({
        title: `批次自動產生章節圖（${targets.length} 章）`,
        body: [
          h("p", { class: "small muted" }, `將依序為勾選章節自動挑精華段落 → AI 產生畫面描述 → 送出圖佇列：${nos}`),
          h("p", { class: "small muted" },
            `出圖設定（依本書畫風預設）：${backendLabel}　`,
            h("a", { href: "#/b/" + enc(S.book) + "/bible?t=art_style" }, "修改本書畫風 →")),
          h("label", { class: "f" }, h("span", {}, "畫面描述 AI 執行者"), provSel),
        ],
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              const provider = provSel.value;
              done(true);
              await runBatch(targets, "產生章節圖", async (c) => {
                const target = "chapter:" + c.no;
                const pr = await FE.api(B("/illust/pick"), { method: "POST", body: { chapter: c.no, mode: "highlight" } });
                const best = (pr.passages || [])[0];
                if (!best || !best.text || !best.text.trim()) return "err";
                const det = await FE.api(B("/illust/detect"), { method: "POST", body: { text: best.text, target } });
                const ents = (det && det.entities) || [];
                const chars = ents.filter((e) => e.kind === "角色").map((e) => ({
                  name: e.name, file: e.file, tags: (e.card && e.card.tags) || "", description: (e.card && e.card.description) || "", action: "",
                }));
                const places = ents.filter((e) => e.kind !== "角色").map((e) => ({
                  name: e.name, file: e.file, tags: (e.card && e.card.tags) || "", description: (e.card && e.card.description) || "",
                }));
                const draft = {
                  passage: best.text, chars, places,
                  styles: bookStyle.styles || [], artist: bookStyle.artist || "",
                  backend: effBackend, profile: effProf ? effProf.id : null,
                  width: bookStyle.width || illCfg.width, height: bookStyle.height || illCfg.height,
                  seed: -1, count: 1,
                };
                await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft } });
                const job = await FE.api(B("/jobs"), {
                  method: "POST",
                  body: {
                    action: "illust_prompt",
                    params: { target, passage: best.text, chars: chars.map((x) => x.name), places: places.map((x) => x.name) },
                    provider,
                  },
                });
                curJobId = job.id;
                Panel.attach(job);
                const j = await waitJob(job.id);
                if (j.status === "cancelled") return "cancelled";
                if (j.status !== "done") return "err";
                const info = await FE.api(B("/illust?target=" + enc(target)));
                const merged = Object.assign({}, draft, (info && info.draft) || {});
                const final = await FE.api(B("/illust/assemble"), {
                  method: "POST",
                  body: { target, draft: merged, backend: effBackend, profile: effProf ? effProf.id : null },
                });
                await FE.api(B("/illust/draft"), { method: "POST", body: { target, draft: merged } });
                await FE.api(B("/illust/generate"), {
                  method: "POST",
                  body: {
                    target, positive: final.positive, negative: final.negative, seed: -1, count: 1,
                    width: merged.width, height: merged.height, draft: merged,
                    backend: effBackend, profile: effProf ? effProf.id : null,
                  },
                });
                return "ok";
              });
            },
          }, "開始批次產生章節圖"),
        ],
      });
    };

    btnDiscard.onclick = async () => {
      const targets = selectedList().filter((c) => c.candidate_file);
      if (!targets.length) return FE.toast("勾選的章節中沒有待審候選稿", "err");
      const nos = targets.map((c) => `第${c.no}章`).join("、");
      if (!(await FE.confirm(`確定捨棄 ${targets.length} 章的候選稿（${nos}）？（會移到 .studio/backup，不會永久刪除）`))) return;
      await runBatch(targets, "捨棄", async (c) => {
        await FE.api(B("/candidate/" + c.no + "/discard"), { method: "POST" });
        return "ok";
      });
    };

    drawRows();
    // 整章自動流程的進度條由 app.js 的 renderPipe 畫進 .pipe-box（換頁後不要再畫到新頁上）。
    setTimeout(() => { if (ctx.active()) renderPipe(); }, 0);

    ctx.view(
      h("div", { class: "page-head" },
        h("div", {},
          h("h1", {}, "章節"),
          h("div", { class: "sub" }, `共 ${chs.length} 章　·　點一列開啟`)),
        h("div", { class: "row" },
          chs.some((c) => c.text_file || c.candidate_file)
            ? h("button", { onclick: () => window.nsBookReader && window.nsBookReader.open({ chs }) }, "📖 書籍閱讀")
            : null,
          h("button", { onclick: () => Panel.openForm("chapter_cards", { from: nextNo, to: nextNo + 9 }) }, "排接下來 10 章"),
          h("button", { onclick: () => pipeModal() }, "⚡ 整章自動"),
          h("button", { onclick: () => turboModal() }, "🚀 超速文本"),
          h("button", { class: "primary", onclick: () => Panel.openForm("write", { from: nextNo, to: nextNo }) }, `寫第${nextNo}章`))),
      h("div", { class: "pipe-box" }),
      h("div", { class: "card" },
        chs.length
          ? [
            h("div", { class: "row", style: "margin-bottom:10px;flex-wrap:wrap;gap:6px;align-items:center" },
              h("label", { class: "row small", style: "gap:5px;cursor:pointer;user-select:none" }, masterChk, countLabel),
              buildQuickPickSelect(chs, "全書", true),
              btnPickCand,
              btnApprove,
              btnRevise,
              btnPendingRev,
              btnClear,
              volGroups
                ? [
                  h("label", { class: "row small", style: "gap:4px;cursor:pointer;user-select:none;margin-left:6px" }, byVolChk, "分卷顯示"),
                  btnToggleAllVol,
                ]
                : null,
              h("span", { class: "grow" }),
              h("div", { class: "ch-view-seg" }, btnList, btnCard)),
            h("div", { class: "row", style: "margin-bottom:10px;flex-wrap:wrap;gap:6px;align-items:center" },
              btnAccept,
              btnReject,
              btnDeslop,
              btnIllust,
              btnDiscard),
            statusHost,
            contentHost,
          ]
          : h("div", { class: "empty" },
            h("div", { class: "big" }, "☰"),
            "還沒有任何章綱或正文。",
            h("br"),
            h("button", { class: "primary", style: "margin-top:10px", onclick: () => Panel.openForm("chapter_cards", { from: 1, to: 10 }) }, "排第一批章綱"))));
  }

  nsPage("b/:book/chapters", "chapters", { book: true }, render);
})();
