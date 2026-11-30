from functools import lru_cache

import yaml

from app.config import RULES_DIR


@lru_cache(maxsize=1)
def requirements() -> dict:
    return yaml.safe_load((RULES_DIR / "requirements.yaml").read_text())


@lru_cache(maxsize=1)
def decision_cfg() -> dict:
    return yaml.safe_load((RULES_DIR / "decision.yaml").read_text())


def required_for(country: str | None) -> tuple[list[str], list[str], bool]:
    """Return (fields, documents, supported) for a country."""
    req = requirements()
    fields = list(req["default"]["fields"])
    docs = list(req["default"]["documents"])
    spec = (req.get("countries") or {}).get((country or "").upper())
    if not spec:
        return fields, docs, False
    for f in spec.get("remove_fields", []):
        if f in fields:
            fields.remove(f)
    fields += spec.get("fields", [])
    docs += spec.get("documents", [])
    return fields, docs, True


def field_label(path: str) -> str:
    return requirements()["labels"]["fields"].get(path, path.replace(".", " ").replace("_", " "))


def doc_label(key: str) -> str:
    return requirements()["labels"]["documents"].get(key, key.replace("_", " "))
