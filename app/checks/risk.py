import re

from app.checks.base import Check, fail, info, ok
from app.checks.names import similarity
from app.rules import decision_cfg
from app.schemas import Submission


def tax_key(sub: Submission) -> str | None:
    return re.sub(r"[\s\-]", "", sub.tax_id).upper() if sub.tax_id else None


def bank_key(sub: Submission) -> str | None:
    b = sub.bank
    if b.iban:
        return "IBAN:" + re.sub(r"\s", "", b.iban).upper()
    if b.account_number:
        routing = (b.routing_code or "").upper().replace(" ", "")
        account = re.sub(r"\s", "", b.account_number)
        return routing + ":" + account
    return None


def risk_checks(sub: Submission, vendors: list[dict], watchlist: list[str]) -> list[Check]:
    """`vendors` = other APPROVED vendors (the submitting vendor's own record is excluded)."""
    t = decision_cfg()["thresholds"]
    checks: list[Check] = []
    tk, bk = tax_key(sub), bank_key(sub)
    same_entity_flagged = False

    # Tax ID duplicate
    name = "Tax ID not used by another vendor"
    hit = next((v for v in vendors if tk and v.get("tax_key") == tk), None)
    if not tk:
        checks.append(info(name, "skipped (no tax ID)"))
    elif hit:
        sim = similarity(sub.company_name, hit["company_name"])
        if sim >= t["near_duplicate"]:
            same_entity_flagged = True
            checks.append(fail(name, f"Same tax ID and same company as approved vendor {hit['id']} ({hit['company_name']})",
                               "ALREADY_ONBOARDED", vendor=hit["id"]))
        else:
            checks.append(fail(name, f"Tax ID already belongs to {hit['id']} ({hit['company_name']}), a different company (name similarity {sim})",
                               "DUPLICATE_TAX_ID", vendor=hit["id"]))
    else:
        checks.append(ok(name, "no other vendor uses this tax ID"))

    # Bank account duplicate
    name = "Bank account not used by another vendor"
    hit = next((v for v in vendors if bk and v.get("bank_key") == bk), None)
    if not bk:
        checks.append(info(name, "skipped (no bank account)"))
    elif hit:
        sim = similarity(sub.company_name, hit["company_name"])
        if sim >= t["near_duplicate"]:
            if not same_entity_flagged:
                same_entity_flagged = True
                checks.append(fail(name, f"Same bank account and same company as approved vendor {hit['id']}",
                                   "ALREADY_ONBOARDED", vendor=hit["id"]))
            else:
                checks.append(info(name, f"Same account as {hit['id']}, already covered by the tax ID match"))
        else:
            checks.append(fail(name, f"Account already belongs to {hit['id']} ({hit['company_name']}), a different company (name similarity {sim})",
                               "DUPLICATE_BANK_ACCOUNT", vendor=hit["id"]))
    else:
        checks.append(ok(name, "no other vendor uses this account"))

    # Near-duplicate name (only when the identifiers do not match: lookalike risk)
    name = "Name not a lookalike of an existing vendor"
    if not sub.company_name:
        checks.append(info(name, "skipped (no company name)"))
    else:
        look = None
        for v in vendors:
            if v.get("tax_key") == tk or v.get("bank_key") == bk:
                continue
            s = similarity(sub.company_name, v["company_name"])
            if s >= t["near_duplicate"]:
                look = (v, s)
                break
        if look:
            checks.append(fail(name, f"'{sub.company_name}' resembles {look[0]['id']} '{look[0]['company_name']}' (similarity {look[1]}) but IDs differ",
                               "NEAR_DUPLICATE_NAME", vendor=look[0]["id"]))
        else:
            checks.append(ok(name, "no lookalike names among approved vendors"))

    # Mock watchlist
    name = "Watchlist screening (mock list)"
    if not sub.company_name:
        checks.append(info(name, "skipped (no company name)"))
    else:
        best = max(((similarity(sub.company_name, w), w) for w in watchlist), default=(0.0, ""))
        if best[0] >= t["watchlist"]:
            checks.append(fail(name, f"Name matches watchlist entry '{best[1]}' (similarity {best[0]})", "WATCHLIST_HIT"))
        else:
            checks.append(ok(name, "no watchlist match. This is a mock list for the demo, not real sanctions screening"))

    return checks
