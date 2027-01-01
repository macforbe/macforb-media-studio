// Movie night (features/movie_night.py, 1.70.0)
(() => {
  const CHOICES = {
    mnTime: ["minutes", [[0, "Any length"], [90, "Up to 1½ hours"], [120, "Up to 2 hours"], [150, "Up to 2½ hours"]]],
    mnWho: ["who", [["all", "Grown-ups"], ["teens", "Teens too"], ["kids", "Little kids too"]]],
    mnMood: ["mood", [["any", "Anything"], ["laugh", "Make us laugh"], ["thrill", "Action"], ["scare", "Scare us"], ["escape", "Another world"], ["cozy", "Cozy"], ["story", "A good story"]]],
  };
  let want = {minutes: 0, who: "all", mood: "any"}, items = [], shown = [], chosen = null, count = 3;
  try { want = {...want, ...JSON.parse(localStorage.getItem("macenc.movienight") || "{}")}; } catch (e) {}

  const length = m => !m ? "" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
  const ends = m => m ? `Start now, done by ${new Date(Date.now() + m * 60000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"})}` : "";
  const facts = m => [length(m.runtime), m.cert, m.score && `★ ${m.score}`, m.genres.slice(0, 2).join(", ")].filter(Boolean).map(esc).join(" · ");
  const trailer = m => m.trailer ? `<a class="mn-link" target="_blank" rel="noopener noreferrer" href="https://www.youtube.com/watch?v=${encodeURIComponent(m.trailer)}">Trailer</a>` : "";
  const poster = m => `<div class="mn-art"><span>${esc(m.title)}</span>${m.has_poster ? `<img alt="" src="/api/poster?id=${m.id}&s=large" data-onerror="remove">` : ""}</div>`;

  function choices() {
    for (const [id, [key, options]] of Object.entries(CHOICES))
      $(id).innerHTML = options.map(([value, text]) => `<button type="button" role="radio" aria-checked="${want[key] === value}" data-mn-key="${key}" data-mn-value="${value}">${text}</button>`).join("");
  }
  function draw() {
    if (chosen) {
      $("mnPicks").innerHTML = `<div class="mn-tonight">${poster(chosen)}<div><p class="muted">Tonight</p><h2>${esc(chosen.title)}</h2>
        <p>${facts(chosen)}</p><p class="mn-ends">${ends(chosen.runtime)}</p><p class="muted">${esc(chosen.overview)}</p>
        <div class="mn-go">${trailer(chosen)}<button type="button" data-mn="back">Change our mind</button></div></div></div>`;
      return;
    }
    $("mnPicks").innerHTML = items.length ? `<div class="mn-cards mn-${items.length}">${items.map((m, i) => `<article style="--i:${i}">${poster(m)}
      <h2>${esc(m.title)} <small>${esc(m.year)}</small></h2><p class="small">${facts(m)}</p><p class="small mn-ends">${ends(m.runtime)}</p>
      <p class="muted small mn-plot">${esc(m.overview)}</p>
      <div class="mn-go"><button type="button" class="primary" data-mn="watch" data-id="${m.id}">Watch this</button>${trailer(m)}<button type="button" data-mn="seen" data-id="${m.id}">Seen it</button></div></article>`).join("")}</div>` : "";
  }
  async function pick(n = count) {
    count = n; chosen = null;
    const d = await api("/api/movie-night/pick", {...want, count: n, shown});
    items = d.items; shown = [...shown, ...items.map(m => m.id)].slice(-60);
    draw();
    $("mnNote").innerHTML = items.length ? `Picked from ${d.fits.toLocaleString()} of your movies.` + (d.resting ? ` ${d.resting} you've seen ${d.resting === 1 ? "is" : "are"} left out. <button type="button" class="mn-plain" data-mn="reset">Bring ${d.resting === 1 ? "it" : "them"} back</button>` : "")
      : "None of your movies fit that. Try another mood or more time.";
    document.querySelector('[data-mn="three"]').textContent = items.length ? "Pick three more" : "Pick three";
  }
  const show = () => $("mnPicks").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest"});

  document.addEventListener("click", async e => {
    const option = e.target.closest("[data-mn-key]"), b = e.target.closest("[data-mn]");
    if (option) {
      const key = option.dataset.mnKey;
      want[key] = key === "minutes" ? +option.dataset.mnValue : option.dataset.mnValue;
      localStorage.setItem("macenc.movienight", JSON.stringify(want));
      choices();
      document.querySelector(`[data-mn-key="${key}"][aria-checked="true"]`).focus();
    }
    if (!b) return;
    const what = b.dataset.mn, movie = items.find(m => m.id === +b.dataset.id);
    if (what === "open") return showTab("movie_night");
    b.disabled = true;
    try {
      if (what === "three" || what === "one") { await pick(what === "one" ? 1 : 3); show(); }
      if (what === "reset") { toast((await api("/api/movie-night/reset", {})).message); await pick(); }
      if (what === "watch") { toast((await api("/api/movie-night/mark", {id: movie.id, what})).message); chosen = movie; draw(); show(); }
      if (what === "back") { await api("/api/movie-night/mark", {id: chosen.id, what: "undo"}); chosen = null; draw(); }
      if (what === "seen") {                                   // swap in another one in the same place
        toast((await api("/api/movie-night/mark", {id: movie.id, what})).message);
        const d = await api("/api/movie-night/pick", {...want, count: 1, shown: [...shown, ...items.map(m => m.id)]});
        const other = d.items.find(m => !items.some(i => i.id === m.id));
        items = items.flatMap(m => m !== movie ? [m] : other ? [other] : []);
        if (other) shown.push(other.id);
        draw();
      }
    } catch (err) { toast(err.message); }
    b.disabled = false;
  });
  macenc.tab("movie_night", {open: choices});
  document.addEventListener("macenc:status", () => {           // Simple view has no tabs: a way in from its Home page
    if (!$("simpleTab") || $("mnOpen")) return;
    $("simpleTab").insertAdjacentHTML("beforeend", `<section class="card mn-open" id="mnOpen"><div><b>Movie night</b>
      <p class="muted small">Can't decide? Let macenc pick from the movies you own.</p></div><button type="button" data-mn="open">Pick a movie</button></section>`);
  });
})();
