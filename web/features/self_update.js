// Updates (features/self_update.py): the card on the About page — check for a newer version, read what
// is in it, install it, go back to an older one, or just restart. Nothing here updates by itself:
// that is the "Update automatically" switch in Settings → General → Updates.
(() => {
  const host = () => $("suUpdates");
  let state = null, confirmDowngrade = null;

  const when = t => t ? fromNow(t) : "never";
  const card = html => { host().innerHTML = html; };

  async function load(check) {
    if (!host()) return;
    card(`<div class="card set"><h2>Updates</h2><div class="help">Looking…</div></div>`);
    try {
      state = await api("/api/self-update" + (check ? "?check=1" : ""));
      draw();
    } catch (err) {
      card(`<div class="card set"><h2>Updates</h2><div class="err">${esc(err.message)}</div></div>`);
    }
  }

  function draw() {
    const s = state || {};
    const newer = s.update_available && s.latest;
    const line = newer
      ? `<div class="ok">Version ${esc(s.latest)} is available — you are on ${esc(s.version)}.</div>`
      : s.last_error
        ? `<div class="err">${esc(s.last_error)}</div>`
        : `<div class="muted">You are on the newest version (${esc(s.version || "?")}).</div>`;
    const auto = s.auto
      ? `<div class="muted small">A new version installs itself when no GPU is busy. Switch it off in Settings → General → Updates.</div>`
      : `<div class="muted small">Checked ${esc(when(s.checked_at))}. Automatic updating is off — a new version waits for you here.</div>`;
    // an update whose survival is still being checked (1.40.1): macenc undoes it if it fails to come up
    const record = s.update_record ? `<div class="muted small">Version ${esc(s.update_record.version)}
      was installed over ${esc(s.update_record.was || "?")} and is still being checked — if macenc cannot
      start on it, it puts the old version back by itself.</div>` : "";
    const from = `<div class="muted small">Looks for updates at <b>${esc(s.repository || "?")}</b>${
      s.git ? " (this install is a git clone, so it updates from there)" : ""}.</div>`;
    const buttons = [
      `<button data-su="check">Check for updates</button>`,
      newer ? `<button class="primary" data-su="update">Update to ${esc(s.latest)}</button>` : "",
      newer ? `<button data-su="whatsnew">What's new</button>` : "",
      `<button data-su="versions">Go back to…</button>`,
      `<button data-su="restart">Restart macenc</button>`,
    ].filter(Boolean).join("");
    card(`<div class="card set"><h2>Updates</h2>${line}${auto}${record}${from}
      <div class="btns">${buttons}</div>
      <div id="suOut"></div></div>`);
  }

  function out(html) { const box = $("suOut"); if (box) box.innerHTML = html; }

  async function whatsNew(version) {
    out(`<div class="help">Loading what's new…</div>`);
    try {
      const answer = await api("/api/self-update/whats-new?version=" + encodeURIComponent(version || ""));
      out(answer.changes
        ? `<pre class="cmd" style="white-space:pre-wrap;margin-top:10px">${esc(answer.changes)}</pre>`
        : `<div class="muted" style="margin-top:10px">${esc(answer.message || "Nothing new since this version.")}</div>`);
    } catch (err) { out(`<div class="err" style="margin-top:10px">${esc(err.message)}</div>`); }
  }

  async function versions() {
    out(`<div class="help">Loading the list of versions…</div>`);
    try {
      const answer = await api("/api/self-update/versions?live=1");
      const rows = answer.versions.map(v => {
        const label = v.current ? `<b>${esc(v.version)} (this one)</b>`
          : `${esc(v.version)}${v.newer ? " <span class='tag'>newer</span>" : ""}`;
        const action = v.current ? "" :
          `<button data-su="to" data-version="${esc(v.version)}" ${v.newer ? "" : "data-downgrade=\"1\""}>Move to ${esc(v.version)}</button>`;
        return `<div class="row" style="justify-content:space-between;gap:10px;margin-top:6px"><span>${label}</span><span class="btns" style="margin:0">${action}</span></div>`;
      }).join("");
      out(`<div style="margin-top:10px">${rows || `<div class="muted">No versions found.</div>`}</div>
        <div class="help" style="margin-top:8px">Moving to an older version keeps your data, settings and files: only the macenc program folder changes.${
          answer.git ? "" : " This install was unpacked from a release, so each move downloads that release and replaces the program files."}</div>`);
    } catch (err) { out(`<div class="err" style="margin-top:10px">${esc(err.message)}</div>`); }
  }

  async function moveTo(version) {
    const answer = await api("/api/self-update/update", {version});
    out(`<div class="ok" style="margin-top:10px">${esc(answer.message)}</div>`);
    setTimeout(() => location.reload(), 6000);      // the dashboard restarts itself
  }

  document.addEventListener("click", async e => {
    const button = e.target.closest("button[data-su]"); if (!button) return;
    const what = button.dataset.su;
    if (what === "check") return busy(button, async () => { await load(true); return state.update_available ? `Version ${state.latest} is available.` : "You are on the newest version."; });
    if (what === "whatsnew") return busy(button, () => whatsNew(state.version));
    if (what === "versions") return busy(button, versions);
    if (what === "restart") return busy(button, async () => (await api("/api/self-update/restart", {})).message);
    if (what === "update") return busy(button, () => moveTo(null));
    if (what === "to") {
      const version = button.dataset.version;
      if (button.dataset.downgrade && confirmDowngrade !== version) {
        confirmDowngrade = version;
        button.textContent = `Yes, go back to ${version}`;
        return toast(`Moving back to ${version} — press it again to confirm.`);
      }
      return busy(button, () => moveTo(version));
    }
  });

  // shown whenever the About page opens; it also keeps itself out of the way when the page is hidden
  window.macencUpdates = {load, draw};
  const realShowTab = window.showTab;
  window.showTab = which => {
    const answer = realShowTab(which);
    if (which === "about" && host()) load(false);
    return answer;
  };
})();