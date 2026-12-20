// Music tab (feature "music", features/music.py): what's in the music folders, the chosen preset,
// Lidarr's view, and the folder list. Uses the page's helpers: $, esc, api, toast, gb, dur, shortDur,
// busy, browseFolder, settings.
(() => {
  let musicData = null, musicTimer = null;

  function tile(label, big, sub) {
    return `<div class="card"><h2>${esc(label)}</h2><div class="big">${esc(big)}</div>
            <div class="muted small">${esc(sub || "")}</div></div>`;
  }

  function renderMusic() {
    if (!musicData) return;
    const s = musicData;
    $("musSum").textContent = `${s.files.toLocaleString()} music files · ${gb(s.bytes)} · preset ${s.preset.chosen} (${s.preset.bitrate})`;
    $("musStats").innerHTML = [
      tile("In your music folders", `${s.files.toLocaleString()} files`, gb(s.bytes)),
      tile("Encoded to Opus", s.encoded.toLocaleString(), `${gb(s.saved)} saved`),
      tile("Waiting in the queue", s.queued.toLocaleString(), "a worker picks them up"),
    ].join("");

    const box = $("musLidarr");
    if (s.lidarr) {
      box.innerHTML = `<h2>Lidarr</h2><p class="muted" style="margin:0">${esc(s.lidarr_message)}</p>
        <div class="row gap-s" style="margin-top:8px"><input type="text" id="musSearch" placeholder="Find an artist…">
        <button type="button" id="musSearchGo">Search</button></div><div id="musArtists"></div>`;
      box.querySelector("#musSearchGo").onclick = () => loadArtists(box.querySelector("#musSearch").value);
      box.querySelector("#musSearch").onkeydown = e => { if (e.key === "Enter") loadArtists(e.target.value); };
      box.querySelector("#musArtists").innerHTML = `<div class="muted small">Type a name and press Search to see what Lidarr has.</div>`;
    } else {
      box.innerHTML = `<h2>Lidarr (optional)</h2><p class="muted" style="margin:0">${esc(s.lidarr_message)}</p>
        <div class="row gap-s" style="margin-top:8px">
        <input type="text" id="musLidarrUrl" placeholder="http://192.168.1.36:8686">
        <input type="password" id="musLidarrKey" placeholder="API key" autocomplete="off">
        <button type="button" id="musLidarrTest">Test Lidarr</button></div>
        <div class="help">Paste the address and the key from Lidarr → Settings → General, then Test.
        Saved in Settings → Integrations → Music.</div><div id="musLidarrMsg"></div>`;
      box.querySelector("#musLidarrTest").onclick = async e => {
        const url = box.querySelector("#musLidarrUrl").value.trim();
        const key = box.querySelector("#musLidarrKey").value.trim();
        const msg = box.querySelector("#musLidarrMsg");
        try {
          const r = await api("/api/music/test", {lidarr_url: url, api_key: key});
          msg.innerHTML = ""; toast(r.message); loadMusic();
        } catch (err) { msg.innerHTML = `<div class="err">${esc(err.message)}</div>`; }
      };
    }
    renderFolders();
    const select = $("musPreset");
    const labels = {small: "Small — 128k", balanced: "Balanced — 192k", high: "High — 256k"};
    select.innerHTML = Object.entries(labels)
      .map(([value, text]) => `<option value="${value}">${text}</option>`).join("");
    select.value = s.preset.chosen;
    select.onchange = async () => {
      try {
        await api("/api/settings", {music: {preset: select.value}});
        toast(`Music preset set to ${labels[select.value]}. New encodes use it.`);
      } catch (err) { toast(err.message); }
    };
  }

  async function loadArtists(q) {
    const box = $("musArtists");
    if (!box) return;
    try {
      box.innerHTML = `<div class="muted small">Searching…</div>`;
      const data = await api("/api/music?lidarr=1&q=" + encodeURIComponent(q || ""));
      const artists = data.artists || [];
      box.innerHTML = artists.length ? artists.map(a =>
        `<div style="padding:4px 0;border-bottom:1px solid rgba(255,255,255,.05)"><b>${esc(a.name)}</b> <span class="muted">${a.album_count != null ? a.album_count + " albums" : ""}${a.path ? " · " + esc(a.path) : ""}${a.monitored ? " · monitored" : ""}</span></div>`).join("")
        : `<div class="muted">No artists matched.</div>`;
    } catch (err) { box.innerHTML = `<div class="err">${esc(err.message)}</div>`; }
  }

  function addFolderRow(list, value) {
    const d = document.createElement("div"); d.className = "frow";
    d.innerHTML = `<input type="text" placeholder="/mnt/..." value="${esc(value)}"><button class="fb-open" type="button">Browse…</button><button class="danger" title="Remove">✕</button>`;
    d.querySelector(".danger").onclick = () => d.remove();
    d.querySelector(".fb-open").onclick = () => browseFolder(d.querySelector("input"));
    list.appendChild(d);
  }
  function renderFolders() {
    const list = $("musFolders");
    list.innerHTML = "";
    ((musicData && musicData.folders) || []).forEach(f => addFolderRow(list, f));
  }
  const folderValues = id => [...$(id).querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean);

  async function loadMusic() {
    try { musicData = await api("/api/music"); } catch (e) { return toast(e.message); }
    renderMusic();
  }

  $("musRefresh").onclick = loadMusic;
  $("musAddFolder").onclick = () => addFolderRow($("musFolders"), "");
  $("musSaveFolders").onclick = async e => {
    const music = folderValues("musFolders");
    try {
      // keep movies/tv exactly as they are; only the music list changes
      const current = (settings && settings.watch_folders) || {};
      await busy(e.target, async () => {
        const r = await api("/api/settings", {watch_folders: {
          movies: current.movies || [], tv: current.tv || [], music}});
        return r.message || "Music folders saved.";
      });
      loadMusic();
    } catch (err) { toast(err.message); }
  };
  $("musScanNow").onclick = async e => {
    const button = e.target; button.disabled = true;
    try {
      const r = await api("/api/music/scan", {});
      toast(r.message || "Music scan started.");
    } catch (err) { toast(err.message); }
    button.disabled = false;
    setTimeout(loadMusic, 3000);
  };

  macenc.tab("music", {
    async open() {
      await loadMusic();
      clearInterval(musicTimer); musicTimer = setInterval(() => { if (!document.hidden) loadMusic(); }, 30000);
    },
    close() { clearInterval(musicTimer); },
  });
})();
