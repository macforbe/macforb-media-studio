"""Audit log (1.52.0): a record of what changed in the dashboard, and when.

Actions are recorded by macenc_core.audit() at the places that change things
(settings saves, worker control, password and 2FA, machines, quarantine retries,
backup restores, updates). Only names and ids are stored — never passwords,
keys or tokens. This feature just lists the latest entries.
"""
import macenc_core as core
from macenc_features import Feature


def api_audit(query):
    """GET /api/audit -> {items: [{at, event, detail}]} newest first."""
    return {"items": core.audit_list()}


FEATURE = Feature(
    name="audit_log", title="Audit log",
    description="A record of changes made in the dashboard: settings saved, workers started or stopped, "
                "password and 2FA changes, machines, quarantine retries, backup restores and updates. "
                "Names and ids only — never secrets.",
    get={"/api/audit": api_audit},
    tab={"label": "Audit log", "after": "dash"},
)
