// Smart pause (features/smart_pause.py, 1.68.0): says on Home why encoding waits, with "Encode anyway".
(() => {
  let shown = "";
  function draw(d) {
    const home = $(document.body.classList.contains("simple-mode") && $("simpleTab") ? "simpleTab" : "dash");
    let card = $("spCard");
    if (!d.holding.length && !d.skip_until) { card?.remove(); shown = ""; return; }
    if (!card) { card = document.createElement("section"); card.id = "spCard"; card.className = "card sp-card"; card.setAttribute("role", "status"); }
    if (card.parentElement !== home) home.prepend(card);
    const until = new Date(d.skip_until * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
    const html = d.skip_until
      ? `<div><b>Smart pause is off until ${esc(until)}</b><p class="muted small">Encoding carries on whatever else is running.</p></div>
         <button type="button" data-sp="back">Turn it back on</button>`
      : `<div><b>Encoding is making way</b>${d.holding.map(h => `<p class="muted small"><b>${esc(h.name)}:</b> ${esc(h.reason)}.</p>`).join("")}</div>
         <button type="button" data-sp="skip">Encode anyway</button>`;
    if (html !== shown) { card.innerHTML = html; shown = html; }
  }
  const refresh = () => api("/api/smart-pause").then(draw).catch(() => {});
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-sp]");
    if (b) busy(b, async () => { const m = (await api("/api/smart-pause/skip", {on: b.dataset.sp === "skip"})).message; await refresh(); return m; });
    if (e.target.closest('#smToggle, [data-feature-switch="smart_pause"]')) setTimeout(refresh, 1200);
  });
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 15000);
})();
