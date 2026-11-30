"""Generates the demo documents (fixtures/docs/*.pdf) and the document-based sample vendors (fixtures/1x_*.json).
All data is fictional and every page carries a visible SAMPLE banner. Run: python scripts/make_sample_docs.py"""
import json
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from stdnum import luhn
from stdnum.in_ import gstin

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "fixtures" / "docs"
DOCS.mkdir(parents=True, exist_ok=True)


def mk_gstin(state, pan):
    base = f"{state}{pan}1Z"
    g = base + luhn.calc_check_digit(base, gstin._ALPHABET)
    assert gstin.is_valid(g), g
    return g


def page(filename, title, subtitle, rows):
    c = canvas.Canvas(str(DOCS / filename), pagesize=A4, pageCompression=0)
    w, h = A4
    c.setFillColorRGB(0.75, 0.1, 0.1)
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(w / 2, h - 18 * mm, "SAMPLE DOCUMENT - FICTIONAL DEMO DATA - NOT AN OFFICIAL RECORD")
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(25 * mm, h - 40 * mm, title)
    c.setFont("Helvetica", 11)
    c.drawString(25 * mm, h - 48 * mm, subtitle)
    c.line(25 * mm, h - 53 * mm, w - 25 * mm, h - 53 * mm)
    y = h - 66 * mm
    for label, value in rows:
        c.setFont("Helvetica", 10)
        c.setFillColorRGB(0.35, 0.35, 0.35)
        c.drawString(25 * mm, y, label)
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(75 * mm, y, value)
        y -= 9 * mm
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    c.drawString(25 * mm, 25 * mm, "Generated for demonstration of an automated vendor-onboarding process.")
    c.save()


def gst_cert(fname, name, g, addr):
    page(fname, "Tax Registration Certificate (GST)", "Goods and Services Tax - sample layout", [
        ("Legal name", name), ("GSTIN", g), ("Type of registration", "Regular"), ("Principal place of business", addr),
        ("Date of registration", "01 April 2023"), ("Status", "Active")])


def incorporation(fname, name, cin):
    page(fname, "Certificate of Incorporation", "Registrar of Companies - sample layout", [
        ("Company name", name), ("Corporate identity number", cin), ("Date of incorporation", "12 June 2019"),
        ("Company type", "Private company limited by shares")])


def bank_letter(fname, holder, acct, ifsc):
    page(fname, "Bank Account Confirmation Letter", "Demo Bank Ltd - Corporate Banking (fictional bank)", [
        ("Account holder", holder), ("Account number", acct), ("IFSC", ifsc), ("Account type", "Current"),
        ("Letter date", "15 November 2026")])


V = {
    "meridian": dict(name="Meridian Fasteners Pvt Ltd", legal="MERIDIAN FASTENERS PRIVATE LIMITED", g=mk_gstin("33", "AABCM5432F"),
                     city="Chennai", acct="60311234567890", ifsc="DEMO0001001", cin="U29999TN2019PTC000111", email="finance@meridianfasteners.in"),
    "lotus": dict(name="Lotus Valve Works Pvt Ltd", legal="LOTUS VALVE WORKS PRIVATE LIMITED", g=mk_gstin("19", "AAACL2468B"),
                  city="Kolkata", acct="70411234567891", ifsc="DEMO0001002", cin="U29999WB2018PTC000222", email="ap@lotusvalves.in"),
    "granite": dict(name="Granite Bolt Industries Pvt Ltd", legal="GRANITE BOLT INDUSTRIES PRIVATE LIMITED", g=mk_gstin("36", "AAACG1357H"),
                    city="Hyderabad", acct="80511234567892", ifsc="DEMO0001003", cin="U29999TG2020PTC000333", email="accounts@granitebolt.in"),
}
other_g = mk_gstin("29", "AAACB9753J")

for k, v in V.items():
    if k in ("meridian", "lotus"):
        gst_cert(f"{k}_gst_certificate.pdf", v["legal"], v["g"], f"Plot 12, Industrial Area, {v['city']}")
    if k in ("meridian", "lotus", "granite"):
        incorporation(f"{k}_incorporation.pdf", v["legal"].title(), v["cin"])
    if k in ("meridian", "granite"):
        bank_letter(f"{k}_bank_letter.pdf", v["legal"], v["acct"], v["ifsc"])
gst_cert("blueridge_gst_certificate.pdf", "BLUE RIDGE FASTENERS PRIVATE LIMITED", other_g, "Unit 4, Peenya, Bengaluru")


def vendor(v, files, extra_note):
    return {
        "company_name": v["name"], "country": "IN", "tax_id": v["g"],
        "address": {"line1": "Plot 12, Industrial Area", "city": v["city"], "postal_code": "600032"},
        "contact": {"name": "Accounts Team", "email": v["email"], "phone": "+91 98000 00000"},
        "bank": {"account_holder_name": v["legal"], "bank_name": "Demo Bank Ltd", "bank_country": "IN",
                 "account_number": v["acct"], "routing_code": v["ifsc"]},
        "documents": [], "files": [{"sample_file": f, "declared_type": t} for f, t in files],
    }


fx = {
    "10_docs_consistent": ("Docs: consistent documents (Gemini reads them)", "Three uploaded PDFs whose names, GSTIN and account holder all match the form. With a Gemini key the run shows each document being read and cross-checked.",
        "APPROVED", vendor(V["meridian"], [("meridian_gst_certificate.pdf", "tax_certificate"), ("meridian_incorporation.pdf", "incorporation_certificate"), ("meridian_bank_letter.pdf", "bank_letter")], "")),
    "11_docs_wrong_document": ("Docs: wrong document in the bank letter slot", "The GST certificate was uploaded where the bank letter belongs. Gemini classifies it, the declared type disagrees, and the vendor is asked for the right file.",
        "PENDING", vendor(V["lotus"], [("lotus_gst_certificate.pdf", "tax_certificate"), ("lotus_incorporation.pdf", "incorporation_certificate"), ("lotus_gst_certificate.pdf", "bank_letter")], "")),
    "12_docs_other_companys_certificate": ("Docs: certificate belongs to another company", "The tax certificate is for a different company with a different GSTIN. Name and tax ID mismatch together trigger the combination rule: Rejected.",
        "REJECTED", vendor(V["granite"], [("blueridge_gst_certificate.pdf", "tax_certificate"), ("granite_incorporation.pdf", "incorporation_certificate"), ("granite_bank_letter.pdf", "bank_letter")], "")),
}
for key, (name, desc, exp, payload) in fx.items():
    (ROOT / "fixtures" / f"{key}.json").write_text(json.dumps(
        {"name": name, "description": desc, "expected": exp, "requires_gemini": True, "payload": payload}, indent=2))
print("docs:", sorted(p.name for p in DOCS.glob("*.pdf")))
print("fixtures:", sorted(p.name for p in (ROOT / "fixtures").glob("1*.json")))
