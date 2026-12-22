// Backups tab (feature "backup_verify", features/backup_verify.py).
// Uses the page's helpers: $, esc, api, toast, fromNow, gb.
async function loadBackups() {
  $("backup_verifyCheck").onclick = loadBackups;
  let data;
  try { data = await api("/api/backups"); } catch (e) { toast(e.message || "Couldn't load the backups."); return; }
  const latest = data.latest || {};
  $("backup_verifySum").textContent = latest.name
    ? `${latest.name}: ${latest.ok ? "verified OK" : "PROBLEMS — " + (latest.problems || []).join("; ")}`
    : "No backups yet.";
  $("backup_verifyList").innerHTML = (data.items || []).length
    ? (data.items || []).map(item => `
      <section class="card"><b>${esc(item.name)}</b>
        <p class="muted small" style="margin:4px 0">${gb(item.size)} · made ${fromNow(item.at)}</p>
        <button data-backup-verify="${esc(item.name)}">Verify</button>
        <button data-backup-restore="${esc(item.name)}">Restore…</button>
        <p class="muted small" data-backup-result="${esc(item.name)}"></p>
      </section>`).join("")
    : `<section class="card muted">No backups yet. Settings → General → Backup makes one tonight, or press “Back up now” there.</section>`;
  document.querySelectorAll("[data-backup-verify]").forEach(button => {
    button.onclick = async () => {
      const result = $(`[data-backup-result="${CSS.escape(button.dataset.backupVerify)}"]`);
      try { const r = await api("/api/backup/verify?name=" + encodeURIComponent(button.dataset.backupVerify)); result.textContent = r.ok ? "Verified OK." : "Problems: " + (r.problems || []).join("; "); }
      catch (e) { result.textContent = e.message || "Couldn't verify it."; }
    };
  });
  document.querySelectorAll("[data-backup-restore]").forEach(button => {
    button.onclick = async () => {
      if (!confirm(`Restore ${button.dataset.backupRestore}? This replaces your current settings, login and database (a safety copy is saved first). Workers must be stopped.`)) return;
      const typed = prompt("Type RESTORE to confirm:");
      if (typed !== "RESTORE") return;
      try { const r = await api("/api/backup/restore", { method: "POST", json: { name: button.dataset.backupRestore, confirm: "RESTORE" } }); toast(r.message || "Restored."); }
      catch (e) { toast(e.message || "Couldn't restore that backup."); }
    };
  });
}
macenc.tab("backup_verify", { open: loadBackups, close() {} });
