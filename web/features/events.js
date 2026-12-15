// Notifications (features/events.py): the bell in the top bar, browser notifications, and the app manifest.
(() => {
  // installable app: the manifest and the colour of the phone's status bar
  document.head.insertAdjacentHTML("beforeend", `<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#08090c">`);

  const SEEN = "macenc.events.seen", POPUPS = "macenc.events.popups";
  const wrap = document.createElement("div");
  wrap.className = "ev-wrap";
  wrap.innerHTML = `<button class="ev-bell" id="evBell" aria-haspopup="dialog" aria-expanded="false" title="Notifications" aria-label="Notifications">
      <span aria-hidden="true">🔔</span><span class="ev-count hidden" id="evCount"></span></button>
    <div class="ev-panel hidden" id="evPanel" role="dialog" aria-label="Notifications">
      <div class="ev-head"><b>Notifications</b>
        <button id="evPopups" class="ev-small" title="Show new ones as notifications from your browser while the dashboard is open"></button>
        <button id="evTest" class="ev-small">Send a test</button></div>
      <div id="evList" class="ev-list"></div></div>`;
  document.querySelector("header .right").prepend(wrap);
  let items = [], firstLoad = true;

  const seenAt = () => +(localStorage.getItem(SEEN) || 0);
  const icon = level => ({bad: "⛔", warn: "⚠️", good: "✅", info: "ℹ️"}[level] || "•");
  function draw() {
    const unread = items.filter(item => item.at > seenAt()).length;
    $("evCount").textContent = unread > 99 ? "99+" : unread;
    $("evCount").classList.toggle("hidden", !unread);
    $("evPopups").textContent = localStorage.getItem(POPUPS) === "1" ? "Pop-ups: on" : "Pop-ups: off";
    $("evList").innerHTML = items.length ? items.slice(0, 60).map(item => `<div class="ev-item ${esc(item.level)}${item.at > seenAt() ? " new" : ""}"
        ${item.file ? detailsFor(item.file) : ""}>
        <span class="ev-icon">${icon(item.level)}</span>
        <div><div class="tt">${esc(item.title)}</div>${item.text ? `<div class="sm">${esc(item.text)}</div>` : ""}
          <div class="sm">${esc(fromNow(item.at))}</div></div></div>`).join("")
      : `<div class="muted small" style="padding:14px">Nothing yet. Finished encodes and problems show up here.</div>`;
  }
  function popUp(newItems) {
    if (localStorage.getItem(POPUPS) !== "1" || !("Notification" in window) || Notification.permission !== "granted") return;
    for (const item of newItems.slice(0, 3))
      new Notification(item.title, {body: item.text || "", icon: "/brand/icon-180.png", tag: item.id});
  }
  async function refresh() {
    const answer = await api("/api/events").catch(() => null); if (!answer) return;
    const known = new Set(items.map(item => item.id));
    const fresh = answer.items.filter(item => !known.has(item.id));
    items = answer.items;
    if (!firstLoad) popUp(fresh.filter(item => item.level !== "good" || item.kind === "done"));
    firstLoad = false; draw();
  }
  function openPanel(open) {
    $("evPanel").classList.toggle("hidden", !open); $("evBell").setAttribute("aria-expanded", open ? "true" : "false");
    if (!open && items.length) { localStorage.setItem(SEEN, String(items[0].at)); draw(); }   // closing marks them seen
  }
  $("evBell").onclick = e => { e.stopPropagation(); openPanel($("evPanel").classList.contains("hidden")); };
  document.addEventListener("click", e => { if (!e.target.closest(".ev-wrap") && !$("evPanel").classList.contains("hidden")) openPanel(false); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("evPanel").classList.contains("hidden")) openPanel(false); });
  $("evPanel").addEventListener("click", e => { if (e.target.closest("[data-details]")) openPanel(false); });
  $("evTest").onclick = async () => { try { toast((await api("/api/events/test", {})).message); refresh(); } catch (err) { toast(err.message); } };
  $("evPopups").onclick = async () => {
    if (localStorage.getItem(POPUPS) === "1") localStorage.setItem(POPUPS, "0");
    else if (!("Notification" in window)) return toast("This browser can't show notifications.");
    else if (await Notification.requestPermission() === "granted") localStorage.setItem(POPUPS, "1");
    else toast("The browser didn't allow notifications (it needs https, or this PC itself).");
    draw();
  };
  refresh();
  setInterval(refresh, 30000);
})();
