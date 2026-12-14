// New tab (feature "new", features/new.py): movies and TV shows Radarr/Sonarr brought in lately:
// downloading, waiting, encoding, done or skipped. Uses the page's helpers: $, esc, api, toast, gb, dur,
// shortDur, clockTime, fromNow, thumb.
let newData = null, newKind = "movies", newTimer = null;
const NEW_LABEL = {downloading: "Downloading", importing: "Copying in", waiting: "Waiting to encode", encoding: "Encoding now",
                   done: "Encoded", skipped: "Skipped", not_queued: "Not queued yet", gone: "File gone"};
function newEncoderCell(item) {
  const gpu = item.worker ? ` on ${esc(item.worker)}` : "";
  const takes = item.takes ? `takes about ${shortDur(item.takes)}` : "";
  switch (item.state) {
    case "encoding":
      return `<b>${item.percent != null ? item.percent + "%" : "Started"}</b>${gpu}<small>${item.takes ? "about " + shortDur(item.takes) + " left" : esc(item.detail)}</small>` +
             (item.percent != null ? `<div class="nw-bar"><span style="width:${item.percent}%"></span></div>` : "");
    case "waiting":
      if (!newData.running.length) return `Waiting<small>No GPU is running: start one on the Dashboard. ${takes}</small>`;
      return item.start ? `Starts ${fromNow(item.start)} <small>${clockTime(item.start)}${gpu} · ${takes}${item.position ? " · #" + item.position + " in the queue" : ""}</small>${item.detail ? `<small>${esc(item.detail)}</small>` : ""}`
                        : `Waiting<small>${esc(item.detail)}</small>`;
    case "downloading": case "importing":
      if (item.start) return `Encoder ${fromNow(item.start)}<small>about ${clockTime(item.start)} · ${takes}</small>`;
      if (item.wait_after != null) return `About ${shortDur(item.wait_after)} after the download<small>${takes}${item.state === "downloading" ? " · no finish time from qBittorrent yet" : ""}</small>`;
      return `After the download<small>The time shows once the size is known</small>`;
    case "done":
      return `${gb(item.before)} → ${gb(item.after)}<small>saved ${Math.round(100 - 100 * item.after / item.before)}%${item.finished ? " · " + clockTime(item.finished) : ""}</small>`;
    case "skipped":
      return `<small>${esc(skipReason(item.detail))}</small>`;
    default:
      return `<small>${esc(item.detail)}</small>`;
  }
}
function renderNew() {
  if (!newData) return;
  const items = newData[newKind] || [];
  const count = state => items.filter(i => i.state === state).length;
  const parts = [["downloading", "downloading"], ["waiting", "waiting"], ["encoding", "encoding"], ["done", "encoded"], ["skipped", "skipped"]]
    .map(([state, word]) => count(state) ? `${count(state)} ${word}` : "").filter(Boolean);
  $("newSum").textContent = items.length ? parts.join(" · ") : "";
  const errors = (newData.errors || []).map(e => `<section class="card"><b>Couldn't ask Radarr/Sonarr.</b> <span class="muted">${esc(e)}</span></section>`).join("");
  if (!items.length) {
    $("newList").innerHTML = errors + `<section class="card muted">Nothing new from ${newKind === "movies" ? "Radarr" : "Sonarr"} in the last ${newData.days} days.
      ${newKind === "movies" ? "Radarr" : "Sonarr"} is optional: set it up in Settings → Integrations, or add files with “Add files”.</section>`;
    return;
  }
  $("newList").innerHTML = errors + items.map(item => {
    const downloading = item.state === "downloading" || item.state === "importing";
    const second = downloading
      ? (item.size ? `${item.percent}% of ${gb(item.size)}` : "Size not known yet") + `${item.download_eta ? " · done " + clockTime(item.download_eta) : ""}<div class="nw-bar"><span style="width:${item.percent}%"></span></div>${item.detail ? `<small>${esc(item.detail)}</small>` : ""}`
      : `${gb(item.size)}${item.file ? `<small title="${esc(item.file)}">${esc(item.file.split("/").slice(-3, -1).filter(f => !/^(season|specials)/i.test(f)).pop() || "")}</small>` : ""}`;
    return `<section class="card nw-row">
      <div class="with-thumb"${item.details ? ` data-details="${esc(item.details)}"` : ""}>${thumb(item.poster, "mid")}<div><div class="nw-title">${esc(item.title)}</div>
        <small>${item.quality ? `<span class="tag">${esc(item.quality)}</span>` : ""}Added ${clockTime(item.added)} (${fromNow(item.added)})</small></div></div>
      <div><span class="pill ${item.state}">${NEW_LABEL[item.state] || esc(item.state)}</span><div style="margin-top:6px">${second}</div></div>
      <div>${newEncoderCell(item)}</div></section>`;
  }).join("");
}
async function loadNew() {
  try { newData = await api("/api/new?days=" + $("newDays").value); } catch (e) { return toast(e.message); }
  renderNew();
}
$("newMov").onclick = () => { newKind = "movies"; $("newMov").classList.add("on"); $("newTv").classList.remove("on"); renderNew(); };
$("newTv").onclick = () => { newKind = "tv"; $("newTv").classList.add("on"); $("newMov").classList.remove("on"); renderNew(); };
$("newDays").onchange = loadNew;
$("newRefresh").onclick = loadNew;

// Default look-back from Settings → Library → New tab (add it to the drop-down if it isn't one of the choices)
async function newDefaultDays() {
  if (newDaysSet) return;
  newDaysSet = true;
  let saved = settings;
  if (!saved) { try { saved = await api("/api/settings"); } catch (e) { return; } }
  const days = String(saved?.new_tab?.days || "");
  if (!days) return;
  if (![...$("newDays").options].some(o => o.value === days)) $("newDays").add(new Option(`Last ${days} days`, days));
  $("newDays").value = days;
}
let newDaysSet = false;
macenc.tab("new", {
  async open() {
    await newDefaultDays(); loadNew();
    clearInterval(newTimer); newTimer = setInterval(() => { if (!document.hidden) loadNew(); }, 30000);
  },
  close() { clearInterval(newTimer); },
});
