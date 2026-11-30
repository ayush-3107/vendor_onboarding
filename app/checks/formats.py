import re

from schwifty import IBAN
from stdnum.exceptions import ValidationError
from stdnum.de import vat as de_vat
from stdnum.gb import vat as gb_vat
from stdnum.in_ import gstin as in_gstin
from stdnum.us import ein as us_ein
from stdnum.us import rtn as us_rtn

from app.checks.base import Check, fail, info, ok
from app.schemas import Submission

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "proton.me", "icloud.com"}

# country -> (label, validator module, human hint)
TAX_SPECS = {
    "IN": ("GSTIN", in_gstin, "a 15-character GSTIN such as 22AAAAA0000A1Z5"),
    "US": ("EIN", us_ein, "an EIN in the form NN-NNNNNNN"),
    "GB": ("VAT number", gb_vat, "GB followed by 9 digits"),
    "DE": ("VAT number (USt-IdNr.)", de_vat, "DE followed by 9 digits"),
}


def tax_id_check(sub: Submission) -> Check:
    country = (sub.country or "").upper()
    spec = TAX_SPECS.get(country)
    if not sub.tax_id or not spec:
        return info("Tax ID", "skipped (missing or unsupported country; reported earlier)")
    label, mod, hint = spec
    try:
        mod.validate(sub.tax_id)
        return ok(f"Tax ID ({label})", f"{sub.tax_id} passes format and checksum")
    except ValidationError as e:
        reason = getattr(e, "message", str(e)).rstrip(".")
        return fail(
            f"Tax ID ({label})",
            f"{sub.tax_id}: {reason.lower()}",
            "TAX_ID_INVALID",
            detail=f"The tax ID you gave ({sub.tax_id}) is not a valid {label} for {country}. Expected {hint}.",
        )


def bank_checks(sub: Submission) -> list[Check]:
    country = (sub.country or "").upper()
    b = sub.bank
    checks: list[Check] = []

    if country == "IN":
        if b.routing_code:
            code = b.routing_code.upper().replace(" ", "")
            if IFSC_RE.match(code):
                checks.append(ok("IFSC code", f"{code} matches the IFSC pattern"))
            else:
                checks.append(
                    fail("IFSC code", f"{code} is not a valid IFSC pattern", "BANK_DETAILS_INVALID",
                         detail=f"The IFSC code {code} is not valid. It should be 4 letters, a zero, then 6 characters.")
                )
        if b.account_number:
            digits = re.sub(r"\s", "", b.account_number)
            if digits.isdigit() and 9 <= len(digits) <= 18:
                checks.append(ok("Account number", f"{len(digits)} digits, within the 9-18 range for India"))
            else:
                checks.append(
                    fail("Account number", "Indian account numbers are 9 to 18 digits", "BANK_DETAILS_INVALID",
                         detail="The bank account number should be 9 to 18 digits.")
                )
    elif country == "US":
        if b.routing_code:
            if us_rtn.is_valid(b.routing_code):
                checks.append(ok("ABA routing number", f"{b.routing_code} passes the checksum"))
            else:
                checks.append(
                    fail("ABA routing number", f"{b.routing_code} fails the ABA checksum", "BANK_DETAILS_INVALID",
                         detail=f"The routing number {b.routing_code} is not valid. It should be a 9-digit ABA number.")
                )
        if b.account_number:
            digits = re.sub(r"\s", "", b.account_number)
            if digits.isdigit() and 4 <= len(digits) <= 17:
                checks.append(ok("Account number", f"{len(digits)} digits, within the 4-17 range for the US"))
            else:
                checks.append(
                    fail("Account number", "US account numbers are 4 to 17 digits", "BANK_DETAILS_INVALID",
                         detail="The bank account number should be 4 to 17 digits.")
                )
    elif country in {"GB", "DE"}:
        if b.iban:
            try:
                iban = IBAN(b.iban)
                checks.append(ok("IBAN", f"{iban.compact} passes the mod-97 checksum ({iban.country_code})"))
            except Exception as e:  # schwifty raises several subclasses of SchwiftyException
                checks.append(
                    fail("IBAN", f"IBAN rejected: {type(e).__name__}", "BANK_DETAILS_INVALID",
                         detail="The IBAN you gave is not valid. Please check it and resend.")
                )

    if not checks:
        checks.append(info("Bank details", "skipped (nothing to validate or unsupported country)"))
    return checks


def contact_checks(sub: Submission) -> list[Check]:
    email = sub.contact.email
    if not email:
        return [info("Contact email", "skipped (missing; reported earlier)")]
    if not EMAIL_RE.match(email):
        return [fail("Contact email", f"'{email}' is not a valid address", "EMAIL_INVALID")]
    out = [ok("Contact email", "valid address format")]
    if email.split("@")[-1].lower() in FREE_MAIL:
        out.append(info("Email domain", "free-mail domain; noted for the reviewer, not a failure"))
    return out


def format_checks(sub: Submission) -> list[Check]:
    return [tax_id_check(sub), *bank_checks(sub), *contact_checks(sub)]


def effective_bank_country(sub: Submission) -> tuple[str | None, str | None]:
    """(country implied by the bank details, declared country)."""
    declared = (sub.bank.bank_country or "").upper() or None
    implied = None
    if sub.bank.iban:
        try:
            implied = IBAN(sub.bank.iban).country_code
        except Exception:
            implied = sub.bank.iban[:2].upper()
    elif sub.bank.routing_code:
        code = sub.bank.routing_code.upper()
        if IFSC_RE.match(code):
            implied = "IN"
        elif us_rtn.is_valid(code):
            implied = "US"
    return implied, declared
