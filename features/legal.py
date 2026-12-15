"""Privacy, cookies and terms (1.35.0): one public page, /legal, that anyone can read before logging in.

Also at /privacy, /cookies and /terms (the same page, opened at that part). The text is in
web/features/legal-page.html; {{name}} parts are filled in here from Settings → General → Privacy & terms:
who runs this copy of macenc, how to reach them, and optional house rules.

The page says what this app really stores and sends (see the cookie list in index.html: CONSENT_KEY and
PREFERENCE_KEYS). If you add a cookie, a browser-storage key or an outside service, add it to the page too.
"""
import html, time

from macenc_features import Feature, Raw

UPDATED = "15 December 2026"          # change when the page's text changes


def page(query, logged_in, headers):
    import macenc_core as core
    cfg = core.load_config()
    legal = cfg.get("legal") or {}
    operator = legal.get("operator") or cfg["about"].get("owner") or ""
    contact = legal.get("contact") or ""
    rules = legal.get("house_rules") or ""
    template = (core.APP / "web" / "features" / "legal-page.html").read_text()
    values = {
        "operator": html.escape(operator) if operator else "the person who runs this server",
        "operator_short": html.escape(operator) if operator else "the operator",
        "contact": (f"Contact: <b>{html.escape(contact)}</b>." if contact
                    else "Ask the person who gave you your login (no contact has been set in Settings)."),
        "rules": (f"<h3>House rules</h3><p>{html.escape(rules)}</p>" if rules else ""),
        "updated": UPDATED, "version": core.VERSION, "year": time.strftime("%Y"),
        "back": "Back to the dashboard" if logged_in else "Back to log in",
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return 200, Raw(template.encode(), "text/html", [("Cache-Control", "no-store")])


def info(query, logged_in, headers):
    """GET /api/legal (public): the name for the footer's © line."""
    import macenc_core as core
    cfg = core.load_config()
    return {"operator": (cfg.get("legal") or {}).get("operator") or cfg["about"].get("owner") or ""}


FEATURE = Feature(
    name="legal", title="Privacy & terms",
    description=("The Privacy, Cookies and Terms page (link in the footer, also on the login page). It says plainly "
                 "what this app stores and sends. Fill in who runs it and how people can reach you; that's "
                 "what EU privacy law (GDPR) asks for when other people use your dashboard."),
    settings="legal", defaults={"operator": "", "contact": "", "house_rules": ""},
    fields=[
        {"key": "operator", "type": "text", "label": "Who runs this macenc",
         "placeholder": "e.g. Mac's home server", "help": "Empty: the name from Settings → General → About is used."},
        {"key": "contact", "type": "text", "label": "How to reach you (email or other)",
         "placeholder": "e.g. you@example.com", "help": "Shown on the public page, so people can ask about their data."},
        {"key": "house_rules", "type": "text", "label": "House rules (optional)",
         "placeholder": "e.g. Family only. Ask before changing settings."},
    ],
    settings_page="general",
    public_get={"/legal": page, "/privacy": page, "/cookies": page, "/terms": page, "/api/legal": info},
)
