from app.checks.base import Check, fail, info, ok
from app.rules import doc_label, field_label, required_for
from app.schemas import Submission


def completeness_checks(sub: Submission) -> list[Check]:
    fields, docs, supported = required_for(sub.country)
    checks: list[Check] = []

    if sub.country and not supported:
        checks.append(
            fail(
                "Country supported",
                f"Country '{sub.country}' has no automated rule set",
                "UNSUPPORTED_COUNTRY",
                detail=sub.country,
            )
        )
    elif supported:
        checks.append(info("Country supported", f"Rule set loaded for {sub.country.upper()}"))

    for path in fields:
        label = field_label(path)
        if sub.get(path):
            checks.append(ok(f"Field: {label}", "present"))
        else:
            checks.append(
                fail(f"Field: {label}", f"Missing required field: {label}", "MISSING_FIELD", detail=label)
            )

    have = {d.strip().lower() for d in sub.documents}
    for key in docs:
        label = doc_label(key)
        if key in have:
            checks.append(ok(f"Document: {label}", "attached"))
        else:
            checks.append(
                fail(f"Document: {label}", f"Missing required document: {label}", "MISSING_DOCUMENT", detail=label)
            )
    return checks
