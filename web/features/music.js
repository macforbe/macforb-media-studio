// Music tab (feature "music", features/music.py): what's in the music folders, the chosen format and bitrate,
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
    const chosen = s.music_format;
    const lossless = chosen.format === "flac";
    $("musSum").textContent = `${s.files.toLocaleString()} music files · ${gb(s.bytes)} · ` +
      `${chosen.format.toUpperCase()}${lossless ? " (lossless)" : " " + chosen.bitrate}`;
    $("musStats").innerHTML = [
      tile("In your music folders", `${s.files.toLocaleString()} files`, gb(s.bytes)),
      tile("Encoded", s.encoded.toLocaleString(), `${gb(s.saved)} saved`),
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
        <input type="text" id="musLidarrUrl" placeholder="http://localhost:8686">
        <input type="password" id="musLidarrKey" placeholder="API key" autocomplete="off">
        <button type="button" id="musLidarrTest">Test Lidarr</button></div>
        <div class="help">Paste the address and the key from Lidarr → Settings → General, then Test.
        Saved in Settings → Integrations → Lidarr.</div><div id="musLidarrMsg"></div>`;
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
    renderFormatMenus(chosen);
  }

  // The two menus: format and bitrate. Each saves at once (Settings → Encoding → Music shows the same).
  function renderFormatMenus(chosen) {
    const formatMenu = $("musFormat"), bitrateMenu = $("musBitrate");
    // the bar is narrow: show the short name ("Opus (.opus)", "192 kbps"); the full text is the tooltip
    const fill = (menu, options, value) => {
      menu.innerHTML = options.map(([key, text]) =>
        `<option value="${esc(key)}" title="${esc(text)}">${esc(text.split(" — ")[0])}</option>`).join("");
      menu.value = value;
    };
    fill(formatMenu, chosen.formats, chosen.format);
    fill(bitrateMenu, chosen.bitrates, chosen.bitrate);
    bitrateMenu.disabled = chosen.format === "flac";          // FLAC is lossless: there is no bitrate to pick
    bitrateMenu.title = bitrateMenu.disabled ? "FLAC is lossless, so it has no bitrate" : "Bitrate (saved in Settings)";
    const save = async (changes, what) => {
      try {
        await api("/api/settings", {music: changes});
        toast(`${what} New encodes use it; files already encoded stay as they are.`);
        loadMusic();
      } catch (err) { toast(err.message); loadMusic(); }
    };
    formatMenu.onchange = () => save({format: formatMenu.value},
      `Music format set to ${formatMenu.options[formatMenu.selectedIndex].text}.`);
    bitrateMenu.onchange = () => save({bitrate: bitrateMenu.value}, `Music bitrate set to ${bitrateMenu.value}.`);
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

  // If the music list can't be read (the server restarting, the database busy with a scan), say so on
  // the page and try again in 5 seconds. Before 1.46.1 only a short pop-up said it, and the page stayed
  // empty (no menus, no counts, no folders) until you pressed Refresh.
  let musicRetry = null;
  async function loadMusic() {
    clearTimeout(musicRetry);
    if (!musicData) $("musSum").textContent = "Loading…";
    try { musicData = await api("/api/music"); } catch (e) {
      $("musSum").textContent = `Couldn't load the music list (${e.message}). Trying again…`;
      // (not while logged out: the login page is showing, and logging in opens the tab again)
      if (!$("app").classList.contains("hidden"))
        musicRetry = setTimeout(() => { if (!$("musicTab").classList.contains("hidden") && !$("app").classList.contains("hidden")) loadMusic(); }, 5000);
      return;
    }
    renderMusic();
  }

  $("musRefresh").onclick = loadMusic;
  $("musAddFolder").onclick = () => addFolderRow($("musFolders"), "");
  $("musSaveFolders").onclick = async e => {
    const music = folderValues("musFolders");
    try {
      // keep movies/tv exactly as they are; only the music list changes. Read them fresh from the
      // server: the Settings page's copy is empty until that page has been opened. (1.44.0)
      await busy(e.target, async () => {
        const current = (await api("/api/settings")).watch_folders || {};
        if (!(current.movies || []).length && !(current.tv || []).length)
          throw new Error("Couldn't read your movie and TV folders, so nothing was saved. Reload the page and try again.");
        const r = await api("/api/settings", {watch_folders: {
          movies: current.movies || [], tv: current.tv || [], music}});
        return r.message || "Music folders saved.";
      });
      loadMusic();
    } catch (err) { toast(err.message); }
  };
  // The scan runs on the server in the background (1.47.0): show how far it is, then what it found.
  let scanPoll = null;
  $("musScanNow").onclick = async e => {
    try {
      const r = await api("/api/music/scan", {});
      toast(r.message || "Music scan started.");
    } catch (err) { toast(err.message); }
    watchScan();
  };
  async function watchScan() {
    clearTimeout(scanPoll);
    let scan;
    try { scan = (await api("/api/music")).scan || {}; } catch (e) { return; }
    const button = $("musScanNow"), note = $("musScanNote");
    button.disabled = !!scan.running;
    if (note) note.textContent = scan.running ? `Scanning… ${scan.progress ? scan.progress.toLocaleString() + " files looked at" : ""}` : (scan.message || "");
    if (scan.running) scanPoll = setTimeout(watchScan, 2000);
    else if (scan.message) { loadMusic(); loadLibrary(true); }
  }

  // ---- the library: artists → albums → songs (1.47.0) ----
  // Only one level is drawn at a time, and the artist page shows 120 tiles at once, so a library of
  // 10,000 songs never becomes one long page. Covers come from /api/music/art (made once on the server).
  const lib = {artist: null, album: null, shown: 120, data: null, key: ""};
  const artUrl = (artist, album) => "/api/music/art?artist=" + encodeURIComponent(artist) + (album ? "&album=" + encodeURIComponent(album) : "");
  const initials = name => esc((name.replace(/^the\s+/i, "").match(/[\p{L}\p{N}]/u) || ["♪"])[0].toUpperCase());
  const songsWord = n => `${n.toLocaleString()} song${n === 1 ? "" : "s"}`;
  const sizeText = bytes => bytes >= 1e9 ? gb(bytes) : (bytes / 1e6).toFixed(0) + " MB";
  const STATE_TEXT = {encoded: "Encoded", queued: "Queued", encoding: "Encoding now", kept: "Left as is", waiting: "Not queued yet"};
  function tileHtml(kind, name, sub, artist, album) {
    return `<button type="button" class="ml-tile ${kind}" data-ml-${kind}="${esc(name)}" title="${esc(name)}">
      <div class="art"><div class="ph">${initials(name)}</div><img loading="lazy" alt="" src="${artUrl(artist, album)}" onerror="this.remove()"></div>
      <div class="t">${esc(name)}</div><div class="s">${esc(sub)}</div></button>`;
  }
  function crumbs() {
    const parts = [lib.artist ? `<a data-ml-go="home">Library</a>` : "Library"];
    if (lib.artist) parts.push(lib.album ? `<a data-ml-go="artist">${esc(lib.artist)}</a>` : esc(lib.artist));
    if (lib.album) parts.push(esc(lib.album));
    $("mlCrumbs").innerHTML = parts.join(`<span class="sep">›</span>`);
    $("mlSearch").classList.toggle("hidden", !!lib.artist);
  }
  async function loadLibrary(fresh) {
    const body = $("mlBody");
    const key = JSON.stringify([lib.artist, lib.album, $("mlSearch").value.trim()]);
    let url = "/api/music/library?";
    if (lib.artist) url += "artist=" + encodeURIComponent(lib.artist);
    if (lib.album) url += "&album=" + encodeURIComponent(lib.album);
    if (!lib.artist && $("mlSearch").value.trim()) url += "q=" + encodeURIComponent($("mlSearch").value.trim());
    if (fresh) url += "&fresh=1";
    crumbs();
    if (lib.key !== key) body.innerHTML = `<div class="muted">Loading…</div>`;
    try { lib.data = await api(url); } catch (e) { body.innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
    lib.key = key;
    renderLibrary();
  }
  function renderLibrary() {
    const body = $("mlBody"), d = lib.data;
    if (d.songs) {
      const total = d.songs.reduce((n, s) => n + s.size, 0), encoded = d.songs.filter(s => s.state === "encoded").length;
      let disc = null;
      const rows = d.songs.map(s => {
        const head = s.disc && s.disc !== disc ? `<tr><td colspan="4" class="muted small"><b>${esc(s.disc)}</b></td></tr>` : "";
        disc = s.disc;
        const canQueue = (s.state === "kept" || s.state === "waiting") && s.ext !== "opus";
        return head + `<tr><td class="name">${esc(s.name.replace(/\.[^.]+$/, ""))}</td><td class="muted small">${esc(s.ext.toUpperCase())}</td>
          <td class="num">${sizeText(s.size)}</td>
          <td class="num"><span class="ml-state ${s.state}"${s.why ? ` title="${esc(s.why)}"` : ""}>${STATE_TEXT[s.state] || s.state}</span>
          ${canQueue ? ` <button data-add="${esc(s.file)}">Encode next</button>` : ""}</td></tr>`;
      }).join("");
      body.innerHTML = `<div class="ml-album"><div class="art"><img alt="" src="${artUrl(d.artist, d.album)}" onerror="this.remove()"></div>
        <div><div class="muted">${songsWord(d.songs.length)} · ${sizeText(total)} · ${encoded} encoded</div>
        <div class="scroll" style="max-height:640px;margin-top:8px"><table><thead><tr><th>Song</th><th>Type</th><th class="num">Size</th><th class="num"></th></tr></thead>
        <tbody>${rows}</tbody></table></div>
        <div class="muted small" style="margin-top:6px">"Left as is": looked at and not worth encoding (hover for why); Opus files are never re-encoded.
        "Not queued yet": the next music scan decides.</div></div></div>`;
      return;
    }
    const items = d.albums || d.artists || [];
    if (!items.length) {
      body.innerHTML = `<div class="muted">${d.albums ? "No albums." : $("mlSearch").value.trim() ? "Nothing matches." : "No music found in the music folders yet."}</div>`;
      return;
    }
    const shown = items.slice(0, lib.shown);
    const tiles = d.albums
      ? shown.map(a => tileHtml("album", a.name, `${songsWord(a.songs)} · ${a.encoded}/${a.songs} encoded`, d.artist, a.name))
      : shown.map(a => tileHtml("artist", a.name, `${a.albums} album${a.albums === 1 ? "" : "s"} · ${songsWord(a.songs)}`, a.name));
    body.innerHTML = `<div class="muted small">${d.albums ? `${items.length} albums` : `${items.length} artists`}</div>
      <div class="ml-grid">${tiles.join("")}</div>` +
      (items.length > lib.shown ? `<div class="ml-more"><button type="button" data-ml-more="1">Show more (${items.length - lib.shown} left)</button></div>` : "");
  }
  $("mlBody").addEventListener("click", e => {
    const el = e.target.closest("[data-ml-artist],[data-ml-album],[data-ml-more]");
    if (!el) return;
    if (el.dataset.mlMore) { lib.shown += 120; renderLibrary(); return; }
    if (el.dataset.mlArtist != null) { lib.artist = el.dataset.mlArtist; lib.album = null; }
    else { lib.album = el.dataset.mlAlbum; }
    lib.shown = 120; loadLibrary(); $("musLib").scrollIntoView({behavior: "smooth", block: "start"});
  });
  $("mlCrumbs").addEventListener("click", e => {
    const go = e.target.closest("[data-ml-go]"); if (!go) return;
    if (go.dataset.mlGo === "home") { lib.artist = null; lib.album = null; } else { lib.album = null; }
    lib.shown = 120; loadLibrary();
  });
  let searchTimer = null;
  $("mlSearch").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { lib.shown = 120; loadLibrary(); }, 250); });

  macenc.tab("music", {
    async open() {
      loadLibrary(); watchScan();
      await loadMusic();
      clearInterval(musicTimer); musicTimer = setInterval(() => { if (!document.hidden) loadMusic(); }, 30000);
    },
    close() { clearInterval(musicTimer); clearTimeout(musicRetry); },
  });
})();
