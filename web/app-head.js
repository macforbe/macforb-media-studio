/* Cookies & browser storage (1.35.0, EU cookie law). macenc has one cookie, macenc_session (needed to stay logged in,
   set by the server). Everything else it keeps in the browser is a preference (PREFERENCE_KEYS below) and is only
   saved after "Accept all" on the cookie notice. Until then, and after "Essential only", those keys live in memory
   for this page only: localStorage is wrapped here, so the rest of the code (and features/) needs no changes.
   A new key starting with "macenc." is a preference automatically; list it on the legal page (web/features/legal-page.html). */
const CONSENT_KEY = "macenc.consent";
const PREFERENCE_KEYS = ["macenc.section", "macenc.pm", "macenc.events.seen", "macenc.events.popups", "macenc.theme"];
(() => {
  const proto = Storage.prototype, real = {get: proto.getItem, set: proto.setItem, remove: proto.removeItem};
  const memory = new Map();
  let choice = null;
  try { choice = JSON.parse(real.get.call(localStorage, CONSENT_KEY) || "null"); } catch (e) { choice = null; }
  window.cookieChoice = choice;                       // null = not asked yet; {prefs: true|false, at}
  const held = (store, key) => store === localStorage && key !== CONSENT_KEY && String(key).startsWith("macenc.")
                               && window.cookieChoice?.prefs !== true;
  proto.getItem = function (key) { return held(this, key) ? (memory.has(key) ? memory.get(key) : null) : real.get.call(this, key); };
  proto.setItem = function (key, value) { if (held(this, key)) memory.set(key, String(value)); else real.set.call(this, key, value); };
  proto.removeItem = function (key) { if (held(this, key)) memory.delete(key); else real.remove.call(this, key); };
  const dropSaved = () => Object.keys(localStorage).filter(k => k.startsWith("macenc.") && k !== CONSENT_KEY)
                                                   .forEach(k => real.remove.call(localStorage, k));
  if (choice && choice.prefs === false) dropSaved();
  window.saveCookieChoice = prefs => {
    window.cookieChoice = {v: 1, prefs: !!prefs, at: new Date().toISOString()};
    real.set.call(localStorage, CONSENT_KEY, JSON.stringify(window.cookieChoice));
    if (prefs) memory.forEach((value, key) => real.set.call(localStorage, key, value));   // keep this visit's choices
    else dropSaved();
  };
})();
