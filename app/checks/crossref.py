from app.checks.base import Check, fail, info, ok
from app.checks.formats import effective_bank_country
from app.checks.names import similarity
from app.rules import decision_cfg
from app.schemas import Submission


def crossref_checks(sub: Submission, llm) -> list[Check]:
    t = decision_cfg()["thresholds"]
    checks: list[Check] = []

    # 1. Company name vs bank account holder name
    company, holder = sub.company_name, sub.bank.account_holder_name
    if not company or not holder:
        checks.append(info("Name vs bank account holder", "skipped (a name is missing; reported earlier)"))
    else:
        score = similarity(company, holder)
        name = "Name vs bank account holder"
        if score >= t["name_pass"]:
            checks.append(ok(name, f"'{company}' vs '{holder}': similarity {score} (pass at {t['name_pass']})", score=score))
        elif score >= t["name_gray_low"]:
            judgement, note = llm.judge_names(company, holder, sub.country)
            verdict = judgement.verdict.value if judgement else "UNAVAILABLE"
            detail = f"similarity {score} is in the gray band {t['name_gray_low']}-{t['name_pass']}; "
            if judgement is None:
                checks.append(
                    fail(name, detail + f"Gemini unavailable ({note}); left unresolved",
                         "NAME_AMBIGUOUS_UNRESOLVED", score=score, verdict=verdict)
                )
            elif judgement.verdict.value == "SAME_ENTITY":
                checks.append(ok(name, detail + f"Gemini ({note}): same entity. {judgement.rationale}",
                                 score=score, verdict=verdict))
            elif judgement.verdict.value == "DIFFERENT_ENTITY":
                checks.append(
                    fail(name, detail + f"Gemini ({note}): different entity. {judgement.rationale}",
                         "NAME_MISMATCH_BANK", score=score, verdict=verdict)
                )
            else:
                checks.append(
                    fail(name, detail + f"Gemini ({note}): uncertain. {judgement.rationale}",
                         "NAME_AMBIGUOUS_UNRESOLVED", score=score, verdict=verdict)
                )
        else:
            checks.append(
                fail(name, f"'{company}' vs '{holder}': similarity {score}, below {t['name_gray_low']}",
                     "NAME_MISMATCH_BANK", score=score)
            )

    # 2. Bank country vs country of registration
    implied, declared = effective_bank_country(sub)
    reg = (sub.country or "").upper() or None
    bank_country = declared or implied
    name = "Bank country vs registration country"
    if not reg or not bank_country:
        checks.append(info(name, "skipped (country not determinable)"))
    elif declared and implied and declared != implied:
        checks.append(
            fail(name, f"Declared bank country {declared} contradicts the bank details, which point to {implied}",
                 "BANK_COUNTRY_MISMATCH")
        )
    elif bank_country != reg:
        checks.append(
            fail(name, f"Company registered in {reg} but the bank account is in {bank_country}", "BANK_COUNTRY_MISMATCH")
        )
    else:
        checks.append(ok(name, f"Both {reg}"))

    return checks
