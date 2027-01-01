// Simple view (features/simple.py, 1.66.0): one page in plain words, and "Try it first".
(() => {
  const CHOICES = [["quality", "Best picture", "For big screens. Bigger files, still much smaller than now."],
                   ["balanced", "Balanced", "Looks like the original on a TV. Right for most people."],
                   ["smaller", "Smallest files", "Saves the most space. Slightly softer up close."]];
  let info = null, status = null, finish = null, finishAt = 0, loading = false, answering = false, comparedFor = "";

  const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
  const simple = () => document.body.classList.contains("simple-mode");
  const isOpen = () => !$("simpleTab").classList.contains("hidden");
  function timeLeft(seconds) {
    if (seconds == null) return "";
    const minutes = Math.round(seconds / 60);
    return minutes < 2 ? "almost done" : minutes < 90 ? `about ${minutes} minutes left` : `about ${Math.round(minutes / 60)} hours left`;
  }
  function wholeLibrary() {
    if (!finish) return "";
    return finish.days < 1 ? "Your library should be done today." : finish.days < 2 ? "Your library should be done tomorrow."
      : `Your library should be done in about ${Math.round(finish.days)} days.`;
  }
  const big = (action, text, primary = true) => `<button type="button" class="sm-big${primary ? " primary" : ""}" data-sm="${action}">${text}</button>`;

  // ---- the big card: what is going on, and the one or two things you can do about it ----
  function situation() {
    const workers = status.workers, trial = info.trial?.state, scan = status.rescan || {};
    const waiting = status.backlog_count + status.queue.length, done = status.summary.done;
    const tryText = waiting > 3 ? "Try 3 files first" : "Try it first";
    const busy = workers.filter(w => w.current && w.state !== "paused"), paused = workers.filter(w => w.state === "paused");
    const stopped = workers.every(w => w.state === "stopped"), held = workers.find(w => w.held);
    if (!info.folders) return {title: "Let's set up macenc", text: "Tell macenc where your movies and shows are.", buttons: big("setup", "Set up")};
    if (!workers.length) return {title: "Pick your graphics card", text: "macenc uses it to make your files smaller.", buttons: big("setup", "Open setup")};
    if (trial === "review") return {title: "Your test files are ready", text: "Compare them below. Nothing else is touched until you answer.", buttons: ""};
    if (trial === "held") return {title: "Your originals are back", text: "Pick a picture setting below, then try again. Nothing is changed until you do.",
      buttons: big("try", "Try again") + big("good", "Skip the test and do everything", false)};
    if (scan.running) return {title: "Looking through your library…", text: scan.total ? `${(scan.files || 0).toLocaleString()} of ${plural(scan.total, "file")}` : "", percent: scan.total ? 100 * scan.files / scan.total : 0, buttons: ""};
    if (held) return {title: "Taking a short break", text: `${held.held}. It carries on by itself.`, buttons: ""};
    if (busy.length) {
      return {title: trial ? "Trying a few files first" : "Making your files smaller",
        text: trial ? "You'll see before and after pictures here when they're done." : wholeLibrary(), now: busy, buttons: big("pause", "Pause", false)};
    }
    if (paused.length) return {title: "Paused", text: trial ? "The test files aren't done yet." : `${plural(waiting, "file")} still to go.`, buttons: big("start", "Carry on")};
    if (stopped && trial) return {title: "The test isn't done yet", text: "Press start to finish it.", buttons: big("start", "Start")};
    if (!waiting) return info.scanned ? {title: "All done", text: "Everything worth shrinking has been done. New files are picked up by themselves.", buttons: stopped ? big("start", "Start watching for new files", false) : ""}
      : {title: "Find files to shrink", text: "macenc looks through your folders. This changes nothing.", buttons: big("scan", "Look through my library")};
    if (stopped && !done) return {title: "Ready when you are", text: `${plural(waiting, "file")} can be made smaller. ${tryText === "Try it first" ? "See if you like the result first; you can undo it." : "Try three first, and see if you like the result. You can undo it."}`,
      buttons: big("try", tryText) + big("start", "Do everything", false)};
    if (stopped) return {title: "Stopped", text: `${plural(waiting, "file")} still to go.`, buttons: big("start", "Start") + big("try", tryText, false)};
    if (workers.some(w => w.state === "offline")) return {title: "Waiting for the other computer", text: "It can't be reached right now. macenc keeps trying.", buttons: ""};
    return {title: "Getting the next file ready…", text: trial ? "The test starts in a moment." : `${plural(waiting, "file")} still to go.`, buttons: ""};
  }
  function nowHtml(worker) {
    const c = worker.current, t = niceTitle(c.name);
    const step = {upload: "Copying the file", download: "Copying it back", check: "Checking the picture", pictures: "Saving before and after pictures"}[c.phase];
    return `<div class="sm-now">${c.poster ? `<img alt="" src="${posterUrl(c.poster, "medium")}" data-onerror="remove">` : ""}
      <div><b>${esc(t.title)}</b>${t.sub ? `<div class="muted small">${esc(t.sub)}</div>` : ""}
        <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(c.percent || 0)}"><div style="width:${step ? 100 : c.percent || 0}%"></div></div>
        <div class="small">${step ? step + "…" : `${Math.round(c.percent || 0)}%${c.eta != null ? " · " + timeLeft(c.eta) : ""}`}</div></div></div>`;
  }
  function renderMain() {
    const s = situation(), t = status.summary, saved = Math.max(0, t.before - t.after);
    setHtml($("smMain"), `${t.done ? `<div class="sm-saved"><span>You've saved</span><strong>${mb(saved)}</strong><span>on ${plural(t.done, "file")}</span></div>` : ""}
      <div class="sm-do"><h1>${esc(s.title)}</h1><p>${esc(s.text)}</p>${(s.now || []).map(nowHtml).join("")}
        ${s.percent != null ? `<div class="bar"><div style="width:${s.percent}%"></div></div>` : ""}
        ${s.buttons ? `<div class="sm-buttons">${s.buttons}</div>` : ""}</div>`);
  }

  // ---- Try it first ----
  function renderTrial() {
    const box = $("smTrial"), trial = info.trial;
    box.classList.toggle("hidden", !trial || trial.state === "held");
    if (!trial || trial.state === "held") { box._html = null; box.innerHTML = ""; comparedFor = ""; return; }
    const review = trial.state === "review", done = trial.files.filter(f => f.status === "done");
    const words = f => f.status === "done" ? `${mb(f.before)} → <b>${mb(f.after)}</b> (${Math.round(100 * (1 - f.after / f.before))}% smaller)`
      : f.status === "working" ? "Working on it…" : f.status === "waiting" ? "Next up" : `Left as it was: ${esc(f.reason || "not worth changing")}`;
    const noUndo = done.filter(f => !f.undo);
    setHtml(box, `${trial.files.map((f, i) => { const t = niceTitle(f.name); return `<article class="card sm-file">
        <div class="sm-filehead"><div><b>${esc(t.title)}</b>${t.sub ? ` <span class="muted small">${esc(t.sub)}</span>` : ""}</div><div>${words(f)}</div></div>
        ${f.status === "done" ? `<div data-sm-compare="${i}"></div>` : ""}</article>`; }).join("")}
      ${review ? `<div class="card sm-answer"><h2>${done.length ? "Happy with these?" : "These files were left as they were"}</h2>
        <p>${done.length ? "“Looks good” carries on with the rest of your library. “Undo” puts your originals back." : "They wouldn't get smaller. You can try others, or carry on with your library."}</p>
        ${noUndo.length ? `<p class="err">No original was kept for ${noUndo.map(f => esc(niceTitle(f.name).title)).join(", ")}, so that can't be undone.</p>` : ""}
        <div class="sm-buttons">${big("good", done.length ? "Looks good" : "Carry on")}${done.length ? big("undo", "Undo", false) : ""}</div></div>` : ""}`);
    const key = done.map(f => f.final + f.after).join("|");
    if (key !== comparedFor || (done.length && !box.querySelector(".sm-seen"))) { comparedFor = key; comparePictures(trial.files); }
  }
  // the same slider as on the details page (its styles and the sliding live in features/details.*)
  async function comparePictures(files) {
    for (const [i, f] of files.entries()) {
      if (f.status !== "done") continue;
      const c = await api("/api/compare?path=" + encodeURIComponent(f.final)).catch(() => null);
      const place = document.querySelector(`[data-sm-compare="${i}"]`); if (!place) return;
      place.className = "sm-seen";
      if (!c?.found) { place.innerHTML = `<p class="muted small">No pictures could be made for this file. Play it to check it.</p>`; continue; }
      const middle = c.moments[Math.floor(c.moments.length / 2)], pic = which => `/api/compare/picture?key=${c.key}&n=${middle.n}&which=${which}`;
      place.innerHTML = `<div class="cmp" data-key="${esc(c.key)}"><div class="cmp-view"><img class="cmp-a" alt="Before" src="${pic("a")}"><img class="cmp-b" alt="After" src="${pic("b")}">
          <div class="cmp-line"></div><span class="cmp-label l">Before</span><span class="cmp-label r">After</span></div>
        <input type="range" class="cmp-range" min="0" max="100" value="50" aria-label="Slide between before and after">
        <div class="btns">${c.moments.map((m, n) => `<button type="button" data-moment="${m.n}" class="${m.n === middle.n ? "on" : ""}">Scene ${n + 1}</button>`).join("")}</div></div>`;
    }
  }

  // ---- picture choice, finished files, originals ----
  function renderRest() {
    setHtml($("smChoices"), CHOICES.map(([key, label, about]) => `<button type="button" role="radio" aria-checked="${info.picture === key}" class="sm-choice${info.picture === key ? " on" : ""}" data-sm-picture="${key}">
      <b>${label}</b><span>${about}</span></button>`).join(""));
    $("smPictureNote").textContent = info.picture === "custom" ? "You're using your own numbers from Advanced. Picking one of these replaces them."
      : "Used from the next file on. Finished files stay as they are.";
    const recent = status.summary.recent.slice(0, 5), show = recent.length && !info.trial;
    $("smRecent").classList.toggle("hidden", !show);
    if (show) setHtml($("smRecentList"), recent.map(r => { const t = niceTitle(r.name), id = info.keep.undo[r.file];
      return `<div class="sm-row"><div><b>${esc(t.title)}</b>${t.sub ? `<div class="muted small">${esc(t.sub)}</div>` : ""}</div>
        <div class="small">${mb(r.before)} → ${mb(r.after)}</div>${id ? `<button type="button" data-sm-undo="${esc(id)}" data-name="${esc(t.title)}">Undo</button>` : ""}</div>`; }).join(""));
    const keep = info.keep;
    $("smKeep").classList.toggle("hidden", !status.summary.done && !keep.on);
    $("smKeepTitle").textContent = keep.on ? `Originals are kept for ${plural(keep.days, "day")}` : "Originals are deleted once the new file is checked";
    $("smKeepText").textContent = keep.files ? `${plural(keep.files, "original")} still take up ${mb(keep.bytes)}. That space comes free as they're deleted.`
      : keep.on ? "You can undo a file until then. The space comes free when its original is deleted." : "Keep them for a while if you want to be able to undo.";
    $("smKeepBtn").classList.toggle("hidden", keep.on);
  }

  function render() {
    if (!status || !info || !isOpen()) return;
    renderMain(); renderTrial(); renderRest();
  }
  async function load() {
    if (loading) return;
    loading = true;
    try {
      info = await api("/api/simple");
      if (Date.now() - finishAt > 60000) { finishAt = Date.now(); finish = (await api("/api/history")).finish; }
      render();
    } catch (e) { if (!info) $("smMain").textContent = e.message; }
    finally { loading = false; }
  }
  // the full dashboard must say why it isn't encoding while a trial waits for an answer
  function banner(d) {
    let card = $("smBanner");
    if (!d.trial || simple()) { card?.remove(); return; }
    if (!card) { card = document.createElement("section"); card.id = "smBanner"; card.className = "card sm-banner"; $("dash").prepend(card); }
    setHtml(card, `<div><b>Try it first is on</b><div class="muted small">${d.trial === "held" ? "The test was undone. Nothing is encoded until you decide." : "Only the test files are encoded. The rest waits for your answer."}</div></div><button type="button" data-sm="open">Show</button>`);
  }

  async function allWorkers(wanted) {
    const problems = [];
    for (const w of status.workers) {
      const action = wanted === "pause" ? (["running", "idle"].includes(w.state) ? "pause" : null) : w.state === "stopped" ? "start" : "resume";
      if (!action) continue;
      try { await api("/api/worker", {worker: w.name, action}); } catch (e) { problems.push(e.message); }
    }
    if (problems.length) throw new Error(problems[0]);
  }
  const actions = {
    setup: () => showTab("wiz"), open: () => showTab("simple"),
    scan: async () => (await api("/api/scan/full", {})) && "Looking through your library.",
    start: async () => { await allWorkers("start"); return "Started."; },
    pause: async () => { await allWorkers("pause"); return "Paused."; },
    try: async () => { const m = (await api("/api/simple/try", {})).message; await allWorkers("start"); return m; },
    good: async () => { const m = (await api("/api/simple/answer", {good: true})).message; await allWorkers("start"); return m; },
    undo: async () => (await api("/api/simple/answer", {good: false})).message,
  };
  async function act(button, work) {
    if (answering) return;
    answering = true; button.disabled = true;
    try { const message = await work(); if (message) toast(message); } catch (e) { toast(e.message); }
    answering = false; button.disabled = false;
    await refresh(); await load();
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.sm) act(b, actions[b.dataset.sm]);
    else if (b.dataset.smPicture) act(b, async () => (await api("/api/simple/picture", {choice: b.dataset.smPicture})).message);
    else if (b.dataset.smUndo) {
      if (confirm(`Put the original of “${b.dataset.name}” back? macenc then leaves that file alone.`))
        act(b, async () => (await api("/api/originals/restore", {id: b.dataset.smUndo})).message);
    }
  });
  $("smKeepBtn").onclick = e => act(e.currentTarget, async () => { await api("/api/settings", {keep_originals: {enabled: true}}); return "Originals are kept from now on."; });

  // ---- switching between the two views ----
  const toggle = document.createElement("button");
  toggle.type = "button"; toggle.id = "smToggle"; toggle.className = "sm-toggle";
  document.querySelector("header .right").prepend(toggle);
  const label = () => { toggle.textContent = simple() ? "Advanced" : "Simple view"; };
  toggle.onclick = async () => {
    const view = simple() ? "advanced" : "simple";
    try {
      const message = (await api("/api/simple/view", {view})).message;
      document.body.classList.toggle("simple-mode", view === "simple"); label();
      showTab(view === "simple" ? "simple" : "dash"); toast(message); refresh();
    } catch (e) { toast(e.message); }
  };
  label();

  document.addEventListener("macenc:status", e => { status = e.detail; banner(status); if (isOpen()) { render(); load(); } });
  macenc.tab("simple", {open() { render(); load(); }});
  if (simple() && !$("dash").classList.contains("hidden")) showTab("simple");
})();
