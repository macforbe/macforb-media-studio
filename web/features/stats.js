// Stats page (features/stats.py)
(() => {
  const percent = share => `${Math.round(share * 100)}%`;
  const saved = row => row.before - row.after;
  function table(head, body) {
    return `<div class="st-table"><table><thead><tr>${head.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body.join("")}</tbody></table></div>`;
  }
  function draw(s) {
    const t = s.totals, f = s.forecast;
    $("stTiles").innerHTML = [
      ["Space saved", gb(t.saved), `${percent(t.share_saved)} of ${gb(t.before)}`],
      ["Files encoded", t.files.toLocaleString(), `${gb(t.after)} now`],
      ["Waiting", f.waiting.toLocaleString(), `${gb(f.backlog_bytes)} in the backlog`],
      ["Finish in about", f.days_left == null ? "–" : f.days_left < 1 ? "today" : `${Math.ceil(f.days_left)} days`,
       `${f.per_day.toFixed(1)} files a day lately · about ${gb(f.expected_saving)} more to save`],
    ].map(([label, big, sub]) => `<div class="card"><h2>${label}</h2><div class="big">${big}</div><div class="muted small">${esc(sub)}</div></div>`).join("");
    // the last 30 days, oldest left; days with nothing still get a place
    const byDay = Object.fromEntries(s.days.map(d => [d.day, d]));
    const days = [...Array(30)].map((_, i) => { const d = new Date(Date.now() - (29 - i) * 86400000); return d.toLocaleDateString("sv-SE"); });
    const most = Math.max(1, ...s.days.map(saved));
    $("stDays").innerHTML = days.map(day => { const d = byDay[day];
      return `<div class="st-day" title="${day}: ${d ? `${d.files} files, ${gb(saved(d))} saved` : "nothing"}">
        <div class="st-bar" style="height:${d ? Math.max(3, 100 * saved(d) / most) : 0}%"></div><span>${+day.slice(8)}</span></div>`; }).join("");
    $("stLibs").innerHTML = s.libraries.length ? table(["Folder", "Files", "Before", "After", "Saved"], s.libraries.map(l =>
      `<tr><td><span class="tag">${esc(l.kind)}</span> ${esc(l.folder)}</td><td>${l.files}</td><td>${gb(l.before)}</td><td>${gb(l.after)}</td>
       <td><b>${gb(saved(l))}</b> <span class="muted">${percent(saved(l) / l.before)}</span></td></tr>`)) : `<div class="muted">Nothing encoded yet.</div>`;
    $("stGpus").innerHTML = s.gpus.length ? table(["GPU", "Files", "Saved", "Time per file", "Files per hour"], s.gpus.map(g => {
      const perFile = g.timed ? g.seconds / g.timed : null;
      return `<tr><td>${esc(g.label)}</td><td>${g.files}</td><td>${gb(saved(g))}</td><td>${perFile ? shortDur(perFile) : "–"}</td>
        <td>${perFile ? (3600 / perFile).toFixed(1) : "–"}</td></tr>`; })) : `<div class="muted">No encodes in the log yet.</div>`;
    $("stBig").innerHTML = s.biggest.map(b => `<div class="st-big"${detailsFor(b.path)}><span class="tt">${esc((t => t.title + (t.sub ? " · " + t.sub : ""))(niceTitle(b.path.split("/").pop())))}</span>
      <span class="muted">${gb(b.before)} → ${gb(b.after)}</span><b>${gb(b.saved)}</b></div>`).join("") || `<div class="muted">Nothing yet.</div>`;
  }
  macenc.tab("stats", {
    async open() {
      try { draw(await api("/api/stats")); }
      catch (err) { $("stTiles").innerHTML = `<div class="err">${esc(err.message)}</div>`; }
    },
  });
})();
