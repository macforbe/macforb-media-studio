// Quarantine tab (feature "quarantine", features/quarantine.py).
// Uses the page's helpers: $, esc, api, toast, fromNow, gb.
async function loadQuarantine() {
  let data;
  try { data = await api("/api/quarantine"); } catch (e) { toast(e.message || "Couldn't load the quarantine list."); return; }
  const items = data.items || [];
  $("quarantineSum").textContent = items.length
    ? `${items.length} file(s) set aside (retry limit: ${data.max_attempts}). Delete-and-redownload is ${data.delete_and_redownload ? "on" : "off"}.`
    : "Nothing quarantined. Files that keep failing to encode will appear here.";
  $("quarantineList").innerHTML = items.length ? items.map(item => `
    <section class="card">
      <b>${esc(item.path.split("/").pop())}</b> <span class="muted">${esc(item.state)}</span>
      <p class="muted small" style="margin:4px 0">${esc(item.reason || "ffmpeg failed")} · ${item.attempts} attempt(s) ·
        first ${fromNow(item.first_seen)} · last ${fromNow(item.last_seen)}${item.exists ? "" : " · <b>file is gone</b>"}</p>
      ${item.arr_action ? `<p class="muted small" style="margin:4px 0">After quarantining: ${esc(item.arr_action)}</p>` : ""}
      <p class="muted small" style="word-break:break-all">${esc(item.path)}</p>
      <button data-quarantine-retry="${esc(item.path)}" ${item.exists ? "" : "disabled"}>Retry this file</button>
    </section>`).join("")
    : `<section class="card muted">No failures to quarantine yet. Good news.</section>`;
  document.querySelectorAll("[data-quarantine-retry]").forEach(button => {
    button.onclick = async () => {
      try { const r = await api("/api/quarantine/retry", { method: "POST", json: { path: button.dataset.quarantineRetry } }); toast(r.message || "Queued again."); loadQuarantine(); }
      catch (e) { toast(e.message || "Couldn't queue that file again."); }
    };
  });
}
macenc.tab("quarantine", { open: loadQuarantine, close() {} });
