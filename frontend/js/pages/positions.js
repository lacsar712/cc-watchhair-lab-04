/* 钟表游丝校准台 · 位差测（对照集合门闩：只读归档秒差边方可测） */
(function () {
  const api = "/api/positions";
  const title = "位差测";
  async function refreshTodos() {
    const out = await WH.get(api + "/todos");
    const todos = out.todos || [];
    const box = document.getElementById("pos-todo-box");
    if (!todos.length) { box.innerHTML = "<p class='muted'>暂无待办</p>"; return; }
    box.innerHTML = WH.renderTableHTML(
      todos.map(t => ({
        bal_no: t.bal_no,
        iso_status: t.iso_status,
        measurable: t.measurable ? "可测" : "阻断",
        reasons: (t.reasons || []).join("；"),
      })),
      ["bal_no", "iso_status", "measurable", "reasons"]
    );
  }
  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "pos_no", "bal_no", "status", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await refreshTodos();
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
