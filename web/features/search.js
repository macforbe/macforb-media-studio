// Search from anywhere (features/search.py): Ctrl+K / ⌘K or "/" opens it; arrows + Enter choose, Esc closes.
// Finds movies and shows (from the server), pages, Settings sections and actions (listed here).
(() => {
  const box = document.createElement("div");
  box.className = "sk-back hidden";
  box.innerHTML = `<div class="sk" role="dialog" aria-label="Search">
      <input id="skInput" type="search" placeholder="Search movies, shows, pages, settings, actions…" autocomplete="off" spellcheck="false">
      <div id="skList" class="sk-list" role="listbox"></div>
      <div class="sk-foot muted small"><span><kbd>↑</kbd><kbd>↓</kbd> choose</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>
    </div>`;
  document.body.appendChild(box);
  const input = $("skInput"), list = $("skList");
  let results = [], chosen = 0, workers = [], typingTimer = null, asked = 0;

  // a search button next to the bell / clock in the top bar
  const button = document.createElement("button");
  button.className = "sk-open"; button.title = "Search (Ctrl+K)"; button.setAttribute("aria-label", "Search");
  button.innerHTML = `<span aria-hidden="true">⌕</span><kbd>${navigator.platform.includes("Mac") ? "⌘" : "Ctrl"} K</kbd>`;
  document.querySelector("header .right").prepend(button);
  button.onclick = () => open();

  // pages, Settings sections and actions; "words" are extra things you might type
  function commands() {
    const pages = [["dash", "Dashboard"], ["mov", "Movies"], ["tv", "TV Shows"], ["ai", "Ask AI"], ["set", "Settings"],
                   ["req", "Requirements"], ["wiz", "Setup wizard"], ["about", "About"],
                   ...featureList.filter(f => f.tab && !f.tab.hidden).map(f => [f.name, f.tab.label || f.title])];
    const list = pages.map(([tab, label]) => ({icon: "▤", title: label, sub: "Page", words: "page tab go " + tab, run: () => showTab(tab)}));
    for (const [id, label, sub] of SECTIONS)
      list.push({icon: "⚙︎", title: `Settings → ${label}`, sub, words: "settings " + sub, run: () => { showTab("set"); showSection(id); }});
    list.push({icon: "↻", title: "Quick scan for new files", sub: "Action", words: "scan rescan look new files",
               run: async () => toast((await api("/api/scan/quick", {})).message)});
    for (const w of workers) {
      const name = w.card || w.name, act = (action, title) => ({icon: "▶", title: `${title} ${name}`, sub: "GPU", words: `gpu worker ${w.name} ${action}`,
        run: async () => toast((await api("/api/worker", {worker: w.name, action})).message)});
      if (w.state === "stopped") list.push(act("start", "Start"));
      else {
        list.push(w.state === "paused" ? act("resume", "Resume") : act("pause", "Pause"));
        list.push(act("stop-after", "Stop after the current file:"), act("stop", "Stop now:"));
      }
    }
    list.push({icon: "⏻", title: "Log out", sub: "Action", words: "sign out logout", run: () => $("logout").click()});
    return list;
  }
  const matches = (item, text) => text.toLowerCase().split(/\s+/).filter(Boolean)
    .every(part => (item.title + " " + item.sub + " " + item.words).toLowerCase().includes(part));

  function draw() {
    list.innerHTML = results.length ? results.map((r, i) => `<div class="sk-item${i === chosen ? " on" : ""}" role="option" data-i="${i}">
        ${r.poster ? `<img class="thumb" alt="" src="/api/poster?${r.poster}&s=small" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'sk-icon',textContent:'🎬'}))">`
                   : `<span class="sk-icon">${esc(r.icon || "🎬")}</span>`}
        <div><div class="tt">${esc(r.title)}${r.year ? ` <span class="muted">(${esc(String(r.year))})</span>` : ""}</div><div class="sm">${esc(r.sub || "")}</div></div>
      </div>`).join("") : `<div class="muted small sk-empty">${input.value.trim() ? "Nothing found." : "Type a title, a page or an action."}</div>`;
    list.querySelector(".on")?.scrollIntoView({block: "nearest"});
  }
  async function update() {
    const text = input.value.trim(), ask = ++asked;
    const local = text ? commands().filter(c => matches(c, text)) : commands().slice(0, 8);
    results = local.slice(0, 8); chosen = 0; draw();
    if (text.length < 2) return;
    const found = await api("/api/search?q=" + encodeURIComponent(text)).catch(() => ({items: []}));
    if (ask !== asked) return;                       // you typed more meanwhile
    results = [...found.items.map(item => ({...item, run: () => { location.hash = "#details?" + item.details; }})), ...local].slice(0, 14);
    chosen = 0; draw();
  }
  async function open() {
    box.classList.remove("hidden"); input.value = ""; input.focus(); update();
    workers = ((await api("/api/status").catch(() => ({})))?.workers) || [];
    if (!input.value) update();
  }
  function close() { box.classList.add("hidden"); }
  function choose(i) { const r = results[i]; if (!r) return; close(); Promise.resolve(r.run()).catch(err => toast(err.message)); }

  input.addEventListener("input", () => { clearTimeout(typingTimer); typingTimer = setTimeout(update, 120); });
  input.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      chosen = (chosen + (e.key === "ArrowDown" ? 1 : results.length - 1)) % Math.max(results.length, 1); draw(); e.preventDefault();
    } else if (e.key === "Enter") { choose(chosen); e.preventDefault(); }
    else if (e.key === "Escape") { close(); e.stopPropagation(); }
  });
  list.addEventListener("click", e => { const row = e.target.closest("[data-i]"); if (row) choose(+row.dataset.i); });
  box.addEventListener("click", e => { if (e.target === box) close(); });
  document.addEventListener("keydown", e => {
    const typing = e.target.closest?.("input, textarea, select, [contenteditable]");
    if ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey)) { e.preventDefault(); box.classList.contains("hidden") ? open() : close(); }
    else if (e.key === "/" && !typing && box.classList.contains("hidden")) { e.preventDefault(); open(); }
  });
})();
