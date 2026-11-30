from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Check:
    """One visible line in the live run view.

    status: 'pass' | 'fail' | 'info'. A 'fail' carries a reason `code` that the decision
    stage looks up in decision.yaml to get severity and the vendor-facing action text.
    """

    name: str
    status: str
    message: str
    code: Optional[str] = None
    detail: str = ""  # text substituted into the vendor-facing action template
    data: dict = field(default_factory=dict)


def ok(name: str, message: str, **data) -> Check:
    return Check(name, "pass", message, data=data)


def fail(name: str, message: str, code: str, detail: str = "", **data) -> Check:
    return Check(name, "fail", message, code=code, detail=detail or message, data=data)


def info(name: str, message: str, **data) -> Check:
    return Check(name, "info", message, data=data)
