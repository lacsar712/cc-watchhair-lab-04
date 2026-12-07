/* 钟表游丝校准台 · 等时性测（开测联落标准钟秒差边） */
(function () {
  const api = "/api/isochrons";
  const title = "等时性测";
  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "iso_no", "bal_no", "status", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    const snap = await WH.get("/api/gate/snapshot?ref=iso-page");
    const edges = (snap.pages && snap.pages.refclk_edges) || [];
    const snaps = (snap.pages && snap.pages.iso_snapshots) || [];
    document.getElementById("refclk-box").innerHTML =
      "<p class='muted'>秒差边 " + edges.length + " 行 · 开测快照 " + snaps.length + " 份（不可变对照文件）</p>" +
      WH.renderTableHTML(edges, ["id", "iso_id", "edge_no", "delta_s", "edge_phase", "batch_no"]);
  }
  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };
    document.getElementById("start-form").onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const isoId = fd.get("iso_id");
      const batchNo = (fd.get("batch_no") || "").trim();
      try {
        const out = await WH.post(api + "/" + encodeURIComponent(isoId) + "/start",
          batchNo ? { batch_no: batchNo } : {});
        WH.flash("开测联落成功：" + out.item.status + "，秒差边已同生", false);
        await refresh();
      } catch (ex) {
        WH.flash("开测被拒（整笔回滚）：" + ex.message, true);
      }
    };
    document.getElementById("btn-detail").onclick = async () => {
      const id = document.getElementById("detail-id").value.trim();
      if (!id) return;
      try {
        const out = await WH.get(api + "/" + encodeURIComponent(id) + "/detail");
        document.getElementById("iso-detail-out").textContent = JSON.stringify(out.detail, null, 2);
      } catch (ex) { WH.flash(ex, true); }
    };
    document.getElementById("btn-promote").onclick = async () => {
      const id = document.getElementById("promote-id").value.trim();
      if (!id) return;
      try {
        const out = await WH.post(api + "/" + encodeURIComponent(id) + "/promote", {});
        WH.flash("升正完成，活对照已沉入只读归档：" + out.item.status, false);
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await WH.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        WH.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { WH.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await WH.boot(title); await refresh(); }
      catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
