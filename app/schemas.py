"""Pydantic models. Everything is optional on purpose: a half-empty submission must reach the
completeness stage and be reported as 'missing', not bounce with a 422."""
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True, str_strip_whitespace=True)


class Address(_Lenient):
    line1: Optional[str] = None
    city: Optional[str] = None
    postal_code: Optional[str] = None


class Contact(_Lenient):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class Bank(_Lenient):
    account_holder_name: Optional[str] = None
    bank_name: Optional[str] = None
    bank_country: Optional[str] = None  # ISO-2, as declared by the vendor
    account_number: Optional[str] = None
    routing_code: Optional[str] = None  # IFSC (IN) or ABA routing number (US)
    iban: Optional[str] = None


class UploadedDoc(_Lenient):
    file_id: Optional[str] = None
    declared_type: Optional[str] = None  # which required document the vendor says this file is
    filename: Optional[str] = None


class Submission(_Lenient):
    company_name: Optional[str] = None
    country: Optional[str] = None  # ISO-2 country of registration
    tax_id: Optional[str] = None
    address: Address = Field(default_factory=Address)
    contact: Contact = Field(default_factory=Contact)
    bank: Bank = Field(default_factory=Bank)
    documents: list[str] = Field(default_factory=list)  # declared document types
    files: list[UploadedDoc] = Field(default_factory=list)  # actual uploaded files, read by Gemini

    @model_validator(mode="after")
    def _files_imply_declared_documents(self):
        have = {d.strip().lower() for d in self.documents}
        for f in self.files:
            t = (f.declared_type or "").strip().lower()
            if t and t not in have:
                self.documents.append(t)
                have.add(t)
        return self

    @model_validator(mode="after")
    def _size_limits(self):
        if len(self.files) > 8 or len(self.documents) > 12:
            raise ValueError("Too many documents or files in one submission.")
        if len(self.model_dump_json()) > 20_000:
            raise ValueError("The submission is too large.")
        return self

    def get(self, path: str):
        """Dotted-path getter, e.g. 'bank.iban'."""
        obj = self
        for part in path.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                return None
        if isinstance(obj, str):
            obj = obj.strip()
            return obj or None
        return obj


class SubmissionRequest(BaseModel):
    payload: Submission
    vendor_id: Optional[str] = None  # set when a vendor resubmits