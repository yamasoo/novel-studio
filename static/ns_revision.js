/* 通用文件修訂的共用 UI（Block 1）。
   - NSRevision.show(el, rel, opts)：把一份文件的待確認修訂畫進 el（沒有修訂就清空並回 false）
   - NSRevision.reviseDialog(rel, opts)：輸入修訂指示 → POST /jobs {action:"doc_revise"} → 掛到右側面板；
     完成後呼叫 opts.onDone()（頁面自己重新整理）
   - NSRevision.diffView(blocks, leftLabel, rightLabel)：唯讀左右對照（備份頁用）
   - NSRevision.staleBadge(flag, ackFn)：橘色「上游已變更」徽章＋（可選）「維持現狀」按鈕 */
(function () {
  "use strict";
  const { h } = FE;
  const enc = encodeURIComponent;

  function paras(lines) {
    return (lines || []).length
      ? lines.map((t) => h("div", { style: "white-space:pre-wrap" }, t))
      : h("div", { class: "muted small" }, FE.t("（沒有這段）"));
  }

  function blocksNode(blocks, choices, opts) {
    const o = opts || {};
    const wrap = h("div", { class: "rv-blocks" });
    const list = blocks || [];
    if (!list.some((b) => b.type === "change")) {
      wrap.append(h("div", { class: "muted small" }, FE.t("沒有差異。")));
    }
    list.forEach((b) => {
      if (b.type === "same") {
        if (o.showSame) wrap.append(h("div", { class: "rv-same" }, paras(b.old)));
        return;
      }
      const k = String(b.index);
      const cur = o.readonly ? "none" : (choices[k] || "new");
      const oldSide = h("div", {
        class: "rv-side old" + (cur === "old" ? " chosen" : ""), "data-k": k, "data-v": "old",
      }, h("div", { class: "rv-tag" }, o.leftLabel || FE.t("變更前")), paras(b.old));
      const newSide = h("div", {
        class: "rv-side new" + (cur === "new" ? " chosen" : ""), "data-k": k, "data-v": "new",
      }, h("div", { class: "rv-tag" }, o.rightLabel || FE.t("修訂後")), paras(b.new));
      if (!o.readonly) {
        oldSide.onclick = () => pick(k, "old");
        newSide.onclick = () => pick(k, "new");
      }
      wrap.append(h("div", { class: "rv-change" }, oldSide, newSide));
    });

    function pick(k, v) {
      choices[k] = v;
      wrap.querySelectorAll(".rv-side[data-k='" + k + "']").forEach((s) => {
        s.classList.toggle("chosen", s.dataset.v === v);
      });
    }

    wrap._pickAll = (v) => {
      list.forEach((b) => { if (b.type === "change") choices[String(b.index)] = v; });
      wrap.querySelectorAll(".rv-side").forEach((s) => s.classList.toggle("chosen", s.dataset.v === v));
    };
    return wrap;
  }

  function diffView(blocks, leftLabel, rightLabel) {
    return blocksNode(blocks, {}, { readonly: true, showSame: true, leftLabel: leftLabel, rightLabel: rightLabel });
  }

  async function show(el, rel, opts) {
    const o = opts || {};
    const r = await FE.api(B("/doc-revision?rel=" + enc(rel)), { signal: o.signal }).catch(() => null);
    const rv = r && r.revision;
    if (!rv) { el.replaceChildren(); return false; }
    const choices = {};
    const wrap = blocksNode(rv.blocks, choices, {});
    const applyBtn = h("button", { class: "primary sm", type: "button", disabled: !!rv.stale }, FE.t("套用修訂"));
    const discardBtn = h("button", { class: "sm danger", type: "button" }, FE.t("捨棄修訂"));
    const allNew = h("button", { class: "sm", type: "button", onclick: () => wrap._pickAll("new") }, FE.t("全部採用修訂"));
    const allOld = h("button", { class: "sm", type: "button", onclick: () => wrap._pickAll("old") }, FE.t("全部保留原文"));
    applyBtn.onclick = async () => {
      try {
        const res = await FE.api(B("/doc-revision/apply"), { method: "POST", body: { rel, choices }, signal: o.signal });
        FE.toast(FE.t("已套用修訂（原檔已備份）"), "ok");
        el.replaceChildren();
        if (o.onDone) o.onDone(res);
      } catch (e) { FE.fail(e); }
    };
    discardBtn.onclick = async () => {
      if (!(await FE.confirm(FE.t("捨棄這份修訂草稿？（會移到 .studio/backup）")))) return;
      try {
        await FE.api(B("/doc-revision/discard"), { method: "POST", body: { rel }, signal: o.signal });
        FE.toast(FE.t("已捨棄修訂草稿"));
        el.replaceChildren();
        if (o.onDone) o.onDone(null);
      } catch (e) { FE.fail(e); }
    };
    el.replaceChildren(h("div", { class: "card", id: "doc-revision-card" },
      h("div", { class: "row", style: "margin-bottom:6px" },
        h("b", {}, FE.t("修訂草稿（尚未套用）")),
        h("span", { class: "badge" }, `${rv.changes || 0} ${FE.t("處變更")}`),
        rv.stale ? h("span", { class: "badge b-bad" }, FE.t("檔案在修訂之後被改過，這份修訂已對不上")) : null),
      h("div", { class: "muted small", style: "margin-bottom:6px" },
        FE.t("這是 AI 的修訂草稿，原檔尚未改動。點左右任一邊選要保留的版本，再按「套用修訂」。")),
      rv.stale ? null : h("div", { class: "row", style: "gap:6px;margin-bottom:8px" }, allNew, allOld),
      wrap,
      h("div", { class: "row", style: "margin-top:10px" }, h("span", { class: "grow" }), discardBtn, applyBtn)));
    return true;
  }

  function reviseDialog(rel, opts) {
    const o = opts || {};
    const ta = h("textarea", { rows: 4, placeholder: FE.t("例如：把第二段改得更緊湊；主角的動機再多寫一點") });
    const go = h("button", { class: "btn btn-primary", type: "button" }, FE.t("請 AI 修訂"));
    const close = FE.modal({
      title: `${FE.t("修訂這份文件")}：${String(rel).split("/").pop()}`,
      body: [
        h("p", { class: "muted small" }, FE.t("AI 只會產生修訂草稿，不會直接改原檔；看過逐段差異再按套用。")),
        h("label", { class: "f" }, h("span", {}, FE.t("想怎麼改（選填）")), ta),
      ],
      foot: () => [h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => close() }, FE.t("取消")), go],
    });
    go.onclick = async () => {
      go.disabled = true;
      try {
        const notes = (ta.value || "").trim();
        const job = await FE.api(B("/jobs"), { method: "POST", body: { action: "doc_revise", params: { rel, notes }, provider: Panel.prov() } });
        close();
        Panel.attach(job);
        Panel.toggle(true);
        if (FE.jobs && FE.jobs.onend) {
          const off = FE.jobs.onend((j) => {
            if (!j || j.id !== job.id) return;
            if (typeof off === "function") off();
            if (o.onDone) o.onDone(j);
          });
        }
      } catch (e) { go.disabled = false; FE.fail(e); }
    };
  }

  async function ack(rel, onDone) {
    try {
      await FE.api(B("/stale/ack"), { method: "POST", body: { rel } });
      FE.toast(FE.t("已記下目前的上游內容為基準（維持現狀）"), "ok");
      if (onDone) onDone();
    } catch (e) { FE.fail(e); }
  }

  function staleBadge(stale, opts) {
    if (!stale) return null;
    const o = opts || {};
    return h("span", { class: "row", style: "gap:4px;display:inline-flex" },
      h("span", { class: "badge b-warn", title: FE.t("這份文件產生之後，上游內容被改過了") }, FE.t("上游已變更")),
      o.onAck ? h("button", { class: "sm", type: "button", onclick: (ev) => { ev.stopPropagation(); ack(o.rel, o.onAck); } }, FE.t("維持現狀")) : null);
  }

  window.NSRevision = { show, reviseDialog, diffView, blocksNode, ack, staleBadge };
})();