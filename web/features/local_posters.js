// Thumbnails without Radarr/Sonarr (features/local_posters.py, 1.34.0).
// 1. Until a folder is chosen, the dashboard asks once where to keep thumbnails and movie info ("Not now" hides it
//    on this browser; Settings → Library still has the choice).
// 2. The Settings card gets a "Use the default" button and a line saying what was found so far.
(() => {
  const LATER = "macenc.localPosters.later";

  async function askOnDashboard() {
    const status = await api("/api/local-posters").catch(() => null);
    $("lpAsk")?.remove();
    if (!status || !status.enabled || status.chosen || localStorage.getItem(LATER)) return;
    const card = document.createElement("section");
    card.className = "card lp-ask"; card.id = "lpAsk";
    card.innerHTML = `<h2>Thumbnails and movie info</h2>
      <b>Where should macenc keep thumbnails and movie info?</b>
      <div class="muted small">${status.chosen_but_missing ? "The folder chosen before is gone. " : ""}For files Radarr and Sonarr
        don't know (or if you don't use them), macenc makes its own posters: from artwork next to the file, cover art inside it,
        TMDB (optional key in Settings → Library) or a picture from the video. Nothing is saved until you choose.</div>
      <div class="lp-row"><input type="text" id="lpFolder" placeholder="/path/to/a/folder" data-browse>
        <button class="primary" id="lpUse">Use this folder</button>
        <button id="lpDefault" title="${esc(status.default_folder)}">Use the default (data folder)</button>
        <button class="lp-later" id="lpLater">Not now</button></div>`;
    const dash = $("dash"); dash.insertBefore(card, dash.firstChild);
    addBrowseButtons(card);
    const save = (button, body) => busy(button, async () => {
      const answer = await api("/api/local-posters/folder", body);
      card.remove(); if (typeof loadSettings === "function") loadSettings();
      return answer.message;
    });
    $("lpUse").onclick = () => save($("lpUse"), {folder: $("lpFolder").value});
    $("lpDefault").onclick = () => save($("lpDefault"), {default: true});
    $("lpLater").onclick = () => { localStorage.setItem(LATER, "1"); card.remove(); toast("You can choose it later in Settings → Library."); };
  }

  async function settingsExtras() {
    const box = $("ff-local_posters-folder"); if (!box) return;
    const status = await api("/api/local-posters").catch(() => null); if (!status) return;
    if (!$("lpDefaultSet")) {
      const button = document.createElement("button"); button.type = "button"; button.id = "lpDefaultSet";
      button.textContent = "Use the default"; button.title = status.default_folder;
      button.onclick = () => busy(button, async () => {
        const answer = await api("/api/local-posters/folder", {default: true}); box.value = answer.folder;
        $("lpAsk")?.remove(); settingsExtras(); return answer.message; });
      const row = box.closest(".frow"); if (row) row.appendChild(button); else box.after(button);
    }
    let line = $("lpStatus");
    if (!line) { line = document.createElement("div"); line.id = "lpStatus"; line.className = "help lp-status";
      box.closest("label").before(line); }
    const found = Object.entries(status.counts).map(([source, count]) => `${count} × ${esc(source)}`).join(" · ");
    line.innerHTML = (status.chosen ? `Kept in <b>${esc(status.folder)}</b>.` : status.chosen_but_missing
        ? `<span class="lp-err">The chosen folder is gone: choose one again.</span>` : `<span class="lp-err">No folder chosen yet: nothing is made until you choose one.</span>`)
      + (found ? ` So far: ${found}.` : "")
      + (status.tmdb_error ? ` <span class="lp-err">TMDB: ${esc(status.tmdb_error)}.</span>` : "");
  }

  const fillBefore = fillFeatureSettings;
  fillFeatureSettings = function (s) { fillBefore(s); settingsExtras(); };
  if (settings) settingsExtras();
  askOnDashboard();
})();
