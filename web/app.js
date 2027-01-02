// macenc dashboard (extracted from index.html in 1.54.0 so the CSP can drop 'unsafe-inline' for scripts).
// Inline image onerror handlers are replaced by data-onerror + this capture-phase listener:
// error events do not bubble, but they do pass through capture listeners.
document.addEventListener("error", (e) => {
  const t = e.target;
  if (!t || !t.dataset) return;
  if (t.dataset.onerror === "remove") t.remove();
  else if (t.dataset.onerror === "icon") t.replaceWith(Object.assign(document.createElement("span"), {className: "sk-icon", textContent: "🎬"}));
}, true);
const $ = id => document.getElementById(id);

// ---- themes (1.37.0) ----
// The saved choice lives in config.json (Settings → Themes); this browser also remembers it in
// "macenc.theme" so the login page can use it before logging in. The browser copy wins when both
// exist. "system" resolves to the light or dark pairing (light / apple-tv) from the OS setting.
const THEMES = ["apple-tv", "light", "macos", "windows", "linux", "android", "roku", "webos", "vaporwave", "matrix"];
const isThemeName = name => typeof name === "string" && (THEMES.includes(name) || name.startsWith("custom:"));
// A custom theme ("custom:<id>") is a JSON file in the data folder: its values become custom
// properties on <html>, and its simple "css" rules are added under the same selector. The style
// element is kept so switching themes clears the old one without reloading the page.
let customThemeStyle = null;
async function applyCustomTheme(id) {
  customThemeStyle?.remove(); customThemeStyle = null;
  document.documentElement.style.cssText = "";          // clear a previous custom theme's values
  if (!id.startsWith("custom:")) return;
  let theme = null;
  try { theme = await (await fetch("/api/theme?id=" + encodeURIComponent(id))).json(); }
  catch (e) { return; }
  if (!theme || !theme.values) return;
  for (const [key, value] of Object.entries(theme.values)) document.documentElement.style.setProperty(key, value);
  if (theme.css) {
    customThemeStyle = document.createElement("style");
    customThemeStyle.textContent = `html[data-theme="${id}"] { ${theme.css} }`;
    document.head.appendChild(customThemeStyle);
  }
}
function applyTheme(name) {
  const theme = isThemeName(name) ? name : "apple-tv";
  const resolved = theme === "system"
    ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "apple-tv")
    : theme;
  if (resolved === "apple-tv") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.dataset.theme = resolved;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content",
    resolved === "light" ? "#f2f2f7" : "#171a21");
  if (theme.startsWith("custom:")) applyCustomTheme(theme);
}
applyTheme(localStorage.getItem("macenc.theme") || "apple-tv");
matchMedia("(prefers-color-scheme: light)").addEventListener?.("change", () => {
  if ((localStorage.getItem("macenc.theme") || "") === "system") applyTheme("system");
});
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const gb = b => b == null ? "–" : (b >= 1e12 ? (b/1e12).toFixed(2)+" TB" : (b/1e9).toFixed(1)+" GB");
const dur = s => s == null ? "–" : `${Math.floor(s/3600)}h ${String(Math.floor(s%3600/60)).padStart(2,"0")}m`;
let backlog = [], refreshTimer = null;

async function api(path, body) {
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json", "X-Macenc": "1"}, body: JSON.stringify(body)};
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && !path.includes("login")) { showAuth(); throw new Error("Please log in."); }
  if (!r.ok) { const err = new Error(data.error || r.statusText); err.data = data; throw err; }
  return data;
}
function toast(msg) { const t = $("toast"); t.textContent = msg; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => t.style.display = "none", 6000); }

// ---- auth ----
let setupMode = false;
async function start() {
  const s = await api("/api/session");
  if (s.logged_in) return showApp(s);
  setupMode = !s.account;
  showAuth(s);
}
function showAuth(s) {
  clearInterval(refreshTimer);
  $("app").classList.add("hidden"); $("auth").classList.remove("hidden");
  if (setupMode) {
    $("authTitle").textContent = "Create your macenc account";
    $("authText").textContent = s && !s.setup_allowed
      ? "The first account has to be created from your home network (not through the tunnel)."
      : "First visit: choose the username and password you'll use to log in. Password: at least 10 characters.";
    $("pass2").classList.remove("hidden"); $("authBtn").textContent = "Create account";
    $("pass").autocomplete = "new-password";
  } else {
    $("authTitle").textContent = "Log in"; $("authText").textContent = "Log in to the encoder dashboard.";
    $("pass2").classList.add("hidden"); $("authBtn").textContent = "Log in";
  }
  $("user").focus();
}
let capId = "";
async function newCaptcha() {
  try { const c = await api("/api/captcha"); capId = c.id; $("capImg").innerHTML = c.svg; $("capTxt").value = ""; $("capBox").classList.remove("hidden"); }
  catch (e) { $("authErr").textContent = e.message; }
}
$("capNew").onclick = newCaptcha;
async function submitAuth() {
  $("authErr").textContent = "";
  const username = $("user").value.trim(), password = $("pass").value;
  try {
    if (setupMode) {
      if (password !== $("pass2").value) throw new Error("The passwords don't match.");
      await api("/api/setup", {username, password});
    } else {
      const body = {username, password};
      if (capId) { body.captcha_id = capId; body.captcha = $("capTxt").value; }
      if (!$("code2fa").classList.contains("hidden")) body.code = $("code2fa").value;
      const r = await api("/api/login", body);
      capId = ""; $("capBox").classList.add("hidden");
      if (r.need_2fa) {
        $("code2fa").classList.remove("hidden"); $("code2fa").value = ""; $("code2fa").focus();
        $("authText").textContent = "Two-factor login: enter the code from your authenticator app.";
        return;
      }
    }
    $("pass").value = $("pass2").value = $("code2fa").value = ""; $("code2fa").classList.add("hidden");
    showApp();
  } catch (e) {
    $("authErr").textContent = e.message;
    capId = ""; $("capBox").classList.add("hidden");
    if (e.data?.need_captcha) newCaptcha();
    if (e.data?.need_2fa) { $("code2fa").value = ""; $("code2fa").focus(); }
  }
}
$("authBtn").onclick = submitAuth;
["user","pass","pass2","capTxt","code2fa"].forEach(id => $(id).addEventListener("keydown", e => { if (e.key === "Enter") submitAuth(); }));
// App menu under the icon: opens on click, closes on a choice, a click elsewhere or Esc
function appMenu(open) {
  $("appMenu").classList.toggle("hidden", !open); $("appBtn").setAttribute("aria-expanded", open ? "true" : "false");
  if (open) ($("appMenu").querySelector("button.on") || $("appMenu").querySelector("button")).focus();
}
$("appBtn").onclick = e => { e.stopPropagation(); appMenu($("appMenu").classList.contains("hidden")); };
$("appMenu").addEventListener("click", e => { if (e.target.closest("button")) appMenu(false); });
document.addEventListener("click", e => { if (!e.target.closest(".appmenu-wrap")) appMenu(false); });
document.addEventListener("keydown", e => {
  if ($("appMenu").classList.contains("hidden")) return;
  if (e.key === "Escape") { appMenu(false); $("appBtn").focus(); }
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {          // move between the menu's choices
    const items = [...$("appMenu").querySelectorAll("button")], i = items.indexOf(document.activeElement);
    items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus(); e.preventDefault();
  }
});
// ---- 1.35.0: top-bar status, menu icons, footer, cookie notice ----
// One line in the top bar: how many GPUs are encoding and how much is waiting
function headerStatus(d) {
  const chip = $("hStatus"); if (!chip) return;
  if (!d) { chip.className = "hstatus bad"; $("hStatusText").textContent = "Connection lost"; chip.title = "Retrying…"; return; }
  const workers = d.workers || [], busy = workers.filter(w => w.current && w.state !== "paused").length;
  const offline = workers.filter(w => w.state === "offline").length, waiting = (d.backlog_count || 0) + (d.queue || []).length;
  const parts = [busy ? `${busy} GPU${busy === 1 ? "" : "s"} encoding` : workers.some(w => w.state === "paused") ? "Paused"
                 : workers.length && workers.every(w => w.state === "stopped") ? "Stopped" : waiting ? "Not encoding" : "All caught up"];
  if (waiting) parts.push(`${waiting.toLocaleString()} waiting`);
  if (offline) parts.push(`${offline} offline`);
  chip.className = "hstatus " + (offline ? "warn" : busy ? "run" : "");
  $("hStatusText").textContent = parts.join(" · ");
  chip.title = "Dashboard · " + $("updated").textContent;
}
$("hStatus").onclick = () => showTab("dash");
// Buttons that do what another button does (the top-bar icons and footer links click the app menu's items)
document.addEventListener("click", e => {
  const b = e.target.closest("[data-click]"); if (!b) return;
  appMenu(false); $(b.dataset.click)?.click();
});
// Footer: version and "© year name" (public, so the login page has them too)
(async () => {
  try { const s = await (await fetch("/api/session")).json(); $("fVer").textContent = s.version ? "v" + s.version : ""; } catch (e) {}
  let who = "";
  try { who = (await (await fetch("/api/legal")).json()).operator || ""; } catch (e) {}
  $("fCopy").textContent = `© ${new Date().getFullYear()}${who ? " " + who : " macenc"}`;
})();
// Cookie notice: on the first visit, and again from "Cookie settings" in the footer
function cookieBar(open) {
  $("cookieBar").classList.toggle("hidden", !open);
  $("cookieChoices").classList.add("hidden"); $("cookieSave").classList.add("hidden"); $("cookieChoose").classList.remove("hidden");
  $("cookiePrefs").checked = window.cookieChoice?.prefs === true;
}
function chooseCookies(prefs) {
  saveCookieChoice(prefs); cookieBar(false);
  toast(prefs ? "Thanks. Your display choices will be remembered." : "Only the login cookie is used. Display choices are forgotten when you close the page.");
}
$("cookieAll").onclick = () => chooseCookies(true);
$("cookieEssential").onclick = () => chooseCookies(false);
$("cookieSave").onclick = () => chooseCookies($("cookiePrefs").checked);
$("cookieChoose").onclick = () => {
  $("cookieChoices").classList.remove("hidden"); $("cookieSave").classList.remove("hidden"); $("cookieChoose").classList.add("hidden"); };
$("cookieAgain").onclick = () => cookieBar(true);
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("cookieBar").classList.contains("hidden") && window.cookieChoice) cookieBar(false); });
if (!window.cookieChoice) cookieBar(true);
$("logout").onclick = async () => { await api("/api/logout", {}); setupMode = false; showAuth(); };

async function showApp(session) {
  // 1.66.0: how the dashboard opens (features/simple.py), known before anything shows, so it never flashes
  const view = (session || await api("/api/session").catch(() => ({}))).view;
  document.body.classList.toggle("simple-mode", view === "simple");
  document.body.classList.toggle("simple-loading", view === "simple" && !featureTabs.simple);
  $("auth").classList.add("hidden"); $("app").classList.remove("hidden");
  refresh(); loadBacklog(); loadPower();
  clearInterval(refreshTimer); refreshTimer = setInterval(refresh, 3000);
  loadHistory();
  loadFeatures();
  // first visit: open the Setup wizard by itself until it's finished (or the folders are already set)
  api("/api/settings").then(st => {
    if (!st.setup.wizard_done && !st.watch_folders.movies.length && !st.watch_folders.tv.length) showTab("wiz");
  }).catch(() => {});
  if (!window._slow) window._slow = setInterval(() => { loadBacklog(); loadPower(); loadHistory(); }, 60000);
}

// ---- dashboard ----
function meter(label, value, unit, pct, sub, warnAt = 75, critAt = 90) {
  const cls = pct >= critAt ? "crit" : pct >= warnAt ? "hot" : "";
  return `<div class="card"><h2>${label}</h2><div class="big">${value ?? "–"}<span class="muted" style="font-size:15px">${unit}</span></div>
    <div class="muted small">${sub || "&nbsp;"}</div><div class="bar ${cls}"><div style="width:${Math.min(100, pct || 0)}%"></div></div></div>`;
}
// what the codec badge on a worker card means, shown when you point at it
function codecTitle(w) {
  if (w.codec === "av1") return "Encodes to AV1: this card can, and AV1 is on in Settings → Encoding";
  if (w.av1 === true) return "This card can encode AV1, but AV1 is off in Settings → Encoding";
  if (w.av1 === false) return "Encodes to HEVC: this card can't encode AV1 (needs an RTX 40-series or newer)";
  return "Encodes to HEVC. Whether this card can do AV1 is tested when the worker next starts";
}
function workerUsing(gpu, workers) {
  const w = workers.find(w => w.name === gpu.worker);
  return w && w.current && w.state !== "stopped" ? `<span class="gpuuse">● encoding for "${esc(w.name)}"</span>` : "";
}
// "Solo Leveling - S02E05 - Title.mkv" → {title: "Solo Leveling", sub: "S02E05 · Title"};
// "Cinderella (2015).mkv" → {title: "Cinderella", sub: "2015"}
function niceTitle(fileName) {
  const name = (fileName || "").replace(/\.[a-z0-9]{2,4}$/i, "");
  const episode = name.match(/^(.*?) - (S\d+E\d+(?:-?E\d+)*) - (.*)$/i);
  if (episode) return {title: episode[1], sub: `${episode[2].toUpperCase()} · ${episode[3]}`};
  const movie = name.match(/^(.*?) \((\d{4})\)/);
  return movie ? {title: movie[1], sub: movie[2]} : {title: name, sub: ""};
}
const queueSource = source => ({changed: "changed file", you: "added by you", scan: "found by a scan", download: "new download", retry: "retry"}[source] || source);
const posterUrl = (query, size) => `/api/poster?${esc(query)}&${size === "fanart" ? "art=fanart" : "s=" + size}`;

// data-details="…": click it to open the details page (features/details.py); harmless without that feature
const detailsFor = file => file ? ` data-details="${esc("path=" + encodeURIComponent(file))}"` : "";

// one poster in a shelf; the title shows on a dark tile when there's no poster
function posterTile(fileName, poster, {rank, badge, sub, acts, file} = {}) {
  const t = niceTitle(fileName);
  return `<div class="tile" title="${esc(fileName)}">
    <div class="art"${detailsFor(file)}><div class="ph">${esc(t.title)}</div>
      ${poster ? `<img loading="lazy" alt="" src="${posterUrl(poster, "medium")}" data-onerror="remove">` : ""}
      ${rank ? `<span class="rank">${rank}</span>` : ""}${badge ? `<span class="saved">${esc(badge)}</span>` : ""}</div>
    <div class="t"${detailsFor(file)}>${esc(t.title)}</div><div class="s">${esc(sub || t.sub || "")}</div>
    ${acts ? `<div class="acts">${acts}</div>` : ""}</div>`;
}

// Change an element's HTML only when it's different: the page refreshes every 3 seconds, and rebuilding
// the same posters would make them blink, restart the banner's slow movement and drop the hover.
function setHtml(el, html) { if (el._html !== html) { el._html = html; el.innerHTML = html; } }

// the banners in "Encoding now": one per worker, kept between refreshes (only the parts that changed are redrawn)
function renderHeroes(workers) {
  const box = $("workers");
  if (!workers.length) { box.innerHTML = `<div class="card muted">No GPU workers set up yet: Settings → GPUs & machines.</div>`; return; }
  box.querySelector(":scope > .card")?.remove();
  const names = new Set(workers.map(w => w.name));
  box.querySelectorAll(":scope > [data-hero]").forEach(hero => names.has(hero.dataset.hero) || hero.remove());
  for (const w of workers) {
    let hero = [...box.children].find(el => el.dataset.hero === w.name);
    if (!hero) {
      hero = document.createElement("article"); hero.dataset.hero = w.name;
      hero.innerHTML = `<div class="hero-bg"></div><div class="hero-body"></div>`; box.append(hero);
    }
    const parts = heroParts(w);
    hero.className = "hero" + (parts.empty ? " empty" : "");
    setHtml(hero.querySelector(".hero-bg"), parts.background);
    setHtml(hero.querySelector(".hero-body"), parts.body);
  }
}

// one worker's banner: {background: fan art (or nothing), body: poster, title, progress, buttons, empty}
function heroParts(w) {
  const c = w.current, running = ["running", "idle", "offline"].includes(w.state);
  const codec = w.cpu ? `<span class="tag" title="Encodes music on the processor (no graphics card)">Music · CPU</span>`
    : `<span class="tag" title="${codecTitle(w)}">${w.codec === "av1" ? "AV1" : "HEVC"}</span>`;
  const eyebrow = `<div class="eyebrow">${c ? "Now encoding" : "Worker"} · ${esc(w.name)} · ${esc(w.card)}</div>`;
  const buttons = `<div class="btns">
      ${w.state === "stopped" ? `<button class="primary" data-w="${w.name}" data-a="start">▶ Start</button>` : ""}
      ${w.state === "paused" ? `<button class="primary" data-w="${w.name}" data-a="resume">▶ Resume</button>` : ""}
      ${running && c ? `<button data-w="${w.name}" data-a="pause">❚❚ Pause</button>` : ""}
      ${w.state !== "stopped" && !w.stop_after ? `<button data-w="${w.name}" data-a="stop-after">Stop after this file</button>` : ""}
      ${w.stop_after ? `<button data-w="${w.name}" data-a="cancel-stop-after">Keep going</button>` : ""}
      ${w.state !== "stopped" ? `<button class="danger" data-w="${w.name}" data-a="stop" data-confirm="Stop now? The current file's progress is thrown away and it restarts next time.">Stop now</button>` : ""}
    </div>`;
  const notes = (w.held ? `<div class="held">⏸ Paused automatically: ${esc(w.held)}.</div>` : "")
    + (w.stop_after ? `<div class="small" style="color:var(--warn)">Will stop after the current file.</div>` : "");
  if (!c) {
    const glyph = {offline: "⚠︎", idle: "✓", stopped: "■", paused: "❚❚"}[w.state] || "•";
    const text = w.state === "offline" ? `${esc(w.card)}: the machine isn't reachable. Retrying every 5 minutes.`
      : w.state === "idle" ? (w.cpu ? "No music waiting. Waiting for new music." : "Backlog finished. Waiting for new files.")
      : w.state === "stopped" ? (w.cpu ? "Stopped. Press Start to encode the music queue." : "Stopped. Press Start to encode the queue and backlog.") : "Not encoding.";
    return {empty: true, background: "", body: `<div class="hero-info">
      ${eyebrow}<div class="idle-glyph">${glyph}</div><h3>${esc({offline: "Offline", idle: "All caught up", stopped: "Stopped"}[w.state] || "Waiting")}</h3>
      <div class="subtitle">${text}</div><div class="meta">${codec}<span class="pill ${w.state}">${w.state}</span></div>${notes}${buttons}</div>`};
  }
  const t = niceTitle(c.name);
  const phase = {upload: "Copying the source to the other machine…", download: "Copying the finished encode back…",
                 check: "Comparing a sample of the new file with the original (quality check)…",
                 pictures: "Saving before/after pictures…"}[c.phase];
  const progress = phase ? `<div class="subtitle" style="margin-top:8px">${phase}</div><div class="bar"><div style="width:100%;opacity:.35"></div></div>` :
    `<div class="prog"><b>${c.percent ?? 0}%</b><span class="small">${c.speed ?? "–"}× · ${dur(c.eta)} left</span></div>
     <div class="bar"><div style="width:${c.percent || 0}%"></div></div>
     <div class="small" style="color:rgba(255,255,255,.6)">Started ${new Date(c.started * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}${c.size ? " · " + gb(c.size) + " written" : ""}</div>`;
  return {empty: false,
    background: c.poster ? `<img class="blurred" alt="" src="${posterUrl(c.poster, "large")}" data-onerror="remove">
      <img class="fan" alt="" src="${posterUrl(c.poster, "fanart")}" data-onerror="remove">` : "",
    body: `${c.poster ? `<img class="hero-poster"${detailsFor(c.file)} alt="" src="${posterUrl(c.poster, "large")}" data-onerror="remove">` : ""}
      <div class="hero-info">${eyebrow}<h3${detailsFor(c.file)}>${esc(t.title)}</h3>${t.sub ? `<div class="subtitle">${esc(t.sub)}</div>` : ""}
        <div class="meta"><span class="tag">${esc(c.res)}</span>${codec}<span class="pill ${w.state}">${w.state}</span></div>
        <div class="file">${esc(c.file)}</div>${progress}${notes}${buttons}</div>`};
}

async function refresh() {
  let d;
  try { d = await api("/api/status"); } catch (e) {
    $("updated").textContent = "connection lost – retrying"; headerStatus(null); return; }
  $("updated").textContent = "updated " + new Date().toLocaleTimeString();
  headerStatus(d);
  $("ver").textContent = d.version ? "v" + d.version : "";
  const cl = d.cleanup || {};
  const clHtml = [
    cl.held && `<div class="err"><b>Clean-up held back:</b> ${esc(cl.held)}</div>`,
    cl.offline?.length && `<div class="err">Watch folder missing or empty (drive not mounted?): ${cl.offline.map(esc).join(", ")}</div>`,
    cl.deleted?.length && `<div><b>Deleted outside macenc: ${cl.deleted.length} file${cl.deleted.length === 1 ? "" : "s"}</b>
      <span class="muted small">(at the last full rescan; removed from the queue, Radarr/Sonarr and Plex asked to rescan. If they're monitored, Radarr/Sonarr may download them again.)</span>
      <details><summary class="small">Show files</summary><div class="small muted">${cl.deleted.map(esc).join("<br>")}</div></details></div>`,
    cl.moved && `<div class="small muted">${cl.moved} file(s) were moved to another folder; macenc followed them there.</div>`,
    cl.replaced && `<div class="small muted">${cl.replaced} file(s) were replaced under a new name (e.g. a Radarr upgrade); their old entries were removed.</div>`,
  ].filter(Boolean).join("");
  $("cleanCard").classList.toggle("hidden", !clHtml); $("cleanCard").innerHTML = clHtml ? `<h2>Library changes</h2>${clHtml}` : "";
  const steps = d.setup || [];
  $("setupCard").classList.toggle("hidden", steps.every(s => s.done));
  $("setupSteps").innerHTML = steps.map(s => `<div class="row" style="padding:4px 0"><span class="${s.done ? "chk-ok" : ""}">${s.done ? "✓" : "○"} ${esc(s.step)}</span>
    ${s.done ? "" : `<button data-goto="${esc(s.where)}">Settings → ${esc(s.where)}</button>`}</div>`).join("");
  const s = d.system, mem = s.memory;
  $("sysCards").innerHTML =
    meter("CPU", s.cpu, "%", s.cpu, `${s.cpus} threads`) +
    meter("RAM", (mem.used/1e9).toFixed(1), " GB", 100*mem.used/mem.total, `of ${(mem.total/1e9).toFixed(0)} GB`) +
    meter("CPU temperature", s.cpu_temp, "°C", s.cpu_temp, "hottest CPU sensor", 75, 88) +
    (s.disks || []).map(k => meter("Free on " + esc(k.path), (k.free/1e9).toFixed(0), " GB",
        100 * (1 - k.free/k.total), `of ${gb(k.total)}`, 85, 95)).join("");

  $("gpuCards").innerHTML = s.gpus.map(g => `<div class="card">
      <div class="row"><h2>${esc(g.name)}</h2><span class="muted small">${esc(g.where)}</span></div>
      <div class="row"><div class="big">${g.temp ?? "–"}<span class="muted" style="font-size:15px">°C</span></div>${workerUsing(g, d.workers)}</div>
      <div class="small muted">GPU ${g.util ?? "–"}% · encoder ${g.encoder ?? "–"}% · ${g.power ?? "–"} W · fan ${g.fan ?? "–"}%</div>
      <div class="bar ${g.temp >= 86 ? "crit" : g.temp >= 78 ? "hot" : ""}"><div style="width:${Math.max(g.util || 0, g.encoder || 0)}%"></div></div>
      <div class="small muted" style="margin-top:6px">VRAM ${g.mem_used != null ? (g.mem_used/1024).toFixed(1) : "–"} / ${g.mem_total != null ? (g.mem_total/1024).toFixed(0) : "–"} GB</div>
    </div>`).join("") || `<div class="card muted">No GPU information.</div>`;

  renderHeroes(d.workers);

  const t = d.summary;
  $("totals").innerHTML =
    `<div class="card"><h2>Space saved</h2><div class="big">${gb(t.before - t.after)}</div><div class="muted small">${gb(t.before)} → ${gb(t.after)}</div></div>
     <div class="card"><h2>Finished</h2><div class="big">${t.done}</div><div class="muted small">${t.skipped} skipped</div></div>
     <div class="card"><h2>Left in backlog</h2><div class="big">${d.backlog_count}</div><div class="muted small">of ${t.total} files</div></div>
     <div class="card"><h2>Queued</h2><div class="big">${d.queue.length}</div><div class="muted small">new downloads & picks</div></div>`;

  // movies and TV on their tab, music on its own (1.46.0)
  const vq = d.queue.filter(q => !isMusic(q.file)), mq = d.queue.filter(q => isMusic(q.file));
  $("qCount").textContent = vq.length ? `(${vq.length})` : "";
  setHtml($("queue"), vq.slice(0, 60).map((q, i) => posterTile(q.name, q.poster, {
      rank: i + 1, file: q.file, sub: [niceTitle(q.name).sub, queueSource(q.source)].filter(Boolean).join(" · "),
      acts: `${i ? `<button data-top="${q.id}">To top</button>` : ""}<button class="danger" data-rm="${q.id}">Remove</button>`,
    })).join("") + (vq.length > 60 ? `<div class="tile"><div class="art"><div class="ph">+${vq.length - 60} more</div></div></div>` : "")
    || `<div class="empty">Empty. New downloads land here automatically.</div>`);
  $("mqCount").textContent = mq.length ? `(${mq.length})` : "";
  // grouped by artist and album (1.47.0): thousands of queued songs are a few hundred albums
  setHtml($("musicQueue"), byAlbum(mq).slice(0, 150).map(g => `<tr><td class="name" colspan="2"><details><summary><b>${esc(g.artist)}</b> · ${esc(g.album)}
      <span class="muted small">${g.items.length} song${g.items.length === 1 ? "" : "s"}</span></summary>
      ${g.items.map(q => `<div class="row small" style="padding:3px 0">${esc(q.name)}<span class="btns" style="margin:0"><button data-top="${q.id}">To top</button><button class="danger" data-rm="${q.id}">Remove</button></span></div>`).join("")}
      </details></td></tr>`).join("")
    + (byAlbum(mq).length > 150 ? `<tr><td colspan="2" class="muted">${byAlbum(mq).length - 150} more albums</td></tr>` : "")
    || `<tr><td colspan="2" class="muted">No music queued. New songs in the music folders land here.</td></tr>`);
  setHtml($("musicRecent"), (t.recent_music || []).map(r => `<tr><td class="name">${esc(r.name)}<div class="muted small">${esc(r.file.replace(/\/[^/]+$/, ""))}</div></td>
      <td class="num">${mb(r.before)} → ${mb(r.after)}</td><td class="num">−${Math.round(100 * (1 - r.after / r.before))}%</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted">No music finished yet.</td></tr>`);
  const cpuW = d.workers.find(w => w.cpu);
  $("musicWho").textContent = cpuW ? `Encoded by the CPU music worker (${cpuW.state}). The GPUs keep to movies and TV.`
    : "Encoded on this PC's processor by a GPU worker of this PC, between videos. Settings → GPUs & machines → CPU worker for music gives music a worker of its own.";
  dashCounts.vq = vq.length; dashCounts.mq = mq.length; showDashCounts();

  setHtml($("recent"), t.recent.map(r => posterTile(r.name, r.poster, {
      badge: `−${Math.round(100 * (1 - r.after / r.before))}%`, file: r.file, sub: `${gb(r.before)} → ${gb(r.after)}`,
    })).join("") || `<div class="empty">Nothing finished yet.</div>`);

  const log = $("log"), atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  log.textContent = d.log.join("\n"); if (atBottom) log.scrollTop = log.scrollHeight;
  settingsTick(d);
  document.dispatchEvent(new CustomEvent("macenc:status", {detail: d}));       // for features (simple.js)
}

async function loadBacklog() {
  try { backlog = (await api("/api/backlog")).items; renderBacklog(); } catch (e) {}
}
function renderBacklog() {
  const q = $("search").value.trim().toLowerCase();
  const video = backlog.filter(b => !isMusic(b.file));
  const rows = video.filter(b => !q || b.file.toLowerCase().includes(q));
  $("bCount").textContent = `(${video.length})`;
  renderMusicBacklog(); dashCounts.vb = video.length; showDashCounts();
  $("backlog").innerHTML = rows.slice(0, 400).map(b => `<tr>
      <td class="name"><span${detailsFor(b.file)}>${esc(b.name)}</span>${b.claimed ? '<span class="tag">in progress</span>' : ""}<div class="muted small">${esc(b.file.replace(/\/[^/]+$/, ""))}</div></td>
      <td>${esc(b.res)}</td><td>${b.hdr === "SDR" ? '<span class="muted">SDR</span>' : esc(b.hdr)}</td>
      <td class="num">${gb(b.size)}</td><td class="num">${b.bitrate ? (b.bitrate/1000).toFixed(1) + " Mb/s" : "–"}</td>
      <td class="num">${b.claimed ? "" : `<button data-add="${esc(b.file)}">Encode next</button>`}</td></tr>`).join("")
    + (rows.length > 400 ? `<tr><td colspan="6" class="muted">${rows.length - 400} more – search to narrow down.</td></tr>` : "")
    || `<tr><td colspan="6" class="muted">Nothing matches.</td></tr>`;
}
$("search").addEventListener("input", renderBacklog);

// ---- dashboard tabs (1.46.0) ----
// the same music extensions as macenc_core.py MUSIC_EXT
const MUSIC_RE = /\.(flac|wav|aiff?|alac|m4a|mp3|opus|ogg|mka)$/i;
function isMusic(file) { return MUSIC_RE.test(file || ""); }
function mb(bytes) { return bytes >= 1e9 ? gb(bytes) : (bytes / 1e6).toFixed(bytes >= 1e8 ? 0 : 1) + " MB"; }
const dashCounts = {vq: 0, mq: 0, vb: 0, mb: 0};
function showDashCounts() {
  const v = dashCounts.vq + dashCounts.vb, m = dashCounts.mq + dashCounts.mb;
  $("dtVideoN").textContent = v ? String(v) : ""; $("dtMusicN").textContent = m ? String(m) : "";
}
// Artist and album of a music file from its folders: …/Artist/Album/[CD 01/]song (1.47.0)
function albumOf(file) {
  const parts = file.split("/").slice(0, -1);
  if (parts.length && /^(cd|disc|disk|digital media|media|vinyl|side)[\s._-]*\d+$/i.test(parts[parts.length - 1])) parts.pop();
  return {album: parts[parts.length - 1] || "", artist: parts[parts.length - 2] || ""};
}
function byAlbum(items) {
  const groups = new Map();
  for (const item of items) {
    const where = albumOf(item.file), key = where.artist + "\u0000" + where.album;
    if (!groups.has(key)) groups.set(key, {...where, items: []});
    groups.get(key).items.push(item);
  }
  return [...groups.values()];
}
function renderMusicBacklog() {
  const q = $("musicSearch").value.trim().toLowerCase();
  const music = backlog.filter(b => isMusic(b.file));
  const groups = byAlbum(music.filter(b => !q || b.file.toLowerCase().includes(q)));
  dashCounts.mb = music.length;
  $("mbCount").textContent = `(${music.length} songs)`;
  $("musicBacklog").innerHTML = groups.slice(0, 200).map(g => `<tr><td class="name" colspan="4"><details>
      <summary><b>${esc(g.artist)}</b> · ${esc(g.album)} <span class="muted small">${g.items.length} song${g.items.length === 1 ? "" : "s"} · ${mb(g.items.reduce((n, b) => n + b.size, 0))}</span></summary>
      ${g.items.map(b => `<div class="row small" style="padding:3px 0"><span>${esc(b.name)}${b.claimed ? ' <span class="tag">in progress</span>' : ""}</span>
        <span>${mb(b.size)} ${b.claimed ? "" : `<button data-add="${esc(b.file)}">Encode next</button>`}</span></div>`).join("")}
      </details></td></tr>`).join("")
    + (groups.length > 200 ? `<tr><td colspan="4" class="muted">${groups.length - 200} more albums – search to narrow down.</td></tr>` : "")
    || `<tr><td colspan="4" class="muted">${music.length ? "Nothing matches." : "No music waiting."}</td></tr>`;
}
$("musicSearch").addEventListener("input", renderMusicBacklog);
let dashTab = localStorage.getItem("macenc.dashTab") || "overview";
function showDashTab(which) {
  if (!document.querySelector(`[data-dtab-btn="${which}"]`)) which = "overview";
  dashTab = which; localStorage.setItem("macenc.dashTab", which);
  document.querySelectorAll("[data-dtab-btn]").forEach(b => { const on = b.dataset.dtabBtn === which;
    b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
  document.querySelectorAll("#dash > [data-dtab]").forEach(el => el.classList.toggle("dhide", el.dataset.dtab !== which));
  scrollChoiceIntoView($("dashTabs"));
  if (which === "log") { const log = $("log"); log.scrollTop = log.scrollHeight; }
}
$("dashTabs").addEventListener("click", e => { const b = e.target.closest("[data-dtab-btn]"); if (b) showDashTab(b.dataset.dtabBtn); });
showDashTab(dashTab);

document.addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  try {
    if (b.dataset.a) {
      if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
      b.disabled = true; toast("Working…");
      toast((await api("/api/worker", {worker: b.dataset.w, action: b.dataset.a})).message);
    } else if (b.dataset.add) {
      b.disabled = true;
      toast((await api("/api/queue/add", {file: b.dataset.add})).message); loadBacklog();
    } else if (b.dataset.rm) {
      b.disabled = true;
      toast((await api("/api/queue/remove", {id: +b.dataset.rm})).message);
    } else if (b.dataset.top) {
      b.disabled = true;
      toast((await api("/api/queue/top", {id: +b.dataset.top})).message);
    } else return;
    refresh();
  } catch (err) { toast(err.message); b.disabled = false; }
});

// ---- tabs ----
function showTab(which) {
  if (which === "dash" && document.body.classList.contains("simple-mode") && featureTabs.simple) which = "simple";
  showFeatureTab(which);
  $("dash").classList.toggle("hidden", which !== "dash"); $("settings").classList.toggle("hidden", which !== "set");
  $("aiTab").classList.toggle("hidden", which !== "ai");
  $("movTab").classList.toggle("hidden", which !== "mov"); $("tabMov").classList.toggle("on", which === "mov");
  if (which === "mov") loadMovies();
  $("tvTab").classList.toggle("hidden", which !== "tv"); $("tabTv").classList.toggle("on", which === "tv");
  if (which === "tv") loadShows();
  $("reqTab").classList.toggle("hidden", which !== "req"); $("tabReq").classList.toggle("on", which === "req");
  if (which === "req") loadReq();
  if (which === "tv" || which === "mov") document.body.appendChild($("mvDel"));
  $("wizTab").classList.toggle("hidden", which !== "wiz"); $("tabWiz").classList.toggle("on", which === "wiz");
  if (which === "wiz") wizOpen();
  $("aboutTab").classList.toggle("hidden", which !== "about"); $("tabAbout").classList.toggle("on", which === "about");
  if (which === "about") loadAbout();
  $("tabDash").classList.toggle("on", which === "dash"); $("tabSet").classList.toggle("on", which === "set");
  $("tabAi").classList.toggle("on", which === "ai");
  $("appBtn").classList.toggle("on", ["set", "req", "wiz", "about"].includes(which));   // a menu page is open
  document.querySelectorAll("[data-hicon]").forEach(b => b.classList.toggle("on", b.dataset.hicon === which));
  syncPhoneBar(which);
  if (which === "set") loadSettings();
  if (which === "ai") $("aiQ").focus();
}
// ---- phone bar (1.70.1): on phones the tab row and the app menu become a bar along the bottom edge ----
function syncPhoneBar(which) {
  const buttons = [...document.querySelectorAll("[data-phone-tab]")], name = which === "simple" ? "dash" : which;
  buttons.forEach(b => b.classList.toggle("on", b.dataset.phoneTab === name));
  $("phoneMoreBtn").classList.toggle("on", !buttons.some(b => b.dataset.phoneTab === name));
}
function phoneMore(open) {
  if (open) {          // built from the real buttons each time, so new feature tabs show up by themselves
    const inBar = ["tabDash", "tabMov", "tabTv"], simple = document.body.classList.contains("simple-mode");
    const pages = simple ? [] : [...document.querySelectorAll("nav.tabs button")].filter(b => !inBar.includes(b.id)
      && !["simple", "music"].includes(b.dataset.featureTab));
    const extra = [$("smToggle"), ...document.querySelectorAll("#appMenu button")].filter(Boolean);
    $("phoneMoreSheet").replaceChildren(...[pages, extra].filter(group => group.length).map(group => {
      const box = document.createElement("div"); box.className = "pm-group";
      for (const real of group) {
        const button = document.createElement("button"); button.type = "button";
        const icon = real.querySelector(".mi")?.textContent || "", hint = real.querySelector("small")?.textContent || "";
        button.textContent = real.textContent.replace(icon, "").replace(hint, "").trim();
        button.classList.toggle("on", real.classList.contains("on")); button.classList.toggle("signout", real.id === "logout");
        button.onclick = () => { phoneMore(false); real.click(); };
        box.append(button);
      }
      return box;
    }));
  }
  $("phoneMore").classList.toggle("hidden", !open); $("phoneMoreBtn").setAttribute("aria-expanded", open ? "true" : "false");
  if (open) $("phoneMoreSheet").querySelector("button").focus({preventScroll: true});
}
$("phoneMoreBtn").onclick = () => phoneMore($("phoneMore").classList.contains("hidden"));
$("phoneMore").onclick = e => { if (e.target === $("phoneMore")) phoneMore(false); };
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !$("phoneMore").classList.contains("hidden")) { phoneMore(false); $("phoneMoreBtn").focus(); }
});
document.querySelectorAll("[data-phone-tab]").forEach(b => b.onclick = () => { phoneMore(false); showTab(b.dataset.phoneTab); scrollTo(0, 0); });
// A row of choices that scrolls sideways: bring the chosen one into view (without moving the page itself)
function scrollChoiceIntoView(row) {
  const on = row.querySelector("button.on"); if (!on || row.scrollWidth <= row.clientWidth) return;
  row.scrollLeft += on.getBoundingClientRect().left - row.getBoundingClientRect().left - (row.clientWidth - on.offsetWidth) / 2;
}
$("tabAi").onclick = () => showTab("ai");
$("tabMov").onclick = () => showTab("mov");

// ---- features (1.25.0): what the files in features/ add, connected by themselves ----
// Each feature's page parts are web/features/<name>.html (one <main>), .js and .css. Its script registers its tab
// with macenc.tab("<name>", {open() {...}, close() {...}}). Its settings card is drawn from its fields (see
// macenc_features.py); Save sends {<section>: {...}} to /api/settings like every other card.
const featureTabs = {}, TAB_BUTTONS = {dash: "tabDash", mov: "tabMov", tv: "tabTv", set: "tabSet", ai: "tabAi", req: "tabReq", wiz: "tabWiz", about: "tabAbout"};
const macenc = {tab: (name, hooks) => { featureTabs[name] = hooks || {}; }};
let featureList = [], featuresLoaded = false, openFeature = null;
async function loadFeatures() {
  if (featuresLoaded) return;
  featuresLoaded = true;
  let answer;
  try { answer = await api("/api/features"); } catch (e) { featuresLoaded = false; return; }
  featureList = answer.features || [];
  // ?v=<version>: a new address for the feature files with every release, so no browser or proxy cache
  // hands out an old copy (Cloudflare kept music.js for hours and the Music page broke, 1.46.2)
  const v = "?v=" + encodeURIComponent(answer.version || Date.now());
  for (const f of featureList) {
    try {
      if (f.files.css) document.head.insertAdjacentHTML("beforeend", `<link rel="stylesheet" href="/features/${f.name}.css${v}">`);
      if (f.tab && f.files.html) {
        const holder = document.createElement("div");
        holder.innerHTML = await (await fetch(`/features/${f.name}.html${v}`)).text();
        const page = holder.querySelector("main") || holder;
        page.dataset.feature = f.name; page.classList.add("hidden");
        $("aboutTab").after(page);
        if (!f.tab.hidden) {           // hidden: a page with no tab button, opened from elsewhere (like the details page)
          const button = document.createElement("button");
          button.textContent = f.tab.label || f.title; button.dataset.featureTab = f.name;
          button.onclick = () => showTab(f.name);
          // "after": a page name (dash, mov, tv…), a button id (tabTv), or another feature's tab
          const after = $(TAB_BUTTONS[f.tab.after] || f.tab.after) || document.querySelector(`[data-feature-tab="${f.tab.after}"]`);
          if (after) after.after(button); else document.querySelector("nav.tabs").appendChild(button);
        }
      }
      if (f.files.js) await new Promise((done, failed) => {
        const script = document.createElement("script"); script.src = `/features/${f.name}.js${v}`;
        script.onload = done; script.onerror = failed; document.body.appendChild(script);
      });
    } catch (e) { toast(`Feature "${f.title}" didn't load: ${e.message || e}`); }
  }
  document.querySelector('[data-phone-tab="music"]').classList.toggle("hidden", !featureTabs.music);
  document.body.classList.remove("simple-loading");
  if (!featureTabs.simple) document.body.classList.remove("simple-mode");      // that feature is missing: full dashboard
  renderFeatureSettings();
  if (settings) fillFeatureSettings(settings);
}
function showFeatureTab(which) {
  document.querySelectorAll("main[data-feature]").forEach(m => m.classList.toggle("hidden", m.dataset.feature !== which));
  document.querySelectorAll("button[data-feature-tab]").forEach(b => b.classList.toggle("on", b.dataset.featureTab === which));
  if (openFeature && openFeature !== which) featureTabs[openFeature]?.close?.();
  openFeature = featureTabs[which] ? which : null;
  if (openFeature) featureTabs[which].open?.();
}
const featureFieldId = (f, field) => `ff-${f.name}-${field.key}`;
function featureFieldHtml(f, field) {
  const id = featureFieldId(f, field), help = field.help ? `<div class="help">${esc(field.help)}</div>` : "";
  const placeholder = field.placeholder ? ` placeholder="${esc(field.placeholder)}"` : "";
  if (field.type === "bool" && field.switch) return `<div class="sw-row"><div class="sw-text"><b>${esc(field.label)}</b><span id="${id}-state"></span></div>
    <button type="button" class="sw" role="switch" aria-checked="false" id="${id}" data-feature-switch="${esc(f.name)}" data-key="${esc(field.key)}"
      aria-label="${esc(field.label)}">Off</button></div>${help}`;
  if (field.type === "bool") return `<label class="check"><input type="checkbox" id="${id}"> ${esc(field.label)}</label>${help}`;
  if (field.type === "select") return `<label>${esc(field.label)}<select id="${id}">${(field.options || []).map(o => {
    const [value, text] = Array.isArray(o) ? o : [o, o]; return `<option value="${esc(value)}">${esc(text)}</option>`; }).join("")}</select></label>${help}`;
  if (field.type === "secret") return `<label>${esc(field.label)} <span class="muted small" id="${id}-set"></span><input type="password" id="${id}" autocomplete="off"></label>${help}`;
  if (field.type === "int") return `<label>${esc(field.label)}<input type="number" id="${id}"${field.min != null ? ` min="${field.min}"` : ""}${field.max != null ? ` max="${field.max}"` : ""}></label>${help}`;
  return `<label>${esc(field.label)}<input type="text" id="${id}"${placeholder}${field.type === "folder" ? " data-browse" : ""}></label>${help}`;
}
function renderFeatureSettings() {
  document.querySelectorAll("[data-feature-card]").forEach(c => c.remove());
  for (const f of featureList.filter(f => f.section && (f.fields.length || f.custom_card))) {
    // A field with "card" goes on a card of its own (e.g. Music's Lidarr fields on Integrations, 1.45.0);
    // the rest make up the feature's main card. Each card's Save saves the whole feature.
    const groups = [{title: f.title, page: f.settings_page, main: true, fields: f.fields.filter(field => !field.card)}];
    for (const field of f.fields.filter(field => field.card)) {
      let group = groups.find(g => g.title === field.card);
      if (!group) groups.push(group = {title: field.card, page: field.page || f.settings_page, fields: []});
      group.fields.push(field);
    }
    for (const group of groups.filter(g => g.fields.length || (g.main && f.custom_card))) {
      const card = document.createElement("div");
      card.className = "card set"; card.dataset.featureCard = f.name;
      card.innerHTML = `<h2>${esc(group.title)}</h2>${group.main && f.description ? `<div class="help">${esc(f.description)}</div>` : ""}
        ${group.fields.filter(field => field.switch).map(field => featureFieldHtml(f, field)).join("")}
        <div class="sw-dim">${group.fields.filter(field => !field.switch).map(field => featureFieldHtml(f, field)).join("")}
        <div><button class="primary" data-feature-save="${esc(f.name)}">Save</button></div></div>`;
      $("setCards").appendChild(card);
      if (f.name === "themes" && group.main) themeBuilder(card);   // the "create your own theme" form under the picker
      if (f.name === "api_access" && group.main) apiTokens(card);  // the token list (1.48.0)
      const page = SECTIONS.find(s => s[0] === group.page) || SECTIONS.find(s => s[0] === "integrations");
      if (!page[3].includes(group.title)) page[3].push(group.title);
    }
  }
  addBrowseButtons($("setCards"));
  showSection(localStorage.getItem("macenc.section") || "library");
}
// ---- API tokens (1.48.0, features/api_access.py) ----
// One token per app, made here: "macenc-" + 32 letters and digits, shown once (with Show and Copy),
// then only as macenc-****…ab12, because the server keeps just a fingerprint of it. Each has an expiry
// date and a Delete button.
function apiTokens(card) {
  card.querySelector("[data-feature-save]")?.parentElement.remove();
  const box = document.createElement("div");
  box.innerHTML = `
    <div class="scroll"><table><thead><tr><th>App</th><th>Token</th><th>Made</th><th>Expires</th><th>Last used</th><th></th></tr></thead>
      <tbody data-tok-list><tr><td colspan="6" class="muted">Loading…</td></tr></tbody></table></div>
    <h3 style="margin:14px 0 6px">New token</h3>
    <div class="row gap-s" style="flex-wrap:wrap;align-items:end">
      <label style="flex:1 1 200px">App it's for<input type="text" data-tok-name maxlength="60" placeholder="Home Assistant, Uptime Kuma, Homepage…"></label>
      <label>Expires<select data-tok-exp><option value="never">Never</option><option value="30">In 30 days</option>
        <option value="90">In 90 days</option><option value="365">In a year</option><option value="date">On a date…</option></select></label>
      <label class="hidden" data-tok-date-wrap>Date<input type="date" data-tok-date></label>
      <button type="button" class="primary" data-tok-make>Generate token</button>
    </div>
    <div data-tok-new></div>
    <details style="margin-top:12px"><summary class="small">How to use it in Uptime Kuma, Home Assistant and Homepage</summary>
      <div class="help" data-tok-howto></div></details>`;
  card.appendChild(box);
  const q = sel => box.querySelector(sel);
  const when = t => t ? new Date(t * 1000).toLocaleDateString() : "–";
  const ago = t => !t ? "never" : (Date.now() / 1000 - t < 120 ? "just now" : new Date(t * 1000).toLocaleString([], {dateStyle: "medium", timeStyle: "short"}));
  const origin = location.origin;
  q("[data-tok-howto]").innerHTML = `
    <p><b>Uptime Kuma</b>: add a monitor of type <i>HTTP(s) - Json Query</i> (or plain <i>HTTP(s)</i>) for
      <code>${esc(origin)}/api/v1/status</code>, and under <i>Headers</i> put
      <code>{"Authorization": "Bearer macenc-…"}</code>. For a simple up/down check the Health check address below needs no token.</p>
    <p><b>Home Assistant</b>, in configuration.yaml:</p>
    <pre class="small" style="white-space:pre-wrap">rest:
  - resource: ${esc(origin)}/api/v1/status
    headers:
      Authorization: "Bearer macenc-…"
    scan_interval: 60
    sensor:
      - name: macenc queue
        value_template: "{{ value_json.queue }}"
      - name: macenc space saved
        value_template: "{{ (value_json.saved_bytes / 1e9) | round(1) }}"
        unit_of_measurement: GB</pre>
    <p><b>Homepage</b> (services.yaml): a <i>customapi</i> widget with <code>url: ${esc(origin)}/api/v1/status</code> and
      <code>headers: {Authorization: "Bearer macenc-…"}</code>; show for example <code>queue</code> and <code>encoded</code>.</p>
    <p>If an app runs on this PC or your home network, it can use this PC's own address (http://…:${esc(location.port || "8095")}) instead.
      Read-only: a token can't change anything.</p>`;
  q("[data-tok-exp]").onchange = () => q("[data-tok-date-wrap]").classList.toggle("hidden", q("[data-tok-exp]").value !== "date");
  async function load() {
    let data;
    try { data = await api("/api/api-tokens"); } catch (e) { q("[data-tok-list]").innerHTML = `<tr><td colspan="6" class="err">${esc(e.message)}</td></tr>`; return; }
    q("[data-tok-list]").innerHTML = data.tokens.map(t => `<tr>
        <td class="name">${esc(t.name)}</td><td><code style="white-space:nowrap">${esc(t.masked)}</code></td><td>${when(t.created)}</td>
        <td>${t.expired ? `<span style="color:var(--bad)">expired ${when(t.expires)}</span>` : t.expires ? when(t.expires) : "never"}</td>
        <td>${ago(t.last_used)}</td>
        <td class="num"><button class="danger" data-tok-del="${esc(t.id)}" data-tok-label="${esc(t.name)}">Delete</button></td></tr>`).join("")
      || `<tr><td colspan="6" class="muted">No tokens yet. Make one per app below.</td></tr>`;
  }
  box.addEventListener("click", async e => {
    const del = e.target.closest("[data-tok-del]");
    if (del) {
      if (!confirm(`Delete the token "${del.dataset.tokLabel}"? The app using it can't read macenc any more.`)) return;
      try { toast((await api("/api/api-tokens/delete", {id: del.dataset.tokDel})).message); } catch (err) { toast(err.message); }
      return load();
    }
    if (e.target.closest("[data-tok-make]")) {
      const exp = q("[data-tok-exp]").value;
      try {
        const r = await api("/api/api-tokens/create", {name: q("[data-tok-name]").value, expires: exp === "date" ? q("[data-tok-date]").value : exp});
        q("[data-tok-name]").value = "";
        q("[data-tok-new]").innerHTML = `<div class="card" style="margin-top:10px;border:1px solid var(--accent)">
          <b>Your new token</b> <span class="muted small">Copy it now: it is shown only this once.</span>
          <div class="row gap-s" style="margin-top:6px"><input type="password" readonly data-tok-value value="${esc(r.token)}" style="flex:1;font-family:monospace">
          <button type="button" data-tok-show>Show</button><button type="button" class="primary" data-tok-copy>Copy</button>
          <button type="button" data-tok-done>Done</button></div></div>`;
        toast(r.message);
        load();
      } catch (err) { toast(err.message); }
      return;
    }
    if (e.target.closest("[data-tok-show]")) {
      const input = q("[data-tok-value]"), show = input.type === "password";
      input.type = show ? "text" : "password"; e.target.textContent = show ? "Hide" : "Show";
    }
    if (e.target.closest("[data-tok-copy]")) {
      const value = q("[data-tok-value]").value;
      try { await navigator.clipboard.writeText(value); toast("Copied."); }
      catch (err) { const input = q("[data-tok-value]"); input.type = "text"; input.select(); document.execCommand("copy"); input.type = "password"; toast("Copied."); }
    }
    if (e.target.closest("[data-tok-done]")) q("[data-tok-new]").innerHTML = "";
  });
  load();
}
// ---- create your own theme (1.37.0) ----
// The Themes card gets a form: type the colours (or upload a .json theme file), preview it on the
// page itself, then save it. Saved themes are checked and stored by features/themes.py in the data
// folder and appear in the picker above as "<name> (my theme)".
const THEME_KEYS = ["--bg", "--panel", "--panel2", "--line", "--solid", "--text", "--muted",
                    "--accent", "--good", "--warn", "--bad", "--radius", "--glass", "--shadow"];
const THEME_PLACEHOLDERS = {"--bg": "#101014", "--panel": "rgba(255,255,255,.07)", "--panel2": "rgba(255,255,255,.12)",
  "--line": "rgba(255,255,255,.14)", "--solid": "#16161c", "--text": "#ffffff", "--muted": "#8f8f96",
  "--accent": "#00a8e0", "--good": "#2fd46f", "--warn": "#ff9f0a", "--bad": "#ff4a3c",
  "--radius": "12px", "--glass": "blur(16px)", "--shadow": "0 10px 30px rgba(0,0,0,.5)"};
function themeBuilder(card) {
  if (card.querySelector(".tb")) return;
  const box = document.createElement("div");
  box.className = "tb";
  box.innerHTML = `<h3 style="margin:14px 0 4px;font-size:13px">Create your own theme</h3>
    <div class="help">Fill in the colours and shapes you want (only what you type is changed), give it an
    id and a name, then Save. You can also upload a theme you made elsewhere: a small JSON file with
    "id", "name", "values" (the settings below) and an optional "css". Uploading with an id that
    already exists replaces that theme.</div>
    <div class="tb-grid">${THEME_KEYS.map(k =>
      `<label>${esc(k)}<input type="text" data-tb="${esc(k)}" placeholder="${esc(THEME_PLACEHOLDERS[k])}"></label>`).join("")}</div>
    <div class="two" style="margin-top:8px">
      <label>Id (file name)<input type="text" data-tb-id placeholder="my-look"></label>
      <label>Name (shown in the picker)<input type="text" data-tb-name placeholder="My look"></label>
    </div>
    <label>Extra CSS rules (optional — applied to the whole page, e.g. font-family: monospace;)
      <input type="text" data-tb-css placeholder="font-family: monospace;"></label>
    <div class="row gap-s wrap" style="margin-top:8px">
      <button type="button" data-tb-preview>Preview</button>
      <button type="button" class="primary" data-tb-save>Save theme</button>
      <button type="button" data-tb-clear>Back to the saved theme</button>
      <label class="check" style="margin-left:auto">Upload a theme file<input type="file" accept=".json,application/json" data-tb-file style="display:none"></label>
    </div>
    <div class="err" data-tb-msg></div>`;
  card.appendChild(box);
  const read = () => {
    const values = {};
    box.querySelectorAll("[data-tb]").forEach(i => { if (i.value.trim()) values[i.dataset.tb] = i.value.trim(); });
    return {id: box.querySelector("[data-tb-id]").value.trim().toLowerCase(),
            name: box.querySelector("[data-tb-name]").value.trim(),
            values, css: box.querySelector("[data-tb-css]").value.trim()};
  };
  const say = (text, bad) => { const m = box.querySelector("[data-tb-msg]"); m.textContent = text || ""; m.style.color = bad ? "var(--bad)" : "var(--muted)"; };
  box.querySelector("[data-tb-preview]").onclick = () => {
    const theme = read();
    if (!Object.keys(theme.values).length) { say("Type at least one value first.", true); return; }
    document.documentElement.dataset.theme = "custom-preview";
    document.documentElement.style.cssText = "";
    for (const [k, v] of Object.entries(theme.values)) document.documentElement.style.setProperty(k, v);
    say("Previewing — this is how the page looks. Save to keep it, or \"Back to the saved theme\".");
  };
  box.querySelector("[data-tb-clear]").onclick = () => {
    document.documentElement.style.cssText = "";
    applyTheme(localStorage.getItem("macenc.theme") || "apple-tv");
    say("Back to your saved theme.");
  };
  box.querySelector("[data-tb-save]").onclick = async e => {
    const theme = read();
    try { await busy(e.target, async () => {
      const r = await api("/api/themes/save", theme);
      fillThemePicker(r.options); toast(r.message);
      // keep the picker in step and apply the new theme right away
      const f = featureList.find(f => f.name === "themes");
      const select = f && $(featureFieldId(f, f.fields[0]));
      if (select) { select.value = "custom:" + r.id; }
      localStorage.setItem("macenc.theme", "custom:" + r.id); applyTheme("custom:" + r.id);
      say("Saved as \"" + r.name + "\" — it is in the Theme list above.");
    }); } catch (err) { say(err.message, true); }
  };
  box.querySelector("[data-tb-file]").onchange = async e => {
    const file = e.target.files[0]; if (!file) return;
    try {
      if (file.size > 20000) throw new Error("That file is too big (a theme is small text).");
      const theme = JSON.parse(await file.text());
      if (!theme || typeof theme !== "object" || Array.isArray(theme)) throw new Error("The file is not a theme (it must be a JSON object).");
      // put it in the form so it can be checked and changed before saving
      box.querySelector("[data-tb-id]").value = theme.id || "";
      box.querySelector("[data-tb-name]").value = theme.name || "";
      box.querySelector("[data-tb-css]").value = theme.css || "";
      box.querySelectorAll("[data-tb]").forEach(i => { i.value = (theme.values || {})[i.dataset.tb] || ""; });
      say("Loaded \"" + (theme.name || file.name) + "\" into the form — check it, then Save.");
    } catch (err) { say(err.message || "Couldn't read that file.", true); }
    e.target.value = "";
  };
}
// Rebuild the Theme picker's choices (after an upload) without reloading the page
function fillThemePicker(options) {
  const f = featureList.find(f => f.name === "themes");
  const field = f && f.fields[0]; if (!field) return;
  f.fields[0] = {...field, options};
  const box = $(featureFieldId(f, field)), keep = box?.value;
  if (box) box.innerHTML = options.map(o => {
    const [value, text] = Array.isArray(o) ? o : [o, o];
    return `<option value="${esc(value)}"${value === keep ? " selected" : ""}>${esc(text)}</option>`; }).join("");
}

function fillFeatureSettings(s) {
  for (const f of featureList.filter(f => f.section)) {
    const values = s[f.section] || {};
    for (const field of f.fields) {
      const box = $(featureFieldId(f, field)); if (!box) continue;
      if (field.type === "bool" && field.switch) setSwitch(f, field, !!values[field.key]);
      else if (field.type === "bool") box.checked = !!values[field.key];
      else if (field.type === "secret") { box.value = ""; $(box.id + "-set").textContent = values[field.key + "_set"] ? "(saved, leave empty to keep)" : ""; }
      else box.value = values[field.key] ?? "";
    }
  }
}
document.addEventListener("click", e => {
  const b = e.target.closest("button[data-feature-save]"); if (!b) return;
  const f = featureList.find(f => f.name === b.dataset.featureSave);
  const values = Object.fromEntries(f.fields.map(field => {
    const box = $(featureFieldId(f, field));
    return [field.key, field.switch ? box.getAttribute("aria-checked") === "true" : field.type === "bool" ? box.checked : box.value]; }));
  if (f.name === "themes") { localStorage.setItem("macenc.theme", values.theme); applyTheme(values.theme); }
  busy(b, async () => { const m = (await api("/api/settings", {[f.section]: values})).message; loadSettings(); return m; });
});
// A big On/Off switch: shows its state (field.on / field.off say what that means) and dims the card's other settings when off
function setSwitch(f, field, on) {
  const b = $(featureFieldId(f, field)); if (!b) return;
  b.setAttribute("aria-checked", on ? "true" : "false"); b.textContent = on ? "On" : "Off";
  $(b.id + "-state").textContent = (on ? field.on : field.off) || "";
  b.closest(".card").classList.toggle("sw-off", !on);
}
// Flipping a switch saves only that one setting, right away (other unsaved boxes in the card are left alone)
document.addEventListener("click", async e => {
  const b = e.target.closest("button[data-feature-switch]"); if (!b) return;
  const f = featureList.find(f => f.name === b.dataset.featureSwitch), field = f.fields.find(x => x.key === b.dataset.key);
  const on = b.getAttribute("aria-checked") !== "true";
  b.disabled = true; setSwitch(f, field, on);
  try { await api("/api/settings", {[f.section]: {[field.key]: on}}); toast(`${f.title}: ${on ? "on" : "off"}`); }
  catch (err) { setSwitch(f, field, !on); toast(err.message || String(err)); }
  finally { b.disabled = false; }
});

// ---- small helpers shared by tabs (posters, times) ----
// A small poster from /api/poster (query like "id=12" or "tv=1&id=34"), or nothing
const thumb = (query, cls = "") => query ? `<img class="thumb ${cls}" loading="lazy" alt="" src="/api/poster?${query}&s=small" data-onerror="remove">` : "";
// "4 min", "1h 05m"
const shortDur = s => s == null ? "–" : s < 3600 ? Math.max(1, Math.round(s / 60)) + " min" : dur(s);
function clockTime(t) {
  if (!t) return "–";
  const when = new Date(t * 1000), today = new Date();
  const time = when.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
  const days = Math.round((new Date(when).setHours(0,0,0,0) - new Date(today).setHours(0,0,0,0)) / 86400000);
  if (days === 0) return "today " + time;
  if (days === 1) return "tomorrow " + time;
  if (days === -1) return "yesterday " + time;
  return when.toLocaleDateString([], {weekday: "short", day: "numeric", month: "short"}) + " " + time;
}
// check.py / encode.sh reasons in plain English
function skipReason(text) {
  const t = String(text || "");
  if (/^dolby vision/i.test(t)) return "Dolby Vision: macenc leaves these alone (Plex plays them as they are).";
  if (/^saving <(\d+)%/.test(t)) return "Encoding would save less than " + t.match(/<(\d+)%/)[1] + "%, so the original was kept.";
  if (/^already small/i.test(t)) return "Already small " + t.replace(/^already small\s*/i, "") + ": no need to encode.";
  return t ? t[0].toUpperCase() + t.slice(1) : "";
}
function fromNow(t) {
  const seconds = t - Date.now() / 1000;
  if (Math.abs(seconds) < 90) return "now";
  const text = Math.abs(seconds) >= 172800 ? Math.round(Math.abs(seconds) / 86400) + " days" : shortDur(Math.abs(seconds));
  return seconds > 0 ? "in " + text : text + " ago";
}
$("tabTv").onclick = () => showTab("tv");
$("tabReq").onclick = () => showTab("req");
$("tabWiz").onclick = () => showTab("wiz");

// ---- setup wizard (1.23.0) ----
// Pages are the .wz-page blocks; "Next" saves the page it leaves. Everything except folders and a GPU is optional.
const WZ_PAGES = [...document.querySelectorAll(".wz-page")].map(p => p.dataset.page);
let wzAt = 0, wzSettings = null, wzGuides = null, wzMachines = null;
async function wizOpen() {
  try {
    [wzSettings, wzGuides] = await Promise.all([api("/api/settings"), api("/api/guides")]);
  } catch (e) { return toast(e.message); }
  const st = wzSettings;
  $("wzMovies").innerHTML = ""; $("wzTv").innerHTML = "";
  (st.watch_folders.movies.length ? st.watch_folders.movies : [""]).forEach(f => folderRow("wzMovies", f));
  (st.watch_folders.tv.length ? st.watch_folders.tv : [""]).forEach(f => folderRow("wzTv", f));
  $("wzTemp").value = st.paths.temp; $("wzBackup").value = st.backup.folder;
  $("wzRUrl").value = st.arr.radarr.url; $("wzSUrl").value = st.arr.sonarr.url; $("wzBzUrl").value = st.bazarr.url;
  $("wzRKey").placeholder = st.arr.radarr.api_key_set ? "(saved)" : ""; $("wzSKey").placeholder = st.arr.sonarr.api_key_set ? "(saved)" : "";
  $("wzBzKey").placeholder = st.bazarr.api_key_set ? "(saved)" : "";
  $("wzPlexTxt").textContent = st.plex.token_set ? "Plex: signed in." : "Plex: lets macenc rescan just the changed folder after each encode.";
  $("wzAppsDir").value = $("wzAppsDir").value || wzGuides.apps_folder;
  $("wzApps").innerHTML = wzGuides.apps.map(a => `<div class="wz-app" id="wzApp-${esc(a.id)}">
      <label class="check"><input type="checkbox" data-wzapp="${esc(a.id)}"> <b>${esc(a.name)}</b> <span class="muted">· ${esc(a.kind)}</span></label>
      <div>${esc(a.what)}</div><div class="muted" style="margin-top:4px">${esc(a.why)}</div>
      <details style="margin-top:6px"><summary>After it starts</summary><ol>${a.after.map(t => `<li>${esc(t)}</li>`).join("")}</ol>
        <a href="${esc(a.link)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(a.name)}'s own guide</a></details></div>`).join("");
  const sel = $("wzAiPreset");
  if (sel.options.length === 1) Object.entries(st.ai_presets).forEach(([k]) => sel.add(new Option(k, k)));
  sel.value = st.ai.enabled ? (Object.entries(st.ai_presets).find(([, v]) => v.url === st.ai.url)?.[0] || "") : "";
  $("wzAiUrl").value = st.ai.url; $("wzAiModel").value = st.ai.model; wzAiShow();
  $("wzPm").value = localStorage.getItem("macenc.pm") || "apt"; $("wzDocker").textContent = wzGuides.docker[$("wzPm").value];
  addBrowseButtons($("wizTab"));
  wzShow();
}
function wzShow() {
  document.querySelectorAll(".wz-page").forEach((p, i) => p.classList.toggle("on", i === wzAt));
  $("wzSteps").innerHTML = WZ_PAGES.map((n, i) => `<span class="${i === wzAt ? "on" : i < wzAt ? "done" : ""}">${i < wzAt ? "✓ " : ""}${esc(n)}</span>`).join("");
  $("wzStepTxt").textContent = `Step ${wzAt + 1} of ${WZ_PAGES.length}`;
  $("wzBack").disabled = wzAt === 0;
  $("wzNext").textContent = wzAt === WZ_PAGES.length - 1 ? "Finish" : "Next";
  const page = WZ_PAGES[wzAt];
  if (page === "Welcome") wzRequirements();
  if (page === "GPUs") wzGpus();
  window.scrollTo(0, 0);
}
async function wzRequirements() {
  try {
    const d = await api("/api/requirements"), MK = {ok: "✓", missing: "✗", warn: "!", optional: "·", off: "–", info: "i"};
    const need = d.items.filter(i => i.group === "Required on this PC" || i.group === "NVIDIA GPU");
    const bad = need.filter(i => i.state === "missing").length;
    $("wzReq").innerHTML = `<b>This PC:</b> ${bad ? `<span style="color:var(--bad)">${bad} required item(s) missing: see the Requirements tab.</span>` : "everything required is installed."}
      <div style="margin-top:6px">${need.map(i => `<div><span class="mk-inline ${i.state}">${MK[i.state]}</span> ${esc(i.name)} <span class="muted">${esc(i.found)}</span></div>`).join("")}</div>`;
  } catch (e) { $("wzReq").textContent = ""; }
}
async function wzGpus() {
  try {
    const mi = await api("/api/machines"), here = mi.machines.find(m => m.type === "local") || mi.machines[0];
    const gpus = await api("/api/machines/detect", {machine: here.id});
    $("wzGpus").innerHTML = gpus.gpus.length ? gpus.gpus.map(g => `<label class="wz-gpu"><input type="checkbox" data-gpu="${esc(here.id)}|${esc(g.uuid)}" ${g.worker ? "checked" : ""}>
        <span><b>${esc(g.name)}</b> <span class="muted small">${Math.round(g.memory_mib / 1024)} GB${g.worker ? " · worker " + esc(g.worker) : ""}</span></span></label>`).join("")
      : `<div class="muted">No NVIDIA GPU found on this PC. Check the driver (Requirements tab), or add a GPU on another PC in Settings → GPUs & machines.</div>`;
    machInfo = mi;   // the GPU tick handler (data-gpu) uses this
  } catch (e) { toast(e.message); }
}
async function wzSave(page) {
  const st = wzSettings;
  if (page === "Folders") {
    const movies = folders("wzMovies"), tv = folders("wzTv");
    if (!movies.length && !tv.length) throw new Error("Add at least one movie or TV folder.");
    await api("/api/settings", {watch_folders: {movies, tv}});
    await api("/api/settings", {paths: {temp: $("wzTemp").value}});
    await api("/api/settings", {backup: {enabled: true, folder: $("wzBackup").value, time: st.backup.time, keep: st.backup.keep}});
  }
  if (page === "Your apps") {
    await api("/api/settings", {arr: {config_dir: st.arr.config_dir, radarr: {url: $("wzRUrl").value, api_key: $("wzRKey").value},
                                      sonarr: {url: $("wzSUrl").value, api_key: $("wzSKey").value}}});
    if ($("wzBzKey").value) await api("/api/settings", {bazarr: {enabled: true, url: $("wzBzUrl").value, api_key: $("wzBzKey").value}});
  }
  if (page === "AI helper" && $("wzAiPreset").value) {
    await api("/api/settings", {ai: {enabled: true, url: $("wzAiUrl").value, model: $("wzAiModel").value, api_key: $("wzAiKey").value,
                                     key_file: st.ai.key_file, searxng: st.ai.searxng, no_thinking: st.ai.no_thinking}});
  }
}
$("wzNext").onclick = () => busy($("wzNext"), async () => {
  await wzSave(WZ_PAGES[wzAt]);
  wzSettings = await api("/api/settings");
  if (wzAt === WZ_PAGES.length - 1) {
    await api("/api/setup/wizard", {done: true}); showTab("dash"); return "Setup finished. Have fun!";
  }
  wzAt++; wzShow(); return "Saved.";
});
$("wzBack").onclick = () => { if (wzAt > 0) { wzAt--; wzShow(); } };
$("wzLater").onclick = () => busy($("wzLater"), async () => { await api("/api/setup/wizard", {done: true}); showTab("dash");
  return "OK. Open it again any time from the Setup tab."; });
$("setupWizBtn").onclick = () => showTab("wiz");
$("reqWiz").onclick = () => { wzAt = WZ_PAGES.indexOf("Install apps"); showTab("wiz"); };
// apps to install → Docker file
const wzChosen = () => [...document.querySelectorAll("[data-wzapp]:checked")].map(c => c.dataset.wzapp);
$("wzApps").addEventListener("change", e => {
  const c = e.target.closest("[data-wzapp]"); if (c) $("wzApp-" + c.dataset.wzapp).classList.toggle("on", c.checked);
});
const wzYamlBody = () => ({apps: wzChosen(), apps_folder: $("wzAppsDir").value, downloads: $("wzDl").value});
$("wzShow").onclick = () => busy($("wzShow"), async () => {
  $("wzYaml").value = (await api("/api/guides/compose", wzYamlBody())).yaml;
  $("wzYaml").classList.remove("hidden"); $("wzYamlBtns").classList.remove("hidden");
  return "Here it is. Copy it, or save it into a folder.";
});
$("wzCopy").onclick = async () => {
  try { await navigator.clipboard.writeText($("wzYaml").value); toast("Copied."); }
  catch (e) { $("wzYaml").select(); toast("Press Ctrl+C to copy."); }
};
$("wzSave").onclick = () => busy($("wzSave"), async () => (await api("/api/guides/save", {...wzYamlBody(), folder: $("wzSaveDir").value})).message);
$("wzPm").onchange = () => { $("wzDocker").textContent = wzGuides.docker[$("wzPm").value]; };
// Plex sign-in, the same way as in Settings
$("wzPlex").onclick = () => busy($("wzPlex"), async () => {
  const win = window.open("about:blank", "plexauth", "width=600,height=720");
  const pin = await api("/api/plex/pin", {});
  if (win) win.location = pin.auth_url; else window.open(pin.auth_url, "_blank");
  for (let i = 0; i < 150; i++) {
    await new Promise(r => setTimeout(r, 2000));
    if ((await api("/api/plex/pin/check", {id: pin.id, code: pin.code})).done) {
      try { win && win.close(); } catch (e) {}
      const r = await api("/api/plex/servers", {});
      $("wzPlexServers").innerHTML = r.servers.map(sv => `<div class="small"><b>${esc(sv.name)}</b> ${sv.urls.slice(0, 3).map(u =>
        `<button data-plexuse="${esc(sv.name)}" data-url="${esc(u)}">${esc(u.length > 45 ? u.slice(0, 45) + "…" : u)}</button>`).join(" ")}</div>`).join("");
      $("wzPlexTxt").textContent = "Signed in. Pick your server's address below (the first ones are on your home network).";
      return "Signed in to Plex.";
    }
  }
  throw new Error("Plex sign-in timed out. Try again.");
});
// AI helper page
function wzAiShow() {
  const p = wzSettings?.ai_presets[$("wzAiPreset").value];
  $("wzAiFields").classList.toggle("hidden", !p); $("wzAiHelp").classList.toggle("hidden", !p);
  if (!p) return;
  $("wzAiHelp").innerHTML = p.key
    ? `Paid per use: get an API key at <a href="${esc(p.link)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(new URL(p.link).hostname)}</a> and add a little credit. A question usually costs well under a cent.`
    : `Free, runs on your hardware: install it from <a href="${esc(p.link)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(new URL(p.link).hostname)}</a>.`;
}
$("wzAiPreset").onchange = () => { const p = wzSettings.ai_presets[$("wzAiPreset").value]; if (p) { $("wzAiUrl").value = p.url; $("wzAiModel").value = ""; } wzAiShow(); };
$("wzAiFind").onclick = () => busy($("wzAiFind"), async () => {
  const r = await api("/api/ai/models", {url: $("wzAiUrl").value, api_key: $("wzAiKey").value});
  $("wzAiModels").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
  if (r.models.length && !r.models.includes($("wzAiModel").value)) $("wzAiModel").value = r.models[0];
  return r.message;
});
// finish page
$("wzScan").onclick = () => busy($("wzScan"), async () => (await api("/api/scan/full", {})).message);
$("wzStart").onclick = () => busy($("wzStart"), async () => {
  const mi = await api("/api/machines");
  if (!mi.workers.length) throw new Error("No GPU is ticked yet (step GPUs).");
  for (const w of mi.workers) await api("/api/worker", {worker: w.id, action: "start"});
  refresh(); return `Started ${mi.workers.length} GPU worker(s).`;
});

// ---- requirements ----
let reqItems = [];
async function loadReq() {
  try {
    $("reqList").innerHTML = `<div class="card muted">Checking this PC…</div>`;
    const d = await api("/api/requirements");
    reqItems = d.items; $("reqOs").textContent = d.os.name || "Linux";
    const fam = (d.os.id + " " + d.os.like).toLowerCase();
    if (!localStorage.getItem("macenc.pm")) $("reqPm").value = /fedora|rhel|centos/.test(fam) ? "dnf" : /arch/.test(fam) ? "pacman" : "apt";
    else $("reqPm").value = localStorage.getItem("macenc.pm");
    renderReq();
  } catch (e) { toast(e.message); }
}
function renderReq() {
  const pm = $("reqPm").value, MK = {ok: "✓", missing: "✗", warn: "!", optional: "·", off: "–", info: "i"};
  const groups = [...new Set(reqItems.map(i => i.group))];
  $("reqList").innerHTML = groups.map(g => `<section class="card"><h2>${esc(g)}</h2>${reqItems.filter(i => i.group === g).map(i => {
    const cmd = i.install[pm] || i.install.all || "";
    const showCmd = cmd && i.state !== "ok";
    // an on/off switch (Bazarr), and why/how to install it when it isn't there
    const tg = i.toggle ? `<label class="check small" style="margin-top:6px"><input type="checkbox" id="reqToggle-${esc(i.toggle.setting)}" data-req-toggle="${esc(i.toggle.setting)}"
        ${i.toggle.on ? "checked" : ""} ${!i.toggle.on && !i.toggle.can_turn_on ? "disabled" : ""}> ${i.toggle.on ? "On" : "Off"}${!i.toggle.on && !i.toggle.can_turn_on ? " (install and connect it first)" : ""}</label>` : "";
    const advice = i.advice ? `<div class="small" style="margin-top:6px">${esc(i.advice)}</div>` : "";
    const steps = (i.steps || []).length ? `<div class="small" style="margin-top:6px"><b>How to install it:</b><ol class="req-steps">${i.steps.map(t =>
        `<li>${t.startsWith("docker ") ? `<code>${esc(t)}</code>` : esc(t)}</li>`).join("")}</ol>${i.link ? `<a href="${esc(i.link)}" target="_blank" rel="noopener" style="color:var(--accent)">Bazarr's own guide</a>` : ""}</div>` : "";
    return `<div class="req"><span class="mk ${i.state}">${MK[i.state]}</span>
      <div><b>${esc(i.name)}</b><div class="small muted">${esc(i.why)}</div>
        ${showCmd ? `<div class="small" style="margin-top:4px">Install: <code>${esc(cmd)}</code></div>` : ""}${advice}${steps}${tg}</div>
      <div class="small muted" style="text-align:right;max-width:330px">${esc(i.found)}</div></div>`;
  }).join("")}</section>`).join("");
}
$("reqList").addEventListener("change", async e => {
  const box = e.target.closest("[data-req-toggle]"); if (!box) return;
  try { toast((await api("/api/requirements/toggle", {setting: box.dataset.reqToggle, on: box.checked})).message); }
  catch (err) { toast(err.message); }
  loadReq();
});
$("reqPm").onchange = () => { localStorage.setItem("macenc.pm", $("reqPm").value); renderReq(); };
$("reqRe").onclick = loadReq;

// ---- movies ----
let movies = [], mvPage = 0, mvPrefs = {thumbnails: true, thumb_size: "medium", per_page: 50}, mvRadarr = "";
const THUMB_W = {small: 120, medium: 180, large: 260};
const STATUS_TXT = {encoded: "Encoded", encoding: "Encoding now", waiting: "Waiting to encode", queued: "In queue",
                    fine: "Already small", skipped: "Skipped", missing: "No file"};
async function loadMovies(force) {
  try {
    const s = await api("/api/settings");
    mvPrefs = s.library; mvRadarr = (s.arr.radarr.url || "").replace(/\/\/(127\.0\.0\.1|localhost)(?=[:/]|$)/, "//" + location.hostname);
    $("mvPer").value = mvPrefs.per_page; $("mvThumbs").checked = mvPrefs.thumbnails; $("mvSize").value = mvPrefs.thumb_size;
    if (force) await api("/api/movies/refresh", {});
    $("mvCount").textContent = "Loading from Radarr…";
    const d = await api("/api/movies");
    movies = d.items;
    $("mvErr").classList.toggle("hidden", !d.error); $("mvErr").textContent = d.error || "";
    renderMovies();
  } catch (e) { toast(e.message); }
}
function mvFiltered() {
  const q = $("mvQ").value.trim().toLowerCase(), st = $("mvStatus").value, res = $("mvRes").value;
  let list = movies.filter(m => (!st || m.status === st) && (!res || m.res === res) &&
    (!q || [m.title, m.year, m.studio, m.collection, ...m.genres].join(" ").toLowerCase().includes(q)));
  const rating = m => m.ratings.imdb || m.ratings.tmdb || 0;
  const by = {title: (a, b) => a.sort.localeCompare(b.sort), added: (a, b) => b.added.localeCompare(a.added),
              size: (a, b) => b.size - a.size, year: (a, b) => (b.year || 0) - (a.year || 0),
              rating: (a, b) => rating(b) - rating(a),
              saved: (a, b) => (+b.detail || 0) * (b.status === "encoded") - (+a.detail || 0) * (a.status === "encoded")}[$("mvSort").value];
  return list.sort(by);
}
function renderMovies() {
  const list = mvFiltered(), per = +mvPrefs.per_page, pages = Math.max(1, Math.ceil(list.length / per));
  mvPage = Math.min(mvPage, pages - 1);
  const shown = list.slice(mvPage * per, mvPage * per + per);
  const tw = THUMB_W[mvPrefs.thumb_size] || 180;
  $("mvGrid").style.setProperty("--thumb", tw + "px");
  $("mvGrid").style.setProperty("--mvw", (mvPrefs.thumbnails ? tw + 300 : 360) + "px");
  $("mvCount").textContent = `${list.length} of ${movies.length} movies · ${gb(list.reduce((a, m) => a + m.size, 0))}`;
  $("mvGrid").innerHTML = shown.map(m => {
    const r = m.ratings, rate = [r.imdb && `IMDb ${r.imdb}`, r.tmdb && `TMDb ${r.tmdb}`, r.rottenTomatoes && `RT ${Math.round(r.rottenTomatoes)}%`,
      r.metacritic && `MC ${Math.round(r.metacritic)}`].filter(Boolean).join(" · ");
    const hrs = m.runtime ? `${Math.floor(m.runtime / 60)}h ${String(m.runtime % 60).padStart(2, "0")}m` : "";
    const st = m.status === "encoded" ? `Encoded · saved ${gb(+m.detail)}` : m.status === "skipped" ? `Skipped: ${m.detail}` : STATUS_TXT[m.status];
    const file = m.file ? [m.res, m.codec, m.hdr, m.audio, m.audio_tracks > 1 ? `${m.audio_tracks} audio` : "", m.subs ? `${m.subs} subs` : "", gb(m.size)].filter(Boolean).join(" · ") : "";
    return `<div class="mv">
      ${mvPrefs.thumbnails ? `<div class="pic" data-details="movie=${m.id}">${m.has_poster ? `<img loading="lazy" alt="" src="/api/poster?id=${m.id}&s=${mvPrefs.thumb_size}">` : ""}</div>` : ""}
      <div class="info">
        <h3 data-details="movie=${m.id}">${esc(m.title)} <span class="muted">${esc(m.year)}</span></h3>
        <div class="small muted">${[hrs, m.cert, m.genres.join(", ")].filter(Boolean).map(esc).join(" · ")}</div>
        ${rate ? `<div class="small">${esc(rate)}</div>` : ""}
        <div><span class="tag st-${m.status}">${esc(st)}</span>${m.quality ? `<span class="tag">${esc(m.quality)}</span>` : ""}${m.monitored ? "" : `<span class="tag" title="Radarr won't look for upgrades">Unmonitored</span>`}</div>
        ${file ? `<div class="small muted">${esc(file)}</div>` : ""}
        ${m.collection || m.studio ? `<div class="small muted">${esc([m.studio, m.collection].filter(Boolean).join(" · "))}</div>` : ""}
        <div class="ov" title="Click to show all">${esc(m.overview)}</div>
        <div class="acts">
          ${["waiting", "fine"].includes(m.status) ? `<button data-mvenc="${m.id}">Encode next</button>` : ""}
          ${m.file ? `<button data-mvplex="${m.id}">Rescan in Plex</button>` : ""}
          ${m.trailer ? `<a target="_blank" rel="noopener noreferrer" href="https://www.youtube.com/watch?v=${encodeURIComponent(m.trailer)}">Trailer</a>` : ""}
          ${m.imdb ? `<a target="_blank" rel="noopener noreferrer" href="https://www.imdb.com/title/${encodeURIComponent(m.imdb)}/">IMDb</a>` : ""}
          ${mvRadarr && m.tmdb ? `<a target="_blank" rel="noopener noreferrer" href="${esc(mvRadarr)}/movie/${m.tmdb}">Radarr</a>` : ""}
          <button class="danger" data-mvdel="${m.id}">Delete</button>
        </div>
      </div></div>`;
  }).join("") || `<div class="muted">No movies match.</div>`;
  $("mvPager").innerHTML = pages > 1 ? `<button data-mvpg="${mvPage - 1}" ${mvPage ? "" : "disabled"}>‹ Prev</button>
    <span class="muted small">Page ${mvPage + 1} of ${pages}</span>
    <button data-mvpg="${mvPage + 1}" ${mvPage < pages - 1 ? "" : "disabled"}>Next ›</button>` : "";
}
["mvQ", "mvStatus", "mvRes", "mvSort"].forEach(id => $(id).addEventListener(id === "mvQ" ? "input" : "change", () => { mvPage = 0; renderMovies(); }));
async function saveMvPrefs() {
  mvPrefs = {thumbnails: $("mvThumbs").checked, thumb_size: $("mvSize").value, per_page: +$("mvPer").value};
  mvPage = 0; renderMovies();
  try { await api("/api/settings", {library: mvPrefs}); } catch (e) { toast(e.message); }
}
["mvPer", "mvThumbs", "mvSize"].forEach(id => $(id).addEventListener("change", saveMvPrefs));
$("mvReload").onclick = () => loadMovies(true);
let mvDelId = null, mvDelKind = "movie";
$("mvDelTxt").addEventListener("input", () => $("mvDelYes").disabled = $("mvDelTxt").value.trim() !== "DELETE");
$("mvDelNo").onclick = () => $("mvDel").close();
$("mvDelYes").onclick = async () => {
  $("mvDelYes").disabled = true;
  try {
    const r = await api(mvDelKind === "show" ? "/api/shows/delete" : "/api/movies/delete", {id: mvDelId, exclude: $("mvDelEx").checked, confirm: "DELETE"});
    $("mvDel").close(); toast(r.message);
    if (mvDelKind === "show") { shows = shows.filter(s => s.id !== mvDelId); renderShows(); }
    else { movies = movies.filter(m => m.id !== mvDelId); renderMovies(); }
  } catch (e) { toast(e.message); $("mvDelYes").disabled = false; }
};
$("mvGrid").addEventListener("click", async e => {
  const t = e.target;
  if (t.classList.contains("ov")) return t.classList.toggle("open");
  const pg = t.closest("[data-mvpg]");
  const b = t.closest("button"); if (!b) return;
  const m = movies.find(x => x.id === +(b.dataset.mvenc || b.dataset.mvplex || b.dataset.mvdel));
  try {
    if (b.dataset.mvenc) { toast((await api("/api/queue/add", {file: m.file})).message); m.status = "queued"; renderMovies(); }
    if (b.dataset.mvplex) toast((await api("/api/movies/plex", {id: m.id})).message);
    if (b.dataset.mvdel) {
      mvDelId = m.id; mvDelKind = "movie"; $("mvDelApp").textContent = "Radarr"; $("mvDelName").textContent = `${m.title} (${m.year})`;
      $("mvDelPath").textContent = m.file ? m.file.replace(/\/[^/]*$/, "") : "(no file)"; $("mvDelSize").textContent = gb(m.size);
      $("mvDelTxt").value = ""; $("mvDelYes").disabled = true; $("mvDelEx").checked = true; $("mvDel").showModal();
    }
  } catch (err) { toast(err.message); }
});
// ---- tv shows ----
let shows = [], tvPage = 0, mvSonarr = "";
async function loadShows(force) {
  try {
    const s = await api("/api/settings");
    mvPrefs = s.library; mvSonarr = (s.arr.sonarr.url || "").replace(/\/\/(127\.0\.0\.1|localhost)(?=[:/]|$)/, "//" + location.hostname);
    $("tvPer").value = mvPrefs.per_page; $("tvThumbs").checked = mvPrefs.thumbnails; $("tvSize").value = mvPrefs.thumb_size;
    if (force) await api("/api/shows/refresh", {});
    $("tvCount").textContent = "Loading from Sonarr…";
    const d = await api("/api/shows");
    shows = d.items;
    $("tvErr").classList.toggle("hidden", !d.error); $("tvErr").textContent = d.error || "";
    renderShows();
  } catch (e) { toast(e.message); }
}
function renderShows() {
  const q = $("tvQ").value.trim().toLowerCase(), st = $("tvStatus").value, air = $("tvAir").value;
  const list = shows.filter(s => (!st || s.status === st) && (!air || s.show_status === air) &&
    (!q || [s.title, s.year, s.network, ...s.genres].join(" ").toLowerCase().includes(q)))
    .sort({title: (a, b) => a.sort.localeCompare(b.sort), added: (a, b) => b.added.localeCompare(a.added),
           size: (a, b) => b.size - a.size, year: (a, b) => (b.year || 0) - (a.year || 0), rating: (a, b) => b.rating - a.rating,
           waiting: (a, b) => b.enc.waiting - a.enc.waiting, saved: (a, b) => b.enc.saved - a.enc.saved}[$("tvSort").value]);
  const per = +mvPrefs.per_page, pages = Math.max(1, Math.ceil(list.length / per));
  tvPage = Math.min(tvPage, pages - 1);
  const tw = THUMB_W[mvPrefs.thumb_size] || 180;
  $("tvGrid").style.setProperty("--thumb", tw + "px");
  $("tvGrid").style.setProperty("--mvw", (mvPrefs.thumbnails ? tw + 300 : 360) + "px");
  $("tvCount").textContent = `${list.length} of ${shows.length} shows · ${list.reduce((a, s) => a + s.files, 0)} episodes · ${gb(list.reduce((a, s) => a + s.size, 0))}`;
  $("tvGrid").innerHTML = list.slice(tvPage * per, tvPage * per + per).map(s => {
    const e = s.enc;
    const prog = [e.encoding && `${e.encoding} encoding now`, e.queued && `${e.queued} queued`, e.waiting && `${e.waiting} waiting`,
                  e.encoded && `${e.encoded} encoded (saved ${gb(e.saved)})`, e.skipped && `${e.skipped} skipped`].filter(Boolean).join(" · ");
    const label = {encoding: "Encoding now", queued: "In queue", waiting: "Episodes waiting", encoded: "Encoded", fine: "Nothing to encode", missing: "No files"}[s.status];
    const years = s.first ? (s.show_status === "continuing" ? `${s.first}–` : s.last && s.last !== s.first ? `${s.first}–${s.last}` : s.first) : s.year;
    return `<div class="mv">
      ${mvPrefs.thumbnails ? `<div class="pic" data-details="show=${s.id}">${s.has_poster ? `<img loading="lazy" alt="" src="/api/poster?tv=1&id=${s.id}&s=${mvPrefs.thumb_size}">` : ""}</div>` : ""}
      <div class="info">
        <h3 data-details="show=${s.id}">${esc(s.title)} <span class="muted">${esc(years)}</span></h3>
        <div class="small muted">${[s.network, s.cert, s.runtime && `${s.runtime} min episodes`, s.genres.join(", ")].filter(Boolean).map(esc).join(" · ")}</div>
        ${s.rating ? `<div class="small">Rating ${s.rating} <span class="muted">(${s.votes.toLocaleString()} votes)</span></div>` : ""}
        <div><span class="tag st-${s.status}">${esc(label)}</span><span class="tag">${s.show_status === "continuing" ? "Still airing" : "Ended"}</span>${s.monitored ? "" : `<span class="tag" title="Sonarr won't download new episodes">Unmonitored</span>`}</div>
        <div class="small muted">${s.seasons.length} season${s.seasons.length === 1 ? "" : "s"} · ${s.files} of ${s.episodes} episodes on disk · ${gb(s.size)}</div>
        <div class="seasons">${s.seasons.map(x => `<span class="${x.files && x.files >= x.eps ? "full" : x.files ? "part" : ""}" title="${x.files}/${x.eps} episodes · ${gb(x.size)}">${x.n ? "S" + x.n : "Specials"} ${x.files}/${x.eps}</span>`).join("")}</div>
        ${prog ? `<div class="small">${esc(prog)}</div>` : ""}
        <div class="ov" title="Click to show all">${esc(s.overview)}</div>
        <div class="acts">
          ${e.waiting ? `<button data-tvenc="${s.id}">Encode waiting episodes (${e.waiting})</button>` : ""}
          ${s.files ? `<button data-tvplex="${s.id}">Rescan in Plex</button>` : ""}
          ${s.imdb ? `<a target="_blank" rel="noopener noreferrer" href="https://www.imdb.com/title/${encodeURIComponent(s.imdb)}/">IMDb</a>` : ""}
          ${mvSonarr && s.slug ? `<a target="_blank" rel="noopener noreferrer" href="${esc(mvSonarr)}/series/${encodeURIComponent(s.slug)}">Sonarr</a>` : ""}
          <button class="danger" data-tvdel="${s.id}">Delete</button>
        </div>
      </div></div>`;
  }).join("") || `<div class="muted">No shows match.</div>`;
  $("tvPager").innerHTML = pages > 1 ? `<button data-tvpg="${tvPage - 1}" ${tvPage ? "" : "disabled"}>‹ Prev</button>
    <span class="muted small">Page ${tvPage + 1} of ${pages}</span>
    <button data-tvpg="${tvPage + 1}" ${tvPage < pages - 1 ? "" : "disabled"}>Next ›</button>` : "";
}
["tvQ", "tvStatus", "tvAir", "tvSort"].forEach(id => $(id).addEventListener(id === "tvQ" ? "input" : "change", () => { tvPage = 0; renderShows(); }));
["tvPer", "tvThumbs", "tvSize"].forEach(id => $(id).addEventListener("change", async () => {
  mvPrefs = {thumbnails: $("tvThumbs").checked, thumb_size: $("tvSize").value, per_page: +$("tvPer").value};
  tvPage = 0; renderShows();
  try { await api("/api/settings", {library: mvPrefs}); } catch (e) { toast(e.message); }
}));
$("tvReload").onclick = () => loadShows(true);
$("tvGrid").addEventListener("click", async e => {
  const t = e.target;
  if (t.classList.contains("ov")) return t.classList.toggle("open");
  const b = t.closest("button"); if (!b) return;
  const s = shows.find(x => x.id === +(b.dataset.tvenc || b.dataset.tvplex || b.dataset.tvdel));
  try {
    if (b.dataset.tvenc) { toast((await api("/api/shows/queue", {id: s.id})).message); s.enc.queued += s.enc.waiting; s.enc.waiting = 0; s.status = "queued"; renderShows(); }
    if (b.dataset.tvplex) toast((await api("/api/shows/plex", {id: s.id})).message);
    if (b.dataset.tvdel) {
      mvDelId = s.id; mvDelKind = "show"; $("mvDelApp").textContent = "Sonarr";
      $("mvDelName").textContent = `${s.title} (${s.year}), all ${s.files} episodes`;
      $("mvDelPath").textContent = s.folder; $("mvDelSize").textContent = gb(s.size);
      $("mvDelTxt").value = ""; $("mvDelYes").disabled = true; $("mvDelEx").checked = true; $("mvDel").showModal();
    }
  } catch (err) { toast(err.message); }
});
$("tvPager").addEventListener("click", e => { const b = e.target.closest("[data-tvpg]"); if (b) { tvPage = +b.dataset.tvpg; renderShows(); window.scrollTo({top: 0}); } });
$("mvPager").addEventListener("click", e => { const b = e.target.closest("[data-mvpg]"); if (b) { mvPage = +b.dataset.mvpg; renderMovies(); window.scrollTo({top: 0}); } });
$("tabAbout").onclick = () => showTab("about");
async function loadAbout() {
  try { const a = await api("/api/about"); $("aVer").textContent = "version " + a.version;
    $("aRunBy").textContent = a.owner ? `This copy is run by ${a.owner}.` : ""; $("aRunBy").classList.toggle("hidden", !a.owner); $("aLog").textContent = a.changelog; } catch (e) { toast(e.message); }
}
$("tabDash").onclick = () => showTab("dash");
$("tabSet").onclick = () => showTab("set");

// ---- settings menus ----
let settings = null;        // what /api/settings returned (declared before showSection, which reads it)
const SECTIONS = [
  ["library", "Library", "Folders, scanning, queue, movie list", ["Watch folders", "Scanning", "Queue behaviour", "Movie list"]],
  ["encoding", "Encoding", "Movies, TV, music: video, audio, subtitles", ["TV settings", "Video", "Audio", "Subtitles", "Quality check"]],
  ["gpus", "GPUs & machines", "Cards, other PCs, temperature", ["Machines & GPUs", "GPU temperature"]],
  ["integrations", "Integrations", "Plex, Radarr/Sonarr, Bazarr, popularity, AI", ["Plex", "Radarr / Sonarr", "Bazarr", "Popularity: 4K or 1080p", "AI helper"]],
  ["notify", "Notifications", "Daily email", ["Daily email"]],
  ["power", "Electricity", "Prices and watts", ["Electricity"]],
  ["general", "General", "App, backup, cloud backup, access, appearance", ["General", "Dashboard port", "Backup"]],
  ["account", "Account", "Password, two-factor", ["Account"]],
  ["security", "Security", "Captcha, logs, CrowdSec", ["Security"]],
];
const cardTitle = c => c.dataset.title || c.querySelector("h2")?.textContent.trim();
// Settings → Encoding is split by what is encoded (1.45.0): Movies, TV shows, Music, and the settings
// for All files. Movies and TV share the Video/Audio/Subtitles cards: on TV they show TV's own settings.
const ENC_VIEWS = {movies: ["Video", "Audio", "Subtitles"], tv: ["TV settings", "Video", "Audio", "Subtitles"], music: ["Music"]};
const ENC_HELP = {movies: "How movies are encoded.", tv: "How TV episodes are encoded.",
                  music: "How music files are encoded (on the CPU).", all: "Settings that apply to every file."};
let encView = localStorage.getItem("macenc.encView") || "movies";
const encViewOf = title => Object.keys(ENC_VIEWS).find(v => ENC_VIEWS[v].includes(title)) || "all";
// Settings → General is split the same way (1.63.0): App, Backup, Cloud backup, Access and Appearance, plus
// an All tab for any General card that does not fit a named tab.
const GEN_VIEWS = {app: ["General", "Dashboard port", "Updates"], backup: ["Backup"], cloud: ["Cloud backup"],
                   access: ["API access", "Health check"], appearance: ["Themes", "Simple view"]};
const GEN_HELP = {app: "Temp folder, name, port and updates.", backup: "Nightly local backups of settings and history.",
                  cloud: "Upload nightly backups to Google Drive.", access: "API tokens and the health-check endpoint.",
                  appearance: "The dashboard's look.", all: "General settings that don't fit a tab above."};
let genView = localStorage.getItem("macenc.genView") || "app";
const genViewOf = title => Object.keys(GEN_VIEWS).find(v => GEN_VIEWS[v].includes(title)) || "all";
function showSection(id) {
  const sec = SECTIONS.find(s => s[0] === id) || SECTIONS[0];
  const encoding = sec[0] === "encoding", general = sec[0] === "general";
  const tvOwn = !!(settings && settings.tv && !settings.tv.same_as_movies);
  document.querySelectorAll("#setCards > .card").forEach(c => {
    const title = cardTitle(c);
    let shown = sec[3].includes(title);
    if (shown && encoding) {
      shown = encView === "all" ? encViewOf(title) === "all" : ENC_VIEWS[encView].includes(title);
      if (encView === "tv" && c.hasAttribute("data-per-kind") && !tvOwn) shown = false;   // TV uses the Movies settings
    }
    if (shown && general)
      shown = genView === "all" ? genViewOf(title) === "all" : GEN_VIEWS[genView].includes(title);
    c.classList.toggle("hidden", !shown);
  });
  $("encKinds").classList.toggle("hidden", !encoding);
  $("genKinds").classList.toggle("hidden", !general);
  document.querySelectorAll("#genKinds [data-gen-view]").forEach(b => {
    b.classList.toggle("on", b.dataset.genView === genView); b.setAttribute("aria-selected", b.dataset.genView === genView);
  });
  $("genKindsHelp").textContent = GEN_HELP[genView] || "";
  document.querySelectorAll("#encKinds [data-enc-view]").forEach(b => {
    b.classList.toggle("on", b.dataset.encView === encView); b.setAttribute("aria-selected", b.dataset.encView === encView);
  });
  $("encKindsHelp").textContent = ENC_HELP[encView] || "";
  document.querySelectorAll("[data-kind-name]").forEach(x => x.textContent = encView === "tv" ? "for TV shows" : "for movies");
  document.querySelectorAll("#setNav button").forEach(b => b.classList.toggle("on", b.dataset.sec === sec[0]));
  scrollChoiceIntoView($("setNav"));
  localStorage.setItem("macenc.section", sec[0]);
  window.scrollTo({top: 0});
}
function showEncView(view) {
  encView = ENC_VIEWS[view] || view === "all" ? view : "movies";
  localStorage.setItem("macenc.encView", encView);
  if (settings) fillKindCards(settings);
  showSection("encoding");
}
$("encKinds").addEventListener("click", e => { const b = e.target.closest("[data-enc-view]"); if (b) showEncView(b.dataset.encView); });
function showGenView(view) {
  genView = GEN_VIEWS[view] ? view : (view === "all" ? "all" : "app");
  localStorage.setItem("macenc.genView", genView);
  showSection("general");
}
$("genKinds").addEventListener("click", e => { const b = e.target.closest("[data-gen-view]"); if (b) showGenView(b.dataset.genView); });
$("setNav").innerHTML = SECTIONS.map(s => `<button data-sec="${s[0]}">${esc(s[1])}<small>${esc(s[2])}</small></button>`).join("");
$("setNav").addEventListener("click", e => { const b = e.target.closest("button[data-sec]"); if (b) showSection(b.dataset.sec); });
showSection(localStorage.getItem("macenc.section") || "library");

// ---- settings ----
const when = t => t ? new Date(+t * 1000).toLocaleString() : "never";
function folderRow(listId, value) {
  const d = document.createElement("div"); d.className = "frow";
  d.innerHTML = `<input type="text" placeholder="/mnt/..." value="${esc(value)}"><button class="fb-open" type="button">Browse…</button><button class="danger" title="Remove">✕</button>`;
  d.querySelector(".danger").onclick = () => d.remove();
  d.querySelector(".fb-open").onclick = () => browseFolder(d.querySelector("input"));
  $(listId).appendChild(d);
}
const folders = id => [...$(id).querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean);
async function loadSettings() {
  try { settings = await api("/api/settings"); } catch (e) { return toast(e.message); }
  const s = settings;
  if (s.themes && s.themes.theme) {                     // keep this browser in step with the saved choice
    localStorage.setItem("macenc.theme", s.themes.theme);
    applyTheme(s.themes.theme);
  }
  $("fMovies").innerHTML = ""; $("fTv").innerHTML = ""; $("fMusic").innerHTML = "";
  s.watch_folders.movies.forEach(f => folderRow("fMovies", f));
  s.watch_folders.tv.forEach(f => folderRow("fTv", f));
  (s.watch_folders.music || []).forEach(f => folderRow("fMusic", f));
  $("sHourly").checked = s.status.hourly_timer;
  $("qOrder").value = s.queue.backlog_order;
  $("pOn").checked = s.plex.enabled; $("pUrl").value = s.plex.url; $("pToken").value = "";
  $("pTokenHelp").textContent = s.plex.token_set ? "A token is saved. Leave the box empty to keep it."
    : "Find it in Plex Web: open any movie → ⋯ → Get Info → View XML; the address ends with X-Plex-Token=…";
  const m = s.mail;
  $("mOn").checked = m.enabled; $("mTo").value = m.to; $("mTime").value = m.time; $("mHost").value = m.host;
  $("mPort").value = m.port; $("mSec").value = m.security; $("mUser").value = m.username; $("mFrom").value = m.from; $("mPass").value = "";
  $("mInfo").innerHTML = (m.password_set ? "A password is saved; leave the box empty to keep it. " : "") +
    `Last sent: ${esc(s.status.mail_last_sent || "never")}` + (s.status.mail_last_error ? `<br><span class="err">${esc(s.status.mail_last_error)}</span>` : "");
  $("accUser").textContent = `Logged in as ${s.account.username}.`;
  $("gTemp").value = s.paths.temp; $("gOwner").value = s.about.owner;
  renderTfa(s.account);
  $("secCap").value = s.security.captcha_after; $("secProx").value = s.security.trusted_proxies.join(", ");
  $("secLog").checked = s.security.access_log; $("csOn").checked = s.security.crowdsec.enabled;
  $("csUrl").value = s.security.crowdsec.url; $("csKey").value = ""; $("csKeySet").textContent = s.security.crowdsec.api_key_set ? "(saved, leave empty to keep)" : "";
  $("secLogs").innerHTML = `Logs: <code>${esc(s.security_logs.access)}</code> (nginx format) and <code>${esc(s.security_logs.auth)}</code> (logins).`;
  loadGuides();
  $("lThumbs").checked = s.library.thumbnails; $("lSize").value = s.library.thumb_size; $("lPer").value = s.library.per_page;
  $("hOn").checked = s.heat.enabled; $("hPause").value = s.heat.pause_at; $("hResume").value = s.heat.resume_at; heatLabels();
  const qk = s.quality_check;
  $("qkOn").checked = qk.enabled; $("qkSecs").value = qk.seconds; $("qkLow").value = qk.on_low; $("qkSsim").value = qk.min_ssim; $("qkVmaf").value = qk.min_vmaf;
  $("pMarkers").checked = s.plex.markers !== false; $("pGiveWay").checked = s.plex.give_way !== false;
  $("rTag").checked = s.arr.tag_encoded !== false; $("rTagName").value = s.arr.tag; $("rSeason").checked = s.arr.wait_for_season !== false;
  $("rSeasonHours").value = s.arr.season_wait_hours;
  $("wPort").value = s.web.port;
  fillFeatureSettings(s);
  $("bkOn").checked = s.backup.enabled; $("bkFolder").value = s.backup.folder; $("bkTime").value = s.backup.time; $("bkKeep").value = s.backup.keep;
  loadHistory();
  fillKindCards(s);
  $("iOn").checked = s.ai.enabled; $("iUrl").value = s.ai.url; $("iModel").value = s.ai.model; $("iKeyFile").value = s.ai.key_file;
  $("iNoThink").checked = s.ai.no_thinking !== false;
  if ($("iPreset").options.length === 1) Object.entries(s.ai_presets).forEach(([k, v]) => $("iPreset").add(new Option(k, k)));
  $("iPreset").value = Object.entries(s.ai_presets).find(([, v]) => v.url === s.ai.url)?.[0] || "";
  aiPresets = s.ai_presets; checkCloud(); keyHelp();
  $("iSearx").value = s.ai.searxng; $("iKey").value = "";
  $("iInfo").textContent = s.ai.api_key_set ? "An API key is saved; leave the box empty to keep it." : "";
  $("rUrl").value = s.arr.radarr.url; $("sUrl").value = s.arr.sonarr.url; $("rDir").value = s.arr.config_dir; $("rStopUp").checked = !!s.arr.stop_upgrades; $("rGiveUp").value = s.arr.give_up_days;
  { const pop = s.popularity; $("popOn").checked = !!pop.enabled; $("popVotes").value = pop.min_votes; $("popNewDays").value = pop.new_days;
    $("popNewPop").value = pop.new_min_popularity; $("popRating").value = pop.min_rating; $("popRotten").value = pop.min_rotten_tomatoes;
    $("popRadarr4k").value = pop.radarr_4k_profile; $("popRadarr1080").value = pop.radarr_1080p_profile; $("popSonarr").checked = !!pop.sonarr;
    $("popSonarrVotes").value = pop.sonarr_min_votes; $("popSonarr4k").value = pop.sonarr_4k_profile; $("popSonarr1080").value = pop.sonarr_1080p_profile; } $("rKey").value = $("sKey").value = "";
  $("rInfo").textContent = [s.arr.radarr.api_key_set && "Radarr key saved", s.arr.sonarr.api_key_set && "Sonarr key saved"].filter(Boolean).join(", ");
  const pw = s.power, L = pw.location;
  $("eCountry").value = L.country; $("eState").value = L.state; $("eCounty").value = L.county; $("eCity").value = L.city;
  $("eUtility").value = L.utility; $("ePlan").value = L.plan; $("eCur").value = pw.currency;
  $("eRates").innerHTML = ""; pw.rates.forEach(rateRow);
  loadMachines();
  renderScanInfo();
}
function renderScanInfo(live) {
  const s = settings?.status || {}, r = live || {};
  let html = `Last quick scan: ${when(s.last_scan)}<br>Last full rescan: ${when(s.last_full_rescan)}`;
  const sum = s.last_full_rescan_summary;
  if (sum) html += ` – ${sum.files} files, ${sum.new_backlog} added to backlog, ${sum.requeued} changed files queued, ${sum.dropped} dropped` +
    (sum.stale_backlog ? ` (${sum.stale_backlog} already encoded)` : "") +
    (sum.vanished != null ? `, ${(sum.deleted || []).length} deleted outside macenc, ${sum.replaced || 0} replaced` : "") +
    (sum.moved ? `, ${sum.moved} moved` : "") +
    (sum.cleanup_held ? `<br><span class="err">${esc(sum.cleanup_held)}</span>` : "");
  if (r.running) html += `<br><span class="ok">Full rescan running: ${r.files || 0} / ${r.total ?? "…"} files, ${r.checked || 0} checked, ${r.new_backlog || 0} new, ${r.requeued || 0} requeued</span>`;
  else if (r.error) html += `<br><span class="err">Last rescan failed: ${esc(r.error)}</span>`;
  $("scanInfo").innerHTML = html;
  $("scanFull").disabled = !!r.running;
}
let lastRescanRunning = false;
function settingsTick(d) {
  if (!$("settings").classList.contains("hidden")) {
    renderScanInfo(d.rescan);
    renderWorkerControls(d.workers);
    // which of your cards can encode AV1 (Settings → Encoding)
    $("eAv1Cards").textContent = "Your cards: " + d.workers.map(w => `${w.card}: ${
      w.av1 === true ? "can encode AV1" : w.av1 === false ? "HEVC only" : "not tested yet"}`).join(" · ");
  }
  if (lastRescanRunning && !d.rescan.running) { loadBacklog(); if (!$("settings").classList.contains("hidden")) loadSettings(); }
  lastRescanRunning = !!d.rescan.running;
}
function rateRow(r = {name: "", price: "", start: "00:00", end: "00:00", days: "all"}) {
  const d = document.createElement("div"); d.className = "rate";
  d.innerHTML = `<input type="text" value="${esc(r.name)}" placeholder="Peak"><input type="number" step="0.001" min="0" value="${esc(r.price)}">
    <input type="time" value="${esc(r.start)}"><input type="time" value="${esc(r.end)}">
    <select><option value="all">Every day</option><option value="weekdays">Weekdays</option><option value="weekends">Weekends</option></select>
    <button class="danger" title="Remove">✕</button>`;
  d.querySelector("select").value = r.days || "all";
  d.querySelector("button").onclick = () => d.remove();
  $("eRates").appendChild(d);
}
$("eAddRate").onclick = () => rateRow();
const rates = () => [...$("eRates").children].map(d => { const i = d.querySelectorAll("input"); return {
  name: i[0].value, price: i[1].value, start: i[2].value, end: i[3].value, days: d.querySelector("select").value}; });
$("eEstimate").onclick = () => busy($("eEstimate"), async () => { const m = (await api("/api/power/estimate", {})).message; loadPower(); return m; });
$("eAskAi").onclick = () => {
  const where = [$("eCity").value, $("eCounty").value, $("eState").value, $("eCountry").value].filter(Boolean).join(", ");
  if (!where) return toast("Fill in at least your state and country first.");
  showTab("ai");
  askAi(`What does electricity cost per kWh at each time of day for me? I live in ${where}.` +
    ($("eUtility").value ? ` My utility is ${$("eUtility").value}.` : "") + ($("ePlan").value ? ` My rate plan is ${$("ePlan").value}.` : ""));
};
let aiPresets = {};
function checkCloud() {
  const u = $("iUrl").value.trim();
  let local = true;
  try { const h = new URL(u).hostname; local = /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1)/.test(h) || /\.(local|lan|home|internal)$/.test(h) || !h.includes("."); } catch (e) {}
  $("iCloud").classList.toggle("hidden", !u || local);
}
$("iUrl").addEventListener("input", checkCloud);
$("iPreset").onchange = () => {
  const p = aiPresets[$("iPreset").value]; if (!p) return;
  $("iUrl").value = p.url; $("iModel").value = ""; checkCloud(); keyHelp();
  toast(p.key ? "This service needs an API key: paste it, then press Find models." : "Change 127.0.0.1 if the server runs on another machine, then press Find models.");
};
// how to get a key (cloud) or install the server (local), and a reminder that cloud services bill per use
function keyHelp() {
  const p = aiPresets[$("iPreset").value], box = $("iKeyHelp");
  box.classList.toggle("hidden", !p);
  if (!p) return;
  box.innerHTML = p.key
    ? `Get an API key at <a href="${esc(p.link)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(new URL(p.link).hostname)}</a> and add credit there. ` +
      `You pay for each question by the amount of text (tokens); one Ask AI question usually costs well under a cent. Most services let you set a monthly spending limit.`
    : `Free, runs on your hardware. Install it from <a href="${esc(p.link)}" target="_blank" rel="noopener" style="color:var(--accent)">${esc(new URL(p.link).hostname)}</a>, load a model, then press Find models.`;
}
$("iFind").onclick = () => busy($("iFind"), async () => {
  const r = await api("/api/ai/models", {url: $("iUrl").value, api_key: $("iKey").value});
  $("iModels").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
  if (r.models.length && !r.models.includes($("iModel").value)) $("iModel").value = r.models[0];
  return r.message + (r.models.length > 1 ? " Click the model box to pick another." : "");
});
// ---- plex sign-in ----
$("plexSignIn").onclick = () => busy($("plexSignIn"), async () => {
  const win = window.open("about:blank", "plexauth", "width=600,height=720");
  const pin = await api("/api/plex/pin", {});
  if (win) win.location = pin.auth_url; else window.open(pin.auth_url, "_blank");
  toast("Sign in on the Plex page that opened…");
  for (let i = 0; i < 150; i++) {          // up to 5 minutes
    await new Promise(r => setTimeout(r, 2000));
    if ((await api("/api/plex/pin/check", {id: pin.id, code: pin.code})).done) {
      try { win && win.close(); } catch (e) {}
      await loadSettings(); await findPlex();
      return "Signed in to Plex. Pick your server below.";
    }
  }
  throw new Error("Plex sign-in timed out. Try again.");
});
async function findPlex() {
  const r = await api("/api/plex/servers", {});
  $("plexServers").innerHTML = r.servers.length ? r.servers.map(s => `<div class="mach" style="margin-bottom:6px"><b>${esc(s.name)}</b>${s.owned ? "" : ' <span class="tag">shared with you</span>'}
      <div class="btns" style="margin-top:4px">${s.urls.map(u => `<button data-plexuse="${esc(s.name)}" data-url="${esc(u)}">${esc(u.length > 60 ? u.slice(0, 60) + "…" : u)}</button>`).join("")}</div></div>`).join("")
    + `<div class="help">Pick an address: the first ones are on your home network. If one fails, try the next.</div>`
    : `<div class="muted small">No Plex servers on this account.</div>`;
  return `Found ${r.servers.length} server(s).`;
}
$("plexFind").onclick = () => busy($("plexFind"), findPlex);
document.addEventListener("click", e => {
  const b = e.target.closest("button[data-plexuse]"); if (!b) return;
  busy(b, async () => { const m = (await api("/api/plex/use", {name: b.dataset.plexuse, url: b.dataset.url})).message; loadSettings(); return m; });
});
$("iTest").onclick = () => busy($("iTest"), async () => { await api("/api/settings", saveBody.ai()); return (await api("/api/ai/test", {})).message; });
$("rTest").onclick = () => busy($("rTest"), async () => { await api("/api/settings", saveBody.arr()); return (await api("/api/arr/test", {})).message; });
// The settings the Video/Audio/Subtitles cards show: TV's own on the TV page (once TV has its own), else Movies'.
const kindSettings = s => (encView === "tv" && s.tv && !s.tv.same_as_movies) ? s.tv : s;
function fillKindCards(s) {
  const k = kindSettings(s);
  renderPresets(s, k);
  const c = k.encode.custom;
  $("cCq4k").value = c.cq_4k; $("cCq1080").value = c.cq_1080p; $("cCq720").value = c.cq_720p;
  $("cM4s").value = c.max_4k_sdr; $("cM4h").value = c.max_4k_hdr; $("cM1080").value = c.max_1080p; $("cM720").value = c.max_720p;
  $("eRatio").value = k.encode.skip_ratio; $("eMin").value = k.encode.min_saving;
  $("eAv1").value = k.encode.av1 !== false ? "1" : "0";
  $("eAnim").checked = k.encode.animation !== false; $("eAudioOnly").checked = k.encode.audio_only !== false;
  $("eAudioMin").value = k.encode.audio_only_min_saving;
  $("aLangs").value = k.audio.languages.join(", "); $("aOrig").value = k.audio.original; $("aLoss").value = k.audio.lossless;
  $("aComm").checked = k.audio.commentary; $("aStereo").checked = !!k.audio.add_stereo;
  const custom = k.audio.custom || {};
  fillAudioMenu("aCusStereoCodec", Object.keys(s.audio_codecs), custom.stereo);
  fillAudioMenu("aCus51Codec", Object.keys(s.audio_codecs), custom.surround51);
  fillAudioMenu("aCus71Codec", Object.keys(s.audio_codecs), custom.surround71);
  fillAudioMenu("aStCodec", s.extra_stereo_codecs, k.audio.extra_stereo);
  $("aCustom").classList.toggle("hidden", $("aLoss").value !== "custom");
  $("sLangs").value = k.subtitles.languages.join(", "); $("sUnk").checked = k.subtitles.unknown; $("sSdh").checked = k.subtitles.sdh;
  $("sImg").checked = k.subtitles.image; $("sForced").checked = k.subtitles.forced_only;
  $("tvSame").checked = !s.tv || s.tv.same_as_movies !== false;
  $("tvSameNote").textContent = $("tvSame").checked ? "TV shows use the Movies settings now." : "TV shows have their own settings: change them below.";
}
// A format menu and the bitrate menu beside it (named in data-acodec): the bitrates follow the format.
function fillAudioMenu(codecId, codecs, picked) {
  const codecMenu = $(codecId), codecsInfo = settings.audio_codecs;
  codecMenu.innerHTML = codecs.map(name => `<option value="${esc(name)}">${esc(codecsInfo[name].label)}</option>`).join("");
  codecMenu.value = (picked && codecs.includes(picked.codec)) ? picked.codec : codecs[0];
  fillBitrates(codecMenu, picked && picked.bitrate);
}
function fillBitrates(codecMenu, wanted) {
  const rateMenu = $(codecMenu.dataset.acodec), rates = settings.audio_codecs[codecMenu.value].bitrates;
  rateMenu.innerHTML = rates.length ? rates.map(r => `<option value="${esc(r)}">${esc(r.replace("k", " kbps"))}</option>`).join("")
                                    : `<option value="">no bitrate (lossless)</option>`;
  rateMenu.disabled = !rates.length;
  rateMenu.value = rates.includes(wanted) ? wanted : (rates.includes(rateMenu.dataset.last) ? rateMenu.dataset.last : rates[Math.floor(rates.length / 2)] || "");
}
document.addEventListener("change", e => {
  if (e.target.matches("select[data-acodec]")) fillBitrates(e.target);
  if (e.target.id === "aLoss") $("aCustom").classList.toggle("hidden", e.target.value !== "custom");
});
$("tvSame").addEventListener("change", async e => {
  try {
    const r = await api("/api/settings", {tv: {same_as_movies: e.target.checked}});
    toast(e.target.checked ? "TV shows now use the Movies settings." : "TV shows have their own settings now (a copy of the Movies settings to start).");
    await loadSettings(); showSection("encoding");
  } catch (err) { toast(err.message); e.target.checked = !e.target.checked; }
});
let encPreset = "balanced";
function renderPresets(s, k = s) {
  encPreset = k.encode.preset;
  const p = s.encode_presets;
  const cards = Object.entries(p).map(([k, v]) => ({k, label: v.label, about: v.about,
      detail: `CQ ${v.cq_4k}/${v.cq_1080p}/${v.cq_720p} · caps ${v.max_4k_sdr}–${v.max_4k_hdr} / ${v.max_1080p} / ${v.max_720p} Mb/s`}))
    .concat([{k: "custom", label: "Custom", about: "Set your own quality level and caps for each resolution.", detail: "4K / 1080p / 720p"}]);
  $("ePresets").innerHTML = cards.map(c => `<label class="preset ${c.k === encPreset ? "on" : ""}" data-preset="${c.k}">
      <input type="radio" name="preset" value="${c.k}" ${c.k === encPreset ? "checked" : ""}><b>${esc(c.label)}</b>
      <span class="small">${esc(c.about)}</span><span class="muted small">${esc(c.detail)}</span></label>`).join("");
  $("eCustom").classList.toggle("hidden", encPreset !== "custom");
  const st = (s.encode_stats_by_kind || {})[encView === "tv" ? "tv" : "movies"] || {};
  $("eStats").textContent = st.saving != null ? `So far: ${st.files} ${encView === "tv" ? "episodes" : "movies"} encoded, ${st.saving}% smaller on average.` : "";
}
document.addEventListener("click", e => {
  const l = e.target.closest("[data-preset]"); if (!l) return;
  encPreset = l.dataset.preset;
  document.querySelectorAll("[data-preset]").forEach(x => x.classList.toggle("on", x === l));
  $("eCustom").classList.toggle("hidden", encPreset !== "custom");
});
function renderTfa(a) {
  $("tfaOn").classList.toggle("hidden", !a.twofa); $("tfaOff").classList.toggle("hidden", a.twofa);
  $("tfaState").innerHTML = a.twofa ? `<span class="chk-ok">✓ On.</span> ${a.recovery_left} recovery code(s) left.` : "Off.";
}
$("tfaStart").onclick = async () => {
  try {
    const r = await api("/api/2fa/start", {password: $("tfaPw").value});
    $("tfaQr").innerHTML = r.qr; $("tfaKey").textContent = r.secret; $("tfaUri").href = r.uri;
    $("tfaSetup").classList.remove("hidden"); $("tfaCode").focus();
  } catch (e) { toast(e.message); }
};
$("tfaEnable").onclick = async () => {
  try {
    const r = await api("/api/2fa/enable", {code: $("tfaCode").value});
    $("tfaSetup").classList.add("hidden"); $("tfaPw").value = $("tfaCode").value = "";
    $("tfaCodeList").textContent = r.recovery.join("\n"); $("tfaCodes").classList.remove("hidden");
    $("tfaStart").classList.add("hidden");
    $("tfaState").innerHTML = `<span class="chk-ok">✓ On.</span> Save the recovery codes below.`;
    toast(r.message);
  } catch (e) { toast(e.message); }
};
$("tfaDisable").onclick = async () => {
  if (!confirm("Turn off two-factor login? Logging in will need only your password.")) return;
  try { toast((await api("/api/2fa/disable", {password: $("tfaPw2").value, code: $("tfaCode2").value})).message);
        $("tfaPw2").value = $("tfaCode2").value = ""; $("tfaStart").classList.remove("hidden"); $("tfaCodes").classList.add("hidden");
        renderTfa({twofa: false}); } catch (e) { toast(e.message); }
};
$("csTest").onclick = async () => {
  try { toast((await api("/api/security/crowdsec-test", {url: $("csUrl").value, api_key: $("csKey").value})).message); } catch (e) { toast(e.message); }
};
let guides = null, guideSel = "crowdsec";
async function loadGuides() { try { guides = await api("/api/security/files"); renderGuide(); } catch (e) {} }
const codeBlock = (title, note, text) => `<div style="margin-top:10px"><div class="small"><b>${esc(title)}</b>${note ? ` <span class="muted">– ${esc(note)}</span>` : ""}</div>
  <pre class="log" style="max-height:none;white-space:pre-wrap;user-select:all">${esc(text)}</pre></div>`;
function renderGuide() {
  if (!guides) return;
  document.querySelectorAll("[data-guide]").forEach(b => b.classList.toggle("on", b.dataset.guide === guideSel));
  const g = guides; let h = "";
  if (guideSel === "crowdsec") h = `<div class="help">CrowdSec reads macenc's logs, bans addresses that attack it (brute-force logins, scanners, exploits) and shares attacker lists with other users.
      Then turn on the bouncer above so macenc refuses banned visitors.</div>` + codeBlock("Commands", "", g.crowdsec_commands) + g.crowdsec.map(f => codeBlock(f[0], f[1], f[2])).join("");
  if (guideSel === "fail2ban") h = `<div class="help">fail2ban watches the logs and blocks attacking addresses in the PC's firewall. Simple and local, but it can't see visitors who come through a Cloudflare tunnel (use CrowdSec + the bouncer for those).</div>`
      + codeBlock("Commands", "", g.fail2ban_commands) + g.fail2ban.map(f => codeBlock(f[0], f[1], f[2])).join("");
  if (guideSel === "ufw") h = `<div class="help">A firewall that lets only your home network (${esc(g.lan.join(", "))}) reach the dashboard on port ${g.port}. Careful: turning ufw on blocks everything you haven't allowed. Check the list of services first (Plex, SSH, Radarr…).
      Containers that publish ports in Docker skip ufw rules.</div>` + codeBlock("Commands", "", g.ufw_commands);
  if (guideSel === "tips") h = `<ul class="small">
      <li><b>Don't forward port ${g.port} on your router.</b> For access from outside, use a Cloudflare tunnel (add Cloudflare Access for a second login wall), Tailscale or WireGuard.</li>
      <li>Turn on <b>two-factor login</b> (Account) and use a long, unique password.</li>
      <li>Keep "Trusted proxies" to addresses you control. With a Cloudflare tunnel in Docker, 172.16.0.0/12 covers it; the dashboard then logs the visitor's real address.</li>
      <li>Watch the logs: <code>tail -f ${esc(g.logs)}/auth.log</code></li>
      <li>Keep Ubuntu, Python and FFmpeg updated (<code>sudo apt update && sudo apt upgrade</code>).</li></ul>`;
  $("guide").innerHTML = h;
}
document.addEventListener("click", e => { const b = e.target.closest("[data-guide]"); if (b) { guideSel = b.dataset.guide; renderGuide(); } });
// On the TV page (with TV's own settings on) a card saves into TV's settings, else into the Movies settings.
const forKind = (section, body) => (encView === "tv" && settings && settings.tv && !settings.tv.same_as_movies)
  ? {tv: {[section]: body}} : {[section]: body};
const saveBody = {
  security: () => ({security: {captcha_after: $("secCap").value, trusted_proxies: $("secProx").value, access_log: $("secLog").checked,
                               crowdsec: {enabled: $("csOn").checked, url: $("csUrl").value, api_key: $("csKey").value}}}),
  library: () => ({library: {thumbnails: $("lThumbs").checked, thumb_size: $("lSize").value, per_page: +$("lPer").value}}),
  encode: () => forKind("encode", {preset: encPreset, skip_ratio: $("eRatio").value, min_saving: $("eMin").value, av1: $("eAv1").value === "1",
    animation: $("eAnim").checked, audio_only: $("eAudioOnly").checked, audio_only_min_saving: $("eAudioMin").value,
    custom: {cq_4k: $("cCq4k").value, cq_1080p: $("cCq1080").value, cq_720p: $("cCq720").value, max_4k_sdr: $("cM4s").value,
             max_4k_hdr: $("cM4h").value, max_1080p: $("cM1080").value, max_720p: $("cM720").value}}),
  audio: () => forKind("audio", {languages: $("aLangs").value, original: $("aOrig").value, lossless: $("aLoss").value, commentary: $("aComm").checked, add_stereo: $("aStereo").checked,
    custom: {stereo: {codec: $("aCusStereoCodec").value, bitrate: $("aCusStereoRate").value},
             surround51: {codec: $("aCus51Codec").value, bitrate: $("aCus51Rate").value},
             surround71: {codec: $("aCus71Codec").value, bitrate: $("aCus71Rate").value}},
    extra_stereo: {codec: $("aStCodec").value, bitrate: $("aStRate").value}}),
  subtitles: () => forKind("subtitles", {languages: $("sLangs").value, unknown: $("sUnk").checked, sdh: $("sSdh").checked,
                                         image: $("sImg").checked, forced_only: $("sForced").checked}),
  ai: () => ({ai: {enabled: $("iOn").checked, url: $("iUrl").value, model: $("iModel").value, key_file: $("iKeyFile").value,
                   api_key: $("iKey").value, searxng: $("iSearx").value, no_thinking: $("iNoThink").checked}}),
  arr: () => ({arr: {config_dir: $("rDir").value, stop_upgrades: $("rStopUp").checked, give_up_days: $("rGiveUp").value, radarr: {url: $("rUrl").value, api_key: $("rKey").value},
                     tag_encoded: $("rTag").checked, tag: $("rTagName").value, wait_for_season: $("rSeason").checked, season_wait_hours: $("rSeasonHours").value,
                     sonarr: {url: $("sUrl").value, api_key: $("sKey").value}}}),
  popularity: () => ({popularity: {enabled: $("popOn").checked, min_votes: $("popVotes").value, new_days: $("popNewDays").value,
                   new_min_popularity: $("popNewPop").value, min_rating: $("popRating").value, min_rotten_tomatoes: $("popRotten").value,
                   radarr_4k_profile: $("popRadarr4k").value, radarr_1080p_profile: $("popRadarr1080").value, sonarr: $("popSonarr").checked,
                   sonarr_min_votes: $("popSonarrVotes").value, sonarr_4k_profile: $("popSonarr4k").value, sonarr_1080p_profile: $("popSonarr1080").value}}),
  general: () => ({paths: {temp: $("gTemp").value}, about: {owner: $("gOwner").value}}),
  power: () => ({power: {location: {country: $("eCountry").value, state: $("eState").value, county: $("eCounty").value,
                 city: $("eCity").value, utility: $("eUtility").value, plan: $("ePlan").value},
                 currency: $("eCur").value, rates: rates(),
                 extra_watts: Object.fromEntries([...document.querySelectorAll("[data-xw]")].map(i => [i.dataset.xw, i.value]))}}),
  folders: () => ({watch_folders: {movies: folders("fMovies"), tv: folders("fTv"), music: folders("fMusic")}}),
  scan: () => ({scan: {hourly: $("sHourly").checked}}),
  queue: () => ({queue: {backlog_order: $("qOrder").value}}),
  plex: () => ({plex: {enabled: $("pOn").checked, url: $("pUrl").value, token: $("pToken").value, markers: $("pMarkers").checked, give_way: $("pGiveWay").checked}}),
  heat: () => ({heat: {enabled: $("hOn").checked, pause_at: $("hPause").value, resume_at: $("hResume").value}}),
  quality: () => ({quality_check: {enabled: $("qkOn").checked, seconds: $("qkSecs").value, on_low: $("qkLow").value,
                                   min_ssim: $("qkSsim").value, min_vmaf: $("qkVmaf").value}}),
  backup: () => ({backup: {enabled: $("bkOn").checked, folder: $("bkFolder").value, time: $("bkTime").value, keep: $("bkKeep").value}}),
  mail: () => ({mail: {enabled: $("mOn").checked, to: $("mTo").value, time: $("mTime").value, host: $("mHost").value,
                       port: $("mPort").value, security: $("mSec").value, username: $("mUser").value,
                       password: $("mPass").value, from: $("mFrom").value}}),
};
async function busy(btn, fn) {
  btn.disabled = true;
  try { toast(await fn()); } catch (e) { toast(e.message); } finally { btn.disabled = false; }
}
document.addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.addf) { folderRow(b.dataset.addf, ""); $(b.dataset.addf).lastChild.querySelector("input").focus(); }
  if (b.dataset.save) busy(b, async () => { const m = (await api("/api/settings", saveBody[b.dataset.save]())).message; loadSettings(); loadBacklog(); return m; });
});
const scanQuick = b => busy(b, async () => { const m = (await api("/api/scan/quick", {})).message; refresh(); loadSettings(); return m; });
$("scanNow").onclick = () => scanQuick($("scanNow"));
// ---- 1.23.0: Browse… for folders ----
// Every text box marked data-browse gets a Browse… button; the window lists folders on this PC (never files).
let fbTarget = null, fbNow = "";
async function fbOpen(path) {
  try {
    const r = await api("/api/folders", {path});
    fbNow = r.path; $("fbPath").value = r.path;
    $("fbShort").innerHTML = r.shortcuts.map(c => `<button type="button" data-fb="${esc(c.path)}">${esc(c.name)}</button>`).join("");
    $("fbList").innerHTML = (r.parent ? `<button type="button" data-fb="${esc(r.parent)}">⬑ Up one level</button>` : "") +
      (r.folders.length ? r.folders.map(f => `<button type="button" data-fb="${esc((r.path === "/" ? "" : r.path) + "/" + f)}">📁 ${esc(f)}</button>`).join("")
                        : `<div class="empty">No folders in here.</div>`);
    $("fbNote").textContent = r.writable ? "" : "macenc can't write to this folder (fine for reading movies, not for temp or backup folders).";
  } catch (e) { toast(e.message); }
}
function browseFolder(input) {
  fbTarget = input; $("fbNewName").value = "";
  fbOpen(input.value.trim()); $("fbDlg").showModal();
}
$("fbDlg").addEventListener("click", e => { const b = e.target.closest("[data-fb]"); if (b) fbOpen(b.dataset.fb); });
$("fbGo").onclick = () => fbOpen($("fbPath").value);
$("fbPath").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); fbOpen($("fbPath").value); } });
$("fbNew").onclick = async () => {
  try { const r = await api("/api/folders/new", {parent: fbNow, name: $("fbNewName").value}); $("fbNewName").value = ""; fbOpen(r.path); }
  catch (e) { toast(e.message); }
};
$("fbCancel").onclick = () => $("fbDlg").close();
$("fbUse").onclick = () => {
  if (fbTarget) { fbTarget.value = fbNow; fbTarget.dispatchEvent(new Event("input", {bubbles: true})); }
  $("fbDlg").close();
};
function addBrowseButtons(root) {
  root.querySelectorAll("input[data-browse]:not([data-browse-ready])").forEach(input => {
    input.dataset.browseReady = "1";
    const row = document.createElement("div"); row.className = "frow";
    input.replaceWith(row); row.appendChild(input);
    const b = document.createElement("button"); b.type = "button"; b.textContent = "Browse…"; b.onclick = () => browseFolder(input);
    row.appendChild(b);
  });
}
addBrowseButtons(document);
// ---- 1.22.0: change the dashboard port ----
$("wPortSave").onclick = () => busy($("wPortSave"), async () => {
  const r = await api("/api/web/port", {port: $("wPort").value});
  // Opened directly (http://pc:port)? Follow macenc to the new port once it has restarted.
  // Through a proxy or tunnel (no port in the address) the page stays; the proxy must be changed instead.
  if (r.restarting && location.port) {
    setTimeout(() => { location.port = r.port; }, 5000);
    return r.message + " This page reloads there in a few seconds.";
  }
  if (r.restarting) return r.message + " Update your proxy or tunnel to port " + r.port + ".";
  return r.message;
});
// ---- 1.20.0: temperature sliders, audio-only check, tags, x265, backup, history ----
function heatLabels() {
  $("hPauseVal").textContent = $("hPause").value + " °C"; $("hResumeVal").textContent = $("hResume").value + " °C";
}
$("hPause").oninput = $("hResume").oninput = heatLabels;
$("eAudioScan").onclick = () => busy($("eAudioScan"), async () => { const m = (await api("/api/scan/audio", {})).message; setTimeout(loadHistory, 3000); return m; });
$("rTagAll").onclick = () => { if (confirm("Add the tag to every movie and show macenc has already encoded, in Radarr and Sonarr?"))
  busy($("rTagAll"), async () => (await api("/api/arr/tag-all", {})).message); };
$("bkNow").onclick = () => busy($("bkNow"), async () => { const m = (await api("/api/backup/now", {})).message; loadHistory(); return m; });
$("rX265").onclick = () => busy($("rX265"), async () => {
  const r = await api("/api/arr/x265");
  $("rX265Out").innerHTML = r.profiles.map(p => p.error ? `${esc(p.app)}: ${esc(p.error)}` :
    `<span class="${p.prefers_x265 ? "chk-ok" : "chk-bad"}">${p.prefers_x265 ? "✓" : "✗"}</span> ${esc(p.app)} · <b>${esc(p.profile)}</b> (${p.titles} titles): ` +
    (Object.entries(p.scores).map(([k, v]) => `${esc(k)} ${v > 0 ? "+" : ""}${v}`).join(", ") || "no x265 format")).join("<br>") +
    `<br>✓ = x265 releases get a bonus. 4K profiles often give "x265 (no HDR/DV)" −10000 on purpose: 4K without HDR in x265 is usually a poor re-encode. On this PC the scores come from Recyclarr (TRaSH guides); change them in recyclarr.yml, because Recyclarr overwrites changes made in Radarr/Sonarr on its next sync.`;
  return "Checked.";
});
let historyData = null;
async function loadHistory() {
  try { historyData = await api("/api/history"); } catch (e) { return; }
  const h = historyData, f = h.finish;
  $("finishCard").innerHTML = `<h2>Estimated finish</h2>` + (f ? `<div class="big">${f.days < 1 ? "today" : f.days < 2 ? "tomorrow" : "in " + Math.round(f.days) + " days"}</div>
    <div class="muted small">around <b>${new Date(f.finish * 1000).toLocaleDateString(undefined, {weekday: "short", day: "numeric", month: "short", year: "numeric"})}</b>
    · ${gb(f.backlog_bytes)} of originals still to encode, at the last ${f.measured_days} days' pace of ${gb(f.per_day)} a day
    (${f.files} files, all GPUs together, counting the hours they were off).</div>` : `<div class="muted">Needs a few finished encodes from the last 7 days.</div>`) +
    (h.audio_only.files ? `<div class="small" style="margin-top:8px">Then ${h.audio_only.files} audio-only shrinks, about ${gb(h.audio_only.saving)} more to free.</div>` : "");
  const weeks = h.chart.weeks, top = Math.max(1, ...weeks.map(w => w.movies + w.tv));
  $("chartBars").innerHTML = weeks.map(w => `<div class="wk" title="Week of ${esc(w.week)}: ${gb(w.movies + w.tv)} saved (${w.files} files) · movies ${gb(w.movies)}, TV ${gb(w.tv)}">
    <div class="wk-movies" style="height:${100 * w.movies / top}%"></div><div class="wk-tv" style="height:${100 * w.tv / top}%"></div></div>`).join("");
  $("chartWeeks").innerHTML = weeks.map(w => `<span>${esc(w.week.slice(5))}</span>`).join("");
  const c = h.chart;
  $("chartLbl").textContent = `Weeks start on Monday · best week ${gb(top)} · ${gb(c.saved_total)} saved by the encodes in the log` +
    (c.cost_per_tb != null ? ` · electricity ${c.currency}${c.cost_per_tb.toFixed(2)} per TB saved` : "");
  const q = h.quality, method = (q.method || "").toUpperCase(), fmt = v => q.method === "vmaf" ? v.toFixed(1) : v.toFixed(4);
  $("qualityCard").innerHTML = `<div class="row"><h2>Quality checks</h2><span class="muted small">${q.count ? `${q.count} checked · average ${method} ${fmt(q.average)}` : ""}</span></div>` +
    (q.count ? (q.low.length ? `<div class="err" style="margin:6px 0">${q.low.length} encode${q.low.length === 1 ? "" : "s"} scored below the minimum. Worth a look:</div>` : `<div class="ok" style="margin:6px 0">No encode has scored below the minimum.</div>`) +
      `<div class="scroll" style="max-height:260px"><table><thead><tr><th>File</th><th class="num">${method}</th><th>Result</th></tr></thead><tbody>` +
      [...q.low, ...q.recent.filter(r => !r.low)].slice(0, 20).map(r => `<tr><td class="name" title="${esc(r.file)}">${esc(r.name)}</td><td class="num ${r.low ? "err" : ""}">${fmt(r.score)}</td>
        <td class="small">${r.low ? (r.kept === "original" ? "original kept" : "flagged") : "good"}</td></tr>`).join("") + `</tbody></table></div>`
      : `<div class="muted">No encodes checked yet. Each new encode gets a score (Settings → Encoding → Quality check).</div>`);
  const a = h.audio_survey || {};
  $("eAudioInfo").textContent = a.running ? `Checking… ${a.checked || 0} of ${a.total ?? "?"} files.` :
    a.error ? "The check failed: " + a.error : `${h.audio_only.files} files found so far that only need their audio shrunk (about ${gb(h.audio_only.saving)} to free). ` +
    "The daily full rescan also looks for new ones.";
  const b = h.backup;
  $("bkInfo").innerHTML = (b.last ? `Last backup: ${new Date(b.last * 1000).toLocaleString()}.` : "No backup yet.") +
    (b.files.length ? "<br>" + b.files.map(x => `${esc(x.name)} · ${(x.size / 1e6).toFixed(1)} MB`).join("<br>") : "");
}
$("scanQuick").onclick = () => scanQuick($("scanQuick"));
$("scanFull").onclick = () => { if (confirm("Run a full rescan of every watch folder? Encoding keeps going meanwhile.")) busy($("scanFull"), async () => (await api("/api/scan/full", {})).message); };
$("plexTest").onclick = () => busy($("plexTest"), async () => (await api("/api/plex/test", {url: $("pUrl").value, token: $("pToken").value})).message);
$("mailTest").onclick = () => busy($("mailTest"), async () => { await api("/api/settings", saveBody.mail()); const m = (await api("/api/mail/test", {})).message; loadSettings(); return m; });
$("pwSave").onclick = () => busy($("pwSave"), async () => {
  if ($("aNew").value !== $("aNew2").value) throw new Error("The new passwords don't match.");
  const m = (await api("/api/account/password", {current: $("aCur").value, new: $("aNew").value})).message;
  $("aCur").value = $("aNew").value = $("aNew2").value = ""; return m;
});

// ---- electricity on the dashboard ----
async function loadPower() {
  let p; try { p = await api("/api/power"); } catch (e) { return; }
  const c = p.currency, money = v => v == null ? "–" : c + (v < 10 ? v.toFixed(2) : v.toFixed(0));
  $("pNow").textContent = `price now ${c}${p.price_now.toFixed(3)}/kWh`;
  const tile = (label, x) => `<div class="card"><h2>${label}</h2><div class="big">${money(x.cost)}</div><div class="muted small">${x.kwh.toFixed(1)} kWh</div></div>`;
  $("pTotals").innerHTML = tile("Today", p.today) + tile("This week", p.week) + tile("This month", p.month) + tile("Total ever", p.total) +
    `<div class="card"><h2>Per file</h2><div class="big">${money(p.per_movie_avg)}</div><div class="muted small">average</div></div>`;
  const max = Math.max(0.01, ...p.days.map(d => d.cost));
  $("pDays").innerHTML = p.days.map(d => `<div title="${esc(d.day)}: ${money(d.cost)}, ${d.kwh.toFixed(1)} kWh" style="height:${100*d.cost/max}%"></div>`).join("");
  $("pDaysLbl").textContent = p.days.length ? `${p.days[0].day} → ${p.days[p.days.length-1].day} · highest ${money(max)}` : "No data yet.";
  $("pFiles").innerHTML = p.files.map(f => `<tr><td class="name">${esc(f.name)}${f.estimated ? '<span class="tag">estimated</span>' : ""}</td>
      <td class="muted small">${esc(f.worker)}</td><td class="num">${f.kwh.toFixed(2)}</td><td class="num">${c}${f.cost.toFixed(2)}</td></tr>`).join("")
    || `<tr><td colspan="4" class="muted">Measuring starts with the current encode.</td></tr>`;
  const aw = Object.entries(p.avg_watts).filter(([, v]) => v).map(([k, v]) => `${k} ${v} W`).join(", ");
  $("pNote").textContent = (aw ? `Average draw while encoding: ${aw}. ` : "") +
    (p.estimated_files ? `${p.estimated_files} earlier file(s) are estimates. ` : "") + "Prices: Settings → Electricity.";
}

// ---- ask AI ----
let aiHistory = [];
function linkify(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(https?:\/\/[^\s<)\]]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
}
function addMsg(cls, html) { const d = document.createElement("div"); d.className = "msg " + cls; d.innerHTML = html; $("chat").appendChild(d); $("chat").scrollTop = 1e9; return d; }
async function askAi(q) {
  q = (q ?? $("aiQ").value).trim(); if (!q) return;
  $("aiQ").value = ""; $("aiSend").disabled = true;
  addMsg("user", esc(q));
  try {
    const {id} = await api("/api/ai/ask", {question: q, history: aiHistory, web: $("aiWeb").checked});
    let j;
    for (;;) {
      await new Promise(r => setTimeout(r, 1200));
      j = await api("/api/ai/job?id=" + id);
      $("aiStep").textContent = j.state === "running" ? j.step : "";
      if (j.state !== "running") break;
    }
    if (j.state === "error") throw new Error(j.error);
    let html = linkify(j.answer);
    if (j.sources?.length) html += `<div class="small muted" style="margin-top:8px">Sources:<br>` +
      j.sources.map((s, i) => `[${i+1}] <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title || s.url)}</a>`).join("<br>") + `</div>`;
    const m = addMsg("ai", html);
    if (j.rates) {
      const r = j.rates, b = document.createElement("div");
      b.style.marginTop = "10px";
      b.innerHTML = `<div class="small">Suggested prices${r.utility ? " for " + esc(r.utility) : ""}${r.plan ? " " + esc(r.plan) : ""}:<br>` +
        r.periods.map(p => `${esc(p.name)}: ${esc(r.currency)}${p.price}/kWh, ${esc(p.start)}–${esc(p.end)}, ${esc(p.days)}`).join("<br>") +
        `</div><button class="primary" style="margin-top:8px">Put these in the Electricity settings</button>`;
      b.querySelector("button").onclick = async () => {
        showTab("set"); showSection("power"); await loadSettings();
        $("eRates").innerHTML = ""; r.periods.forEach(rateRow);
        if (r.currency) $("eCur").value = r.currency;
        if (r.utility && !$("eUtility").value) $("eUtility").value = r.utility;
        if (r.plan && !$("ePlan").value) $("ePlan").value = r.plan;
        $("eRates").scrollIntoView({behavior: "smooth", block: "center"});
        toast("Prices filled in. Check them against your bill, then press Save.");
      };
      m.appendChild(b);
    }
    aiHistory.push({role: "user", content: q}, {role: "assistant", content: j.answer});
  } catch (e) { addMsg("ai", `<span class="err">${esc(e.message)}</span>`); $("aiStep").textContent = ""; }
  $("aiSend").disabled = false;
}
$("aiSend").onclick = () => askAi();
$("aiQ").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); askAi(); } });
$("aiClear").onclick = () => { aiHistory = []; $("chat").innerHTML = ""; addMsg("ai", "New conversation. What would you like to know?"); };

// ---- machines & GPUs ----
let machInfo = null, lastWorkers = [];
const detected = {};   // machine id -> GPU list
function workerButtons(w) {
  if (!w) return "";
  return `<span class="pill ${w.state}">${w.state}</span>
    ${w.state === "stopped" ? `<button class="primary" data-w="${w.name}" data-a="start">Start</button>` : ""}
    ${w.state === "paused" ? `<button class="primary" data-w="${w.name}" data-a="resume">Resume</button>` : ""}
    ${["running","idle"].includes(w.state) ? `<button data-w="${w.name}" data-a="pause">Pause</button>` : ""}
    ${w.state !== "stopped" && !w.stop_after ? `<button data-w="${w.name}" data-a="stop-after">Stop after this file</button>` : ""}
    ${w.state !== "stopped" ? `<button class="danger" data-w="${w.name}" data-a="stop" data-confirm="Stop ${esc(w.card)} now? Its current file restarts next time.">Stop</button>` : ""}`;
}
function renderWorkerControls(workers) {
  lastWorkers = workers;
  document.querySelectorAll("[data-wctl]").forEach(el => { el.innerHTML = workerButtons(workers.find(w => w.name === el.dataset.wctl)); });
}
async function loadMachines() {
  try { machInfo = await api("/api/machines"); } catch (e) { return; }
  renderMachines(); renderSshHelp();
  $("eXtra").innerHTML = machInfo.workers.map(w => `<label>${esc(w.label)}<input type="number" min="0" max="1000" data-xw="${esc(w.id)}" value="${w.extra_watts}"></label>`).join("");
}
function renderMachines() {
  const mi = machInfo;
  $("machList").innerHTML = mi.machines.map(m => {
    const gpus = detected[m.id];
    const workers = mi.workers.filter(w => w.machine === m.id && !w.cpu);   // GPU workers (the CPU one has its own row)
    let rows;
    if (gpus) {
      rows = gpus.map(g => {
        const w = workers.find(w => w.gpu_uuid === g.uuid);
        return `<div class="gpurow"><input type="checkbox" data-gpu="${esc(m.id)}|${esc(g.uuid)}" ${w ? "checked" : ""}>
          <span><b>${esc(g.name)}</b> <span class="muted small">GPU ${esc(g.index)} · ${Math.round(g.memory_mib/1024)} GB${w ? " · worker " + esc(w.id) : ""}</span></span>
          <span class="btns" style="margin:0" ${w ? `data-wctl="${esc(w.id)}"` : ""}></span></div>` +
          (w ? workerExtras(w) : "");
      }).join("");
      // workers with no GPU chosen yet can pick one
      workers.filter(w => !w.gpu_uuid).forEach(w => {
        rows += `<div class="gpurow"><span></span><span>Worker <b>${esc(w.id)}</b> has no GPU chosen: it uses the first GPU there.
          <select data-setgpu="${esc(w.id)}"><option value="">Choose GPU…</option>${gpus.filter(g => !g.worker).map(g => `<option value="${esc(g.uuid)}">${esc(g.name)} (GPU ${esc(g.index)})</option>`).join("")}</select></span>
          <span class="btns" style="margin:0" data-wctl="${esc(w.id)}"></span></div>` + workerExtras(w);
      });
    } else {
      rows = workers.map(w => `<div class="gpurow"><input type="checkbox" checked disabled title="Detect GPUs to change">
          <span><b>${esc(w.label)}</b> <span class="muted small">worker ${esc(w.id)}${w.gpu_uuid ? "" : " · first GPU on the machine"}</span></span>
          <span class="btns" style="margin:0" data-wctl="${esc(w.id)}"></span></div>` + workerExtras(w)).join("") ||
        `<div class="muted small">No GPUs used yet. Press Detect GPUs.</div>`;
    }
    if (m.type === "local") rows += cpuWorkerRow(mi.workers.find(w => w.cpu && w.machine === m.id));
    return `<div class="mach"><div class="row"><span><b>${esc(m.name)}</b> <span class="muted small">${m.type === "ssh" ? esc(m.user + "@" + m.host + ":" + m.port + " · scratch " + m.tmp) : "this PC"}</span></span>
      <span class="btns" style="margin:0"><button data-mtest="${esc(m.id)}">Test</button><button data-mdetect="${esc(m.id)}">Detect GPUs</button>
      ${m.type === "ssh" ? `<button data-medit="${esc(m.id)}">Edit</button><button class="danger" data-mremove="${esc(m.id)}">Remove</button>` : ""}</span></div>
      <div>${rows}</div><div class="small" id="mres-${esc(m.id)}"></div></div>`;
  }).join("");
  renderWorkerControls(lastWorkers);
}
// The CPU-only music worker (1.46.0): one tick box on this PC. With it, music is encoded on the processor
// by a worker of its own, and the GPU workers keep to movies and TV.
function cpuWorkerRow(w) {
  return `<div class="gpurow"><input type="checkbox" data-cpuw="1" ${w ? "checked" : ""}>
    <span><b>CPU worker for music</b> <span class="muted small">no graphics card · encodes only music, so the GPUs keep to movies and TV${w ? " · worker " + esc(w.id) : ""}</span></span>
    <span class="btns" style="margin:0" ${w ? `data-wctl="${esc(w.id)}"` : ""}></span></div>` + (w ? workerExtras(w) : "");
}
function workerExtras(w) {
  return `<div class="small muted" style="margin:-4px 0 6px 28px"><label class="check" style="display:inline-flex !important"><input type="checkbox" data-auto="${esc(w.id)}" ${w.autostart ? "checked" : ""}> start automatically at boot</label></div>`;
}
function showChecks(el, checks) {
  el.innerHTML = checks.map(c => `<div class="${c.ok ? "chk-ok" : "chk-bad"}">${c.ok ? "✓" : "✗"} ${esc(c.name)}: <span class="muted">${esc(c.detail)}</span></div>`).join("");
}
function renderSshHelp() {
  const mi = machInfo, user = $("nUser").value || "macenc", tmp = $("nTmp").value || "/mnt/fast/macenc";
  const pub = mi.app_pubkey || "(press “Create / show macenc's SSH key” first, then this shows the key)";
  $("sshHelp").innerHTML = `
    <b>1. On the other machine</b>, open a terminal. Install the SSH server and ffmpeg, and check the NVIDIA driver works:
    <pre class="cmd">sudo apt install openssh-server ffmpeg
nvidia-smi
ffmpeg -hide_banner -encoders | grep hevc_nvenc</pre>
    <b>2. Create a user just for macenc</b> (no password needed), allowed to use the GPU:
    <pre class="cmd">sudo adduser --disabled-password --gecos "" ${esc(user)}
sudo usermod -aG video,render ${esc(user)}</pre>
    <b>3. Make the scratch folder</b> on a fast drive with room for two movies (about 50 GB):
    <pre class="cmd">sudo mkdir -p ${esc(tmp)} && sudo chown ${esc(user)}: ${esc(tmp)}</pre>
    <b>4. Let macenc log in with its SSH key.</b> On this page press “Create / show macenc's SSH key”, then on the other machine run:
    <pre class="cmd">sudo -u ${esc(user)} mkdir -p /home/${esc(user)}/.ssh
echo '${esc(pub)}' | sudo -u ${esc(user)} tee -a /home/${esc(user)}/.ssh/authorized_keys
sudo chmod 700 /home/${esc(user)}/.ssh && sudo chmod 600 /home/${esc(user)}/.ssh/authorized_keys</pre>
    If the user has a password and SSH password logins are allowed, you can instead use “Install key with password” below, or run this on this PC:
    <pre class="cmd">ssh-copy-id -i ${esc(mi.app_key)}.pub -p ${esc($("nPort").value || 22)} ${esc(user)}@${esc($("nHost").value || "ADDRESS")}</pre>
    <b>Using your own key instead:</b> make one on this PC with <code>ssh-keygen -t ed25519 -f ~/.ssh/macenc_${esc(($("nName").value || "newpc").toLowerCase().replace(/[^a-z0-9]+/g, "_"))}</code>, copy its <code>.pub</code> to the other machine the same way, and put the key's path in “SSH key on this PC”.<br>
    <b>5.</b> Fill in the form, press <b>Test connection</b> (all lines should be ✓), <b>Save machine</b>, then <b>Detect GPUs</b> and tick the cards to use.`;
}
["nUser","nTmp","nHost","nPort","nName"].forEach(id => $(id).addEventListener("input", () => machInfo && renderSshHelp()));
const machForm = () => ({id: $("nId").value || undefined, name: $("nName").value, host: $("nHost").value, port: $("nPort").value,
  user: $("nUser").value, tmp: $("nTmp").value, key: $("nKey").value});
$("nMakeKey").onclick = () => busy($("nMakeKey"), async () => {
  const r = await api("/api/ssh/key", {}); await loadMachines();
  $("nPub").innerHTML = `<div class="help">macenc's public key (safe to share; it goes in authorized_keys on the other machine):</div><pre class="cmd">${esc(r.pubkey)}</pre>`;
  return r.message;
});
$("nTest").onclick = () => busy($("nTest"), async () => { const r = await api("/api/machines/test", machForm()); showChecks($("nResult"), r.checks);
  return r.checks.every(c => c.ok) ? "All checks passed." : "Some checks failed: see the list."; });
$("nSave").onclick = () => busy($("nSave"), async () => { const r = await api("/api/machines/save", machForm());
  $("nId").value = ""; ["nName","nHost","nUser","nTmp","nKey","nPass"].forEach(i => $(i).value = ""); $("nPort").value = 22;
  $("addMach").open = false; await loadMachines(); return r.message; });
$("nInstall").onclick = () => busy($("nInstall"), async () => { const r = await api("/api/machines/install-key",
  {host: $("nHost").value, port: $("nPort").value, user: $("nUser").value, password: $("nPass").value}); $("nPass").value = ""; return r.message; });
document.addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.mtest) busy(b, async () => { const r = await api("/api/machines/test", {machine: b.dataset.mtest});
    showChecks($("mres-" + b.dataset.mtest), r.checks); return r.checks.every(c => c.ok) ? "All checks passed." : "Some checks failed."; });
  if (b.dataset.mdetect) busy(b, async () => { detected[b.dataset.mdetect] = (await api("/api/machines/detect", {machine: b.dataset.mdetect})).gpus;
    renderMachines(); return `Found ${detected[b.dataset.mdetect].length} GPU(s).`; });
  if (b.dataset.mremove && confirm("Remove this machine from macenc?")) busy(b, async () => { const m = (await api("/api/machines/remove", {id: b.dataset.mremove})).message; await loadMachines(); return m; });
  if (b.dataset.medit) {
    const m = machInfo.machines.find(m => m.id === b.dataset.medit);
    $("nId").value = m.id; $("nName").value = m.name; $("nHost").value = m.host; $("nPort").value = m.port; $("nUser").value = m.user;
    $("nTmp").value = m.tmp; $("nKey").value = m.key === machInfo.app_key ? "" : m.key; $("addMach").open = true; renderSshHelp();
    $("addMach").scrollIntoView({behavior: "smooth"});
  }
});
document.addEventListener("click", e => {
  const b = e.target.closest("button[data-goto]"); if (!b) return;
  showTab("set");
  const sec = SECTIONS.find(s => s[3].includes(b.dataset.goto));
  if (sec && sec[0] === "encoding") showEncView(encView === "tv" && ENC_VIEWS.tv.includes(b.dataset.goto) ? "tv" : encViewOf(b.dataset.goto));
  else if (sec && sec[0] === "general") showGenView(genViewOf(b.dataset.goto));
  else if (sec) showSection(sec[0]);
  setTimeout(() => { const card = [...document.querySelectorAll("#setCards > .card")].find(c => cardTitle(c) === b.dataset.goto);
    card && card.scrollIntoView({behavior: "smooth", block: "start"}); }, 300);
});
document.addEventListener("change", async e => {
  const el = e.target;
  try {
    if (el.dataset.gpu) {
      const [machine, uuid] = el.dataset.gpu.split("|");
      const w = machInfo.workers.find(w => w.machine === machine && w.gpu_uuid === uuid);
      if (el.checked) {
        if (!confirm("Use this GPU for encoding? It becomes a worker you can start, pause and stop on its own.")) { el.checked = false; return; }
        toast((await api("/api/workers/add", {machine, gpu_uuid: uuid})).message);
      } else {
        if (!confirm(`Stop using this GPU (worker ${w.id})?`)) { el.checked = true; return; }
        toast((await api("/api/workers/remove", {id: w.id})).message);
      }
      detected[machine] = (await api("/api/machines/detect", {machine})).gpus;
      await loadMachines(); refresh();
      if (!$("wizTab").classList.contains("hidden")) wzGpus();
    } else if (el.dataset.cpuw) {
      if (!el.checked && !confirm("Remove the CPU music worker? This PC's GPU workers take music again.")) { el.checked = true; return; }
      toast((await api("/api/workers/cpu", {on: el.checked})).message);
      await loadMachines(); refresh();
    } else if (el.dataset.auto) {
      toast((await api("/api/workers/autostart", {id: el.dataset.auto, on: el.checked})).message);
    } else if (el.dataset.setgpu && el.value) {
      toast((await api("/api/workers/gpu", {id: el.dataset.setgpu, gpu_uuid: el.value})).message);
      const m = machInfo.workers.find(w => w.id === el.dataset.setgpu).machine;
      detected[m] = (await api("/api/machines/detect", {machine: m})).gpus; await loadMachines();
    }
  } catch (err) { toast(err.message); loadMachines(); }
});

start();
