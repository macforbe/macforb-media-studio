// Details page (1.28.0): one movie or show, opened by clicking anything marked data-details="path=…|movie=…|show=…".
// The address becomes #details?…, so the browser's Back button returns to where you were, and the page can be
// bookmarked or reloaded.
(() => {
  let lastTab = "dash", current = null, links = null, season = null;

  // remember which tab was open, so "‹ Back" can return to it after a reload too
  const realShowTab = showTab;
  window.showTab = which => {
    if (which !== "details") {
      lastTab = which;
      if (queryFromHash()) history.replaceState(null, "", location.pathname + location.search);   // left through the tab bar
    }
    return realShowTab(which);
  };

  window.openDetails = query => { location.hash = "details?" + query; };
  const queryFromHash = () => location.hash.startsWith("#details?") ? location.hash.slice("#details?".length) : null;

  function route() {
    const query = queryFromHash();
    if (query) { showTab("details"); load(query); }
    else if (!$("detailsTab").classList.contains("hidden")) showTab(lastTab);
  }
  window.addEventListener("hashchange", route);
  $("dtBack").onclick = () => history.length > 1 ? history.back() : (location.hash = "");

  // a click on a poster or title anywhere (but not on a button or link inside it)
  document.addEventListener("click", e => {
    if (e.target.closest("button, a, input, select, textarea")) return;
    const target = e.target.closest("[data-details]");
    if (target) { e.preventDefault(); openDetails(target.dataset.details); }
  });
  document.addEventListener("keydown", e => {
    const target = e.target.closest?.("[data-details]");
    if (target && e.key === "Enter") openDetails(target.dataset.details);
  });

  // where the Radarr/Sonarr buttons go: the address in this feature's settings, else the one in Integrations
  // (with "localhost" swapped for this page's host, so it also works from another PC at home)
  async function arrLinks() {
    if (links) return links;
    const settings = await api("/api/settings");
    const own = url => (url || "").replace(/\/+$/, "").replace(/\/\/(127\.0\.0\.1|localhost)(?=[:/]|$)/, "//" + location.hostname);
    links = {radarr: own(settings.details?.radarr_link || settings.arr.radarr.url), sonarr: own(settings.details?.sonarr_link || settings.arr.sonarr.url)};
    return links;
  }

  const hours = minutes => minutes ? `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m` : "";
  const day = text => text ? new Date(text).toLocaleDateString([], {year: "numeric", month: "short", day: "numeric"}) : "";
  const link = (href, text, cls = "") => `<a class="${cls}" target="_blank" rel="noopener noreferrer" href="${esc(href)}">${text}</a>`;

  // "Encoded · saved 3.1 GB (−72%)" and friends
  function stateText(state) {
    if (!state) return "";
    if (state.status === "encoded" && state.before) return `Encoded · saved ${gb(state.before - state.after)} (−${Math.round(100 * (1 - state.after / state.before))}%)`;
    if (state.status === "skipped") return `Skipped: ${state.detail}`;
    return STATUS_TXT[state.status] || state.status;
  }
  const stateTag = state => state ? `<span class="tag st-${esc(state.status)}">${esc(stateText(state))}</span>` : "";

  function historyCard(items) {
    return `<section class="card"><h2>macenc history</h2>${items?.length ? `<div class="dt-history">${items.slice().reverse().map(h => `<div>
        <time>${esc(h.at.slice(0, 16))}</time><span class="w">${esc(h.worker)}</span>
        <span>${esc(h.text) || "–"}${current.kind === "show" ? `<span class="f">${esc(h.file)}</span>` : ""}</span></div>`).join("")}</div>`
      : `<div class="muted">Nothing in the encode log for this yet.</div>`}</section>`;
  }

  function facts(rows) {
    const shown = rows.filter(([, value]) => value !== "" && value != null && value !== false);
    return shown.length ? `<dl class="dt-facts">${shown.map(([name, value]) => `<dt>${esc(name)}</dt><dd>${value}</dd>`).join("")}</dl>` : "";
  }

  function header(d, l) {
    const isShow = d.kind === "show", isMovie = d.kind === "movie";
    const r = d.ratings || {};
    const chips = [
      r.imdb && `<span class="dt-chip"><b>★</b>IMDb ${r.imdb}</span>`, r.tmdb && `<span class="dt-chip">TMDb ${r.tmdb}</span>`,
      r.rottenTomatoes && `<span class="dt-chip">🍅 ${Math.round(r.rottenTomatoes)}%</span>`, r.metacritic && `<span class="dt-chip">Metacritic ${Math.round(r.metacritic)}</span>`,
      isShow && d.rating && `<span class="dt-chip"><b>★</b>${d.rating}</span>`,
      d.res && `<span class="dt-chip">${esc(d.res)}</span>`, d.hdr && `<span class="dt-chip">${esc(d.hdr)}</span>`, d.quality && `<span class="dt-chip">${esc(d.quality)}</span>`,
    ].filter(Boolean).join("");
    const meta = (isShow ? [d.first && (d.first + (d.last && d.last !== d.first ? "–" + (d.show_status === "continuing" ? "" : d.last) : "")),
                            d.network, `${d.seasons?.length || 0} season${d.seasons?.length === 1 ? "" : "s"}`, d.cert, (d.genres || []).join(", ")]
                         : [d.year, hours(d.runtime), d.cert, (d.genres || []).join(", ")]).filter(Boolean);
    const state = d.state || (isShow ? {status: d.status} : null);
    const actions = [
      isMovie && d.file && ["waiting", "fine"].includes(d.state?.status) && `<button class="primary" data-dt="encode" data-file="${esc(d.file)}">Encode next</button>`,
      d.kind === "file" && ["waiting", "fine", "skipped"].includes(d.state?.status) && `<button class="primary" data-dt="encode" data-file="${esc(d.file)}">Encode next</button>`,
      isShow && d.enc?.waiting && `<button class="primary" data-dt="encode-show">Encode waiting episodes (${d.enc.waiting})</button>`,
      d.trailer && link(`https://www.youtube.com/watch?v=${encodeURIComponent(d.trailer)}`, "▶ Trailer", isMovie && !(d.file && ["waiting", "fine"].includes(d.state?.status)) ? "primary" : ""),
      isMovie && d.file && `<button data-dt="plex">Rescan in Plex</button>`, isShow && d.files && `<button data-dt="plex">Rescan in Plex</button>`,
      isMovie && l.radarr && d.tmdb && link(`${l.radarr}/movie/${d.tmdb}`, "Radarr ↗"),
      isShow && l.sonarr && d.slug && link(`${l.sonarr}/series/${encodeURIComponent(d.slug)}`, "Sonarr ↗"),
      d.imdb && link(`https://www.imdb.com/title/${encodeURIComponent(d.imdb)}/`, "IMDb ↗"),
      isMovie && d.tmdb && link(`https://www.themoviedb.org/movie/${d.tmdb}`, "TMDb ↗"),
      isShow && d.tvdb && link(`https://www.thetvdb.com/dereferrer/series/${d.tvdb}`, "TVDB ↗"),
    ].filter(Boolean).join("");
    return `${d.poster ? `<img class="dt-poster" alt="" src="${posterUrl(d.poster, "large")}" onerror="this.remove()">` : ""}
      <div class="dt-info">
        <div class="eyebrow">${isMovie ? "Movie · Radarr" : isShow ? "TV show · Sonarr" : "File"}${d.monitored === false ? " · unmonitored" : ""}</div>
        <h1>${esc(d.title)}</h1>
        ${meta.length ? `<div class="dt-meta">${meta.map(m => `<span>${esc(m)}</span>`).join("")}</div>` : ""}
        ${chips || state ? `<div class="dt-chips">${chips}${stateTag(state)}</div>` : ""}
        ${d.overview ? `<div class="dt-overview">${esc(d.overview)}</div>` : ""}
        ${d.note ? `<div class="dt-overview muted">${esc(d.note)}</div>` : ""}
        ${actions ? `<div class="dt-actions">${actions}</div>` : ""}
      </div>`;
  }

  // "Quality for this title" (features/title_quality.py); left out when that feature isn't installed
  const QUALITY_HELP = {quality: "Best quality: lower CQ and higher bitrate caps, for favourites and grainy films. Files come out bigger.",
    normal: "Uses the quality from Settings → Encoding.", smaller: "Smaller files: a little more compression.",
    never: "Never encoded: it's off the waiting list and the queue."};
  function qualityCard(d) {
    const tq = d.title_quality;
    if (!tq || d.kind === "file") return "";
    const encoded = d.kind === "movie" ? d.state?.status === "encoded" : (d.enc?.encoded || 0) > 0;
    return `<section class="card"><h2>Quality for this title</h2>
      <div class="dt-seasons" id="dtQuality">${Object.entries(tq.levels).map(([level, label]) =>
        `<button data-quality="${level}" class="${level === tq.level ? "on" : ""}">${esc(label)}</button>`).join("")}</div>
      <div class="muted small">${esc(tq.auto || QUALITY_HELP[tq.level] || "")}
        ${encoded && !d.originals?.items?.length ? " Files that are already encoded stay as they are" + (d.originals?.enabled ? " unless their original is still kept (see Kept originals)" : ": macenc didn't keep their originals (Settings → Encoding → Keep originals), so better quality for those needs a fresh download in " + (d.kind === "movie" ? "Radarr" : "Sonarr")) + "." : ""}</div></section>`;
  }

  // "Kept originals" (features/keep_originals.py): put the original back, or encode it again from the original
  function originalsCard(d) {
    const items = d.originals?.items || [];
    if (!items.length) return "";
    return `<section class="card"><h2>Kept originals</h2>
      <div class="muted small">The original of ${items.length === 1 ? "this encode is" : "these encodes are"} still kept on its drive.</div>
      ${items.map(o => `<div class="dt-orig">
        <div><div class="tt">${esc(o.file)}</div><div class="sm">${gb(o.size)} original · ${gb(o.new_size)} encode · kept until ${day(new Date(o.until * 1000).toISOString())}</div></div>
        <div class="right"><button data-orig="restore" data-id="${esc(o.id)}">Restore original</button>
          <button data-orig="again" data-id="${esc(o.id)}">Encode again from original</button></div></div>`).join("")}</section>`;
  }

  // "Before / after" pictures (features/compare.py): the same moment of the original and the encode, with a slider
  function compareHtml(c) {
    if (!c?.found) return "";
    const pic = (n, which) => `/api/compare/picture?key=${c.key}&n=${n}&which=${which}`;
    const first = c.moments[Math.floor(c.moments.length / 2)] || c.moments[0];
    return `<div class="cmp" data-key="${esc(c.key)}">
        <div class="cmp-view"><img class="cmp-a" alt="Original" src="${pic(first.n, "a")}"><img class="cmp-b" alt="Encode" src="${pic(first.n, "b")}">
          <div class="cmp-line"></div><span class="cmp-label l">Original</span><span class="cmp-label r">Encode</span></div>
        <input type="range" class="cmp-range" min="0" max="100" value="50" aria-label="Slide between the original and the encode">
        <div class="dt-seasons">${c.moments.map(m => `<button data-moment="${m.n}" class="${m.n === first.n ? "on" : ""}">${clock(m.seconds)}</button>`).join("")}
          <span class="muted small">${gb(c.sizes[0])} → ${gb(c.sizes[1])}${c.hdr ? (c.tonemapped ? " · HDR shown in normal colours" : " · HDR (colours look pale here)") : ""}</span></div></div>`;
  }
  const clock = s => `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  function compareCard(d) {
    return d.compare?.found ? `<section class="card wide"><h2>Before / after</h2>${compareHtml(d.compare)}</section>` : "";
  }
  async function openCompare(file) {                  // an episode's pictures, in a window over the page
    const c = await api("/api/compare?path=" + encodeURIComponent(file)).catch(() => null);
    if (!c?.found) return toast("No before/after pictures for this episode (they're saved for encodes from now on).");
    const box = document.createElement("div"); box.className = "cmp-modal";
    box.innerHTML = `<div class="card"><div class="row"><h2>${esc(c.name)}</h2><button class="right" data-close>Close</button></div>${compareHtml(c)}</div>`;
    box.addEventListener("click", e => { if (e.target === box || e.target.closest("[data-close]")) box.remove(); });
    document.body.appendChild(box);
  }
  // the slider and the moment buttons work the same on the page and in the window
  document.addEventListener("input", e => {
    if (!e.target.classList.contains("cmp-range")) return;
    e.target.closest(".cmp").querySelector(".cmp-view").style.setProperty("--cut", e.target.value + "%");
  });
  document.addEventListener("click", e => {
    const b = e.target.closest(".cmp [data-moment]"); if (!b) return;
    const box = b.closest(".cmp"), key = box.dataset.key;
    box.querySelector(".cmp-a").src = `/api/compare/picture?key=${key}&n=${b.dataset.moment}&which=a`;
    box.querySelector(".cmp-b").src = `/api/compare/picture?key=${key}&n=${b.dataset.moment}&which=b`;
    box.querySelectorAll("[data-moment]").forEach(x => x.classList.toggle("on", x === b));
  });

  function movieBody(d) {
    const s = d.state || {};
    return `${compareCard(d)}${qualityCard(d)}${originalsCard(d)}<section class="card"><h2>macenc</h2>
        <div class="dt-state"><span class="big">${esc(stateText(s) || "No file")}</span></div>
        ${facts([["Before", s.before && gb(s.before)], ["After", s.after && gb(s.after)],
                 ["Quality check", s.score && `${esc(s.score.method)} ${s.score.score}${s.score.low ? " · low, kept the original" : ""}`]])}</section>
      <section class="card"><h2>File</h2>${facts([
        ["Video", [d.res, d.codec, d.hdr].filter(Boolean).map(esc).join(" · ")], ["Audio", esc(d.audio) + (d.audio_tracks > 1 ? ` · ${d.audio_tracks} tracks` : "")],
        ["Subtitles", d.subs ? `${d.subs} track${d.subs === 1 ? "" : "s"}` : ""], ["Size", d.size && gb(d.size)], ["Quality", esc(d.quality)],
        ["Path", d.file ? `<span class="small">${esc(d.file)}</span>` : "No file on disk"]])}</section>
      <section class="card"><h2>About</h2>${facts([["Studio", esc(d.studio)], ["Collection", esc(d.collection)], ["Rated", esc(d.cert)],
        ["Genres", esc((d.genres || []).join(", "))], ["Added to Radarr", day(d.added)], ["Monitored", d.monitored ? "Yes, Radarr looks for upgrades" : "No"]])}</section>
      ${historyCard(d.history)}`;
  }

  function episodesHtml(d) {
    const list = d.episode_seasons.find(x => x.n === season) || d.episode_seasons[0];
    if (!list) return `<div class="muted">No episodes.</div>`;
    return list.episodes.map(e => `<div class="dt-ep${e.file && e.file === d.clicked ? " clicked" : ""}">
        <span class="n">${esc(e.label)}</span>
        <div><div class="tt">${esc(e.title || "TBA")}</div><div class="sm">${[day(e.aired), e.res, e.codec, e.quality, e.size && gb(e.size)].filter(Boolean).map(esc).join(" · ")}</div></div>
        <div class="right">${e.file ? stateTag(e) : `<span class="tag">No file</span>`}
          ${e.file && e.status === "waiting" ? `<button data-dt="encode" data-file="${esc(e.file)}">Encode next</button>` : ""}
          ${e.file && e.status === "encoded" && d.compare_on ? `<button data-dt="compare" data-file="${esc(e.file)}">Before / after</button>` : ""}</div>
      </div>`).join("");
  }

  function showBody(d) {
    const e = d.enc || {};
    const seasons = d.episode_seasons || [];
    if (season == null || !seasons.some(x => x.n === season)) {
      const clicked = seasons.find(x => x.episodes.some(ep => ep.file && ep.file === d.clicked));
      season = (clicked || seasons.find(x => x.n > 0) || seasons[0] || {}).n;
    }
    return `<section class="card wide"><div class="row"><h2>Episodes</h2><span class="muted small">${d.files} of ${d.episodes} episodes on disk · ${gb(d.size)}</span></div>
        <div class="dt-seasons">${seasons.map(x => `<button data-season="${x.n}" class="${x.n === season ? "on" : ""}">${x.n ? "Season " + x.n : "Specials"}</button>`).join("")}</div>
        <div id="dtEpisodes">${episodesHtml(d)}</div></section>
      ${qualityCard(d)}${originalsCard(d)}<section class="card"><h2>macenc</h2>
        <div class="dt-state"><span class="big">${e.encoded || 0}</span><span class="muted">encoded · saved ${gb(e.saved || 0)}</span></div>
        ${facts([["Waiting", e.waiting], ["In queue", e.queued], ["Encoding now", e.encoding], ["Skipped", e.skipped]])}</section>
      <section class="card"><h2>About</h2>${facts([["Network", esc(d.network)], ["Status", esc(d.show_status)], ["Rated", esc(d.cert)],
        ["Genres", esc((d.genres || []).join(", "))], ["Episode length", hours(d.runtime)], ["Folder", `<span class="small">${esc(d.folder)}</span>`],
        ["Added to Sonarr", day(d.added)], ["Monitored", d.monitored ? "Yes" : "No"]])}</section>
      ${historyCard(d.history)}`;
  }

  async function load(query) {
    if (current?._query !== query) {
      season = null;
      $("dtBg").innerHTML = ""; $("dtBody").innerHTML = ""; $("dtHead").innerHTML = `<div class="muted">Loading…</div>`;
      window.scrollTo({top: 0});
    }
    let d;
    try { [d] = await Promise.all([api("/api/details?" + query), arrLinks()]); }
    catch (err) { $("dtHead").innerHTML = `<div class="err">${esc(err.message)}</div>`; return; }
    if (d.kind === "movie" || d.kind === "show")                 // the quality choice, if that feature is installed
      d.title_quality = await api(`/api/title-quality?key=${d.kind}:${d.id}`).catch(() => null);
    // kept originals and before/after pictures, if those features are installed
    const files = d.kind === "show" ? (d.episode_seasons || []).flatMap(x => x.episodes.map(ep => ep.file).filter(Boolean)) : [d.file].filter(Boolean);
    if (files.length) {
      const query = files.map(f => "path=" + encodeURIComponent(f)).join("&");
      [d.originals, d.compare] = await Promise.all([
        api("/api/originals?" + query).catch(() => null),
        d.kind === "movie" ? api("/api/compare?path=" + encodeURIComponent(d.file)).catch(() => null) : null]);
      d.compare_on = featureList.some(f => f.name === "compare");
    }
    if (queryFromHash() !== query) return;            // you clicked something else meanwhile
    if (d.error) { $("dtHead").innerHTML = `<div class="dt-info"><h1>Not found</h1><div class="dt-overview">${esc(d.error)}</div></div>`; return; }
    current = Object.assign(d, {_query: query});
    document.title = `${d.title} – macenc`;
    setHtml($("dtBg"), d.poster ? `<img class="blurred" alt="" src="${posterUrl(d.poster, "large")}" onerror="this.remove()">
      <img alt="" src="${posterUrl(d.poster, "fanart")}" onerror="this.remove()">` : "");
    $("dtHead").innerHTML = header(d, links);
    $("dtBody").innerHTML = d.kind === "show" ? showBody(d) : d.kind === "movie" ? movieBody(d) : historyCard(d.history);
  }

  // buttons on the page
  $("detailsTab").addEventListener("click", async e => {
    const b = e.target.closest("button"); if (!b || !current) return;
    if (b.dataset.season != null) {
      season = +b.dataset.season;
      $("detailsTab").querySelectorAll("[data-season]").forEach(x => x.classList.toggle("on", x === b));
      $("dtEpisodes").innerHTML = episodesHtml(current);
      return;
    }
    if (b.dataset.orig) {
      const again = b.dataset.orig === "again";
      if (!confirm(again ? "Put the original back and encode it again from it? The current encode is deleted."
                         : "Put the original back? The encode is deleted, and macenc won't encode this file again by itself.")) return;
      b.disabled = true;
      try { toast((await api("/api/originals/restore", {id: b.dataset.id, again})).message); load(current._query); }
      catch (err) { toast(err.message); b.disabled = false; }
      return;
    }
    if (b.dataset.dt === "compare") { openCompare(b.dataset.file); return; }
    if (b.dataset.quality) {
      try {
        const r = await api("/api/title-quality", {key: `${current.kind}:${current.id}`, level: b.dataset.quality});
        toast(r.message); load(current._query);
      } catch (err) { toast(err.message); }
      return;
    }
    const action = b.dataset.dt; if (!action) return;
    b.disabled = true;
    try {
      if (action === "encode") toast((await api("/api/queue/add", {file: b.dataset.file})).message);
      if (action === "encode-show") toast((await api("/api/shows/queue", {id: current.id})).message);
      if (action === "plex") toast((await api(current.kind === "show" ? "/api/shows/plex" : "/api/movies/plex", {id: current.id})).message);
      load(current._query);                        // show the new state
    } catch (err) { toast(err.message); b.disabled = false; }
  });

  macenc.tab("details", {open() {}, close() { document.title = "macenc – GPU re-encoder"; }});
  if (queryFromHash()) route();                    // opened from a bookmark or after a reload
})();
