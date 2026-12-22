"""Privacy, cookies and terms (1.35.0): one public page, /legal, that anyone can read before logging in.

Also at /privacy, /cookies and /terms (the same page, opened at that part). The text is in
web/features/legal-page.html. Since 1.42.0 the page names the maker of macenc, Macforb Studio AI Development,
the same on every install, so someone who downloads macenc has ready-made pages and nothing to fill in.
The {{name}} parts are filled in here.

The page says what this app really stores and sends (see the cookie list in web/app-head.js: CONSENT_KEY and
PREFERENCE_KEYS). If you add a cookie, a browser-storage key or an outside service, add it to the page too.
"""
import time

from macenc_features import Feature, Raw

UPDATED = "19 December 2026"          # change when the page's text changes
MAKER = "Macforb Studio AI Development"
MAKER_EMAIL = "info@macforbe.com"


def page(query, logged_in, headers):
    import macenc_core as core
    template = (core.APP / "web" / "features" / "legal-page.html").read_text()
    values = {
        "maker": MAKER, "email": MAKER_EMAIL,
        "updated": UPDATED, "version": core.VERSION, "year": time.strftime("%Y"),
        "back": "Back to the dashboard" if logged_in else "Back to log in",
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return 200, Raw(template.encode(), "text/html", [("Cache-Control", "no-store")])


def info(query, logged_in, headers):
    """GET /api/legal (public): the name for the footer's © line. The key stays "operator" so older pages still read it."""
    return {"operator": MAKER}


FEATURE = Feature(
    name="legal", title="Privacy & terms",
    description=("The Privacy, Cookies and Terms page (link in the footer, also on the login page). It says plainly "
                 f"what this app stores and sends, and that macenc is made by {MAKER}."),
    public_get={"/legal": page, "/privacy": page, "/cookies": page, "/terms": page, "/api/legal": info},
)
