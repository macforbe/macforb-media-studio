// Audit log tab (feature "audit_log", features/audit_log.py).
// Uses the page's helpers: $, esc, api, toast, clockTime, fromNow.
async function loadAudit() {
  let data;
  try { data = await api("/api/audit"); } catch (e) { toast(e.message || "Couldn't load the audit log."); return; }
  const items = data.items || [];
  $("audit_logSum").textContent = items.length ? `${items.length} most recent action(s)` : "No actions recorded yet.";
  $("audit_logList").innerHTML = items.length
    ? items.map(item => `
      <section class="card"><b>${esc(item.event)}</b> <span class="muted">${clockTime(item.at)} · ${fromNow(item.at)}</span>
      ${item.detail ? `<p class="muted small" style="margin:4px 0; word-break:break-all">${esc(item.detail)}</p>` : ""}
      </section>`).join("")
    : `<section class="card muted">Nothing recorded yet. Actions you take in the dashboard will appear here.</section>`;
}
macenc.tab("audit_log", { open: loadAudit, close() {} });
