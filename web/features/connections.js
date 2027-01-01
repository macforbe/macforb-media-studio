// Key warnings (features/connections.py, 1.67.0): a message on Home when an app refuses macenc's key,
// and the Test buttons on the Bazarr and Lidarr cards.
(() => {
  const TESTS = {Bazarr: {app: "bazarr", url: "ff-bazarr-url", key: "ff-bazarr-api_key"},
                 Lidarr: {app: "lidarr", url: "ff-music-lidarr_url", key: "ff-music-api_key"}};
  let shown = "", asking = null;

  function draw(items) {
    const problems = items.filter(i => i.problem);
    const home = $(document.body.classList.contains("simple-mode") && $("simpleTab") ? "simpleTab" : "dash");
    let card = $("connWarn");
    if (!problems.length) { card?.remove(); shown = ""; return; }
    if (!card) { card = document.createElement("section"); card.id = "connWarn"; card.className = "card conn-warn"; card.setAttribute("role", "status"); }
    if (card.parentElement !== home) home.prepend(card);
    const html = problems.map(i => `<div class="conn-row"><div><b>${esc(i.title)}</b>
      <p class="muted small">${esc(i.text.replace("paste it here", "paste it into macenc"))} Encoding carries on. ${esc(i.without)}</p></div>
      <button type="button" class="primary" data-goto="${esc(i.card)}">Fix ${esc(i.name)}</button></div>`).join("") +
      `<button type="button" class="conn-again" data-conn-check>Check again</button>`;
    if (html !== shown) { card.innerHTML = html; shown = html; }
  }
  const refresh = (again = false) => asking ||= (again ? api("/api/connections/check", {}) : api("/api/connections"))
    .then(answer => { draw(answer.items); return answer.items; }).catch(() => null).finally(() => { asking = null; });

  // a Test button next to Save: it tests what's typed in, or what's saved when the key box is empty
  function addTests() {
    for (const card of document.querySelectorAll("[data-feature-card]")) {
      const test = TESTS[card.querySelector("h2")?.textContent];
      if (!test || card.querySelector("[data-conn-test]")) continue;
      card.querySelector("[data-feature-save]").insertAdjacentHTML("afterend", ` <button type="button" data-conn-test="${test.app}">Test</button>`);
      card.querySelector("[data-feature-save]").parentElement.insertAdjacentHTML("afterend", `<p class="conn-result small" role="status"></p>`);
    }
  }
  new MutationObserver(addTests).observe($("setCards"), {childList: true});
  addTests();

  document.addEventListener("click", async e => {
    const test = e.target.closest("[data-conn-test]"), again = e.target.closest("[data-conn-check]");
    if (test) {
      const where = Object.values(TESTS).find(t => t.app === test.dataset.connTest), line = test.closest(".card").querySelector(".conn-result");
      test.disabled = true; line.className = "conn-result small muted"; line.textContent = "Testing…";
      try {
        const answer = await api("/api/connections/test", {app: where.app, url: $(where.url).value, key: $(where.key).value});
        line.className = "conn-result small " + (answer.ok ? "conn-good" : "conn-bad");
        line.textContent = answer.message + (answer.ok && $(where.key).value ? " Click Save to keep this key." : "");
      } catch (err) { line.className = "conn-result small conn-bad"; line.textContent = err.message; }
      test.disabled = false;
    }
    if (again) {
      again.disabled = true;
      const items = await refresh(true);
      again.disabled = false;
      if (items && !items.some(i => i.problem)) toast("Everything is connected.");
    }
    // just saved one of these cards: say so at once if the new key doesn't work
    const save = e.target.closest('[data-feature-save="bazarr"], [data-feature-save="music"], [data-save="arr"], [data-save="plex"]');
    if (save) {
      const title = save.closest(".card").querySelector("h2")?.textContent;
      setTimeout(async () => {
        await asking;
        const bad = (await refresh() || []).filter(i => i.problem && i.card === title);
        if (bad.length) toast(`Saved, but ${bad.map(i => `${i.title}. ${i.text}`).join(" ")}`);
      }, 1500);
    }
    if (e.target.closest("#smToggle")) setTimeout(refresh, 1500);      // the message moves to the other Home page
  });
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 60000);
})();
