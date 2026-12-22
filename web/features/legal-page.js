// Tabs: show only the section the address asks for (/privacy, /cookies, /terms or #…)
  const parts = ["privacy", "cookies", "terms"];
  const sections = [...document.querySelectorAll("section[data-section]")];
  const tabs = [...document.querySelectorAll("nav.jump a")];
  const show = part => {
    const id = parts.includes(part) ? part : "privacy";
    sections.forEach(s => s.hidden = s.dataset.section !== id);
    tabs.forEach(a => {
      const on = a.dataset.part === id;
      a.classList.toggle("on", on);
      a.setAttribute("aria-current", on ? "page" : "false");
    });
    if (id !== "privacy") history.replaceState(null, "", "/" + id);
    else history.replaceState(null, "", location.pathname);
    window.scrollTo(0, 0);
  };
  const fromAddress = () => show(location.hash.slice(1) || location.pathname.slice(1));
  tabs.forEach(a => a.addEventListener("click", e => { e.preventDefault(); show(a.dataset.part); }));
  window.addEventListener("hashchange", fromAddress);
  fromAddress();
  // "Cookie settings": forget the choice, so the dashboard asks again
  document.getElementById("again").onclick = () => { localStorage.removeItem("macenc.consent"); location.href = "/"; };
