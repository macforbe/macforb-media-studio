// Library check-up (features/checkup.py, 1.69.0)
(() => {
  let timer = null, last = {};
  const many = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
  const name = path => { const t = niceTitle(path.split("/").pop()); return esc(t.title + (t.sub ? " · " + t.sub : "")); };
  const put = (id, html) => { if (last[id] !== html) { $(id).innerHTML = html; last[id] = html; } $(id).classList.toggle("hidden", !html); };
  const row = (path, text, button = "") => `<div class="cu-row"><div class="cu-text"${detailsFor(path)}><b>${name(path)}</b>
    <span class="muted small">${text}</span></div>${button}</div>`;

  function draw(d) {
    const left = d.total - d.checked, percent = d.total ? Math.floor(100 * d.checked / d.total) : 0;
    const good = d.checked - d.problems.length - d.unsure;
    const title = !d.total ? "No videos found yet" : d.on && left ? "Checking your videos" : left ? (d.checked ? "Paused" : "Do your videos still play?") : d.problems.length ? `${many(d.problems.length, "video")} may be damaged` : "Every video plays";
    put("cuVideos", `<h2>Videos</h2><div class="cu-title">${title}</div>
      <p class="muted">${left ? `macenc plays a few seconds from the start, middle and end of each video. It only reads them, one at a time, in the background.` : d.on ? "New videos are checked as they arrive." : "Checking is paused, so new videos aren't checked."}</p>
      ${d.checked && left ? `<div class="cu-bar"><i style="width:${percent}%"></i></div>` : ""}
      ${d.checked ? `<p class="small">${d.checked.toLocaleString()} of ${many(d.total, "video")} checked · ${good.toLocaleString()} fine${d.unsure ? ` · ${d.unsure} couldn't be tested` : ""}${d.on && left && d.seconds_left ? ` · about ${shortDur(d.seconds_left)} left` : ""}</p>` : ""}
      ${d.on && d.file ? `<p class="muted small">Now: ${name(d.file)}</p>` : ""}
      ${left || !d.on ? `<button type="button" class="${d.on ? "" : "primary"}" data-cu="run" data-on="${d.on ? "" : 1}">${d.on ? "Pause" : d.checked ? "Carry on" : `Check ${many(d.total, "video")}`}</button>` : ""}`);
    put("cuProblems", d.problems.length ? `<h2>Needs a look</h2><p class="muted small">Play these yourself to be sure. Click one for its details.</p>` +
      d.problems.map(p => row(p.path, `${esc(p.label)}. ${esc(p.detail)}`, `<button type="button" data-cu="recheck" data-path="${esc(p.path)}">Check again</button>`)).join("") : "");
    put("cuRetry", d.retry.length ? `<h2>Worth another try</h2><div class="cu-head"><p class="muted small">macenc couldn't shrink these before, but they play fine.</p>
      <button type="button" class="primary" data-cu="retry">Try ${d.retry.length === 1 ? "it" : `all ${d.retry.length}`} again</button></div>
      <details><summary>Show ${d.retry.length === 1 ? "it" : "them"}</summary>${d.retry.map(r => row(r.path, gb(r.size), `<button type="button" data-cu="retry" data-path="${esc(r.path)}">Try again</button>`)).join("")}</details>` : "");
    put("cuDrives", `<h2>Drives</h2>` + d.drives.map(v => {
      const when = v.days_left != null ? (v.days_left > 730 ? "room for years" : `full in about ${v.days_left > 60 ? many(Math.round(v.days_left / 30), "month") : many(Math.max(1, Math.round(v.days_left)), "day")}`)
        : v.per_day != null ? "not filling up" : `a forecast follows after ${d.forecast_days} days of notes`;
      return `<div class="cu-drive cu-${v.state}"><div class="cu-head"><b>${esc(v.drive)}</b><span class="small">${gb(v.free)} free of ${gb(v.total)}</span></div>
        <div class="cu-bar"><i style="width:${Math.round(100 * (1 - v.free / v.total))}%"></i></div><p class="muted small">${when}</p></div>`; }).join(""));
    put("cuDouble", `<h2>In your library twice</h2>` + (d.duplicates.length ? `<p class="muted small">${many(d.duplicates_total, "title")} with more than one copy. Keeping only the biggest of each would free about ${gb(d.duplicates_bytes)}. macenc deletes nothing here.${d.duplicates_total > d.duplicates.length ? ` The ${d.duplicates.length} biggest are listed.` : ""}</p>` +
      d.duplicates.map(g => `<div class="cu-row"><div class="cu-text"><b>${name(g.files[0].path)}</b>${g.files.map(f => `<span class="muted small cu-path"${detailsFor(f.path)}>${gb(f.size)} · ${esc(f.path)}</span>`).join("")}</div>
        <button type="button" data-cu="keep" data-name="${esc(g.name)}">Keep both</button></div>`).join("") : `<p class="muted">Nothing is there twice.</p>`));
  }
  const refresh = () => api("/api/checkup").then(draw).catch(err => put("cuVideos", `<div class="err">${esc(err.message)}</div>`));

  document.addEventListener("click", e => {
    const b = e.target.closest("[data-cu]"); if (!b) return;
    e.stopPropagation();
    const what = b.dataset.cu;
    if (what === "open") return showTab("checkup");
    const body = what === "run" ? {on: !!b.dataset.on} : what === "keep" ? {name: b.dataset.name} : b.dataset.path ? {path: b.dataset.path} : {};
    busy(b, async () => { const m = (await api("/api/checkup/" + what, body)).message; await refresh(); return m; });
  });
  macenc.tab("checkup", {
    open() { refresh(); timer = setInterval(() => { if (!document.hidden) refresh(); }, 5000); },
    close() { clearInterval(timer); },
  });
  // Simple view has no tabs: a way in from its Home page (added with the first status: that page loads after this file)
  document.addEventListener("macenc:status", () => {
    if (!$("simpleTab") || $("cuOpen")) return;
    $("simpleTab").insertAdjacentHTML("beforeend", `<section class="card cu-head" id="cuOpen"><div><b>Library check-up</b>
      <p class="muted small">Do your videos still play, is there room, is anything there twice?</p></div><button type="button" data-cu="open">Open</button></section>`);
  });
})();
