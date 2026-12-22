"""Honest verification blocks shared by the improve and score surfaces."""

from __future__ import annotations

from typing import Any

VERIFICATION_CONTRACT_VERSION = "1.0"


def not_checked_semantics(reason_code: str = "guard_disabled") -> dict[str, Any]:
    """Return the advisory block used when no semantic check ran."""
    return {
        "status": "not_checked",
        "advisory": True,
        "reason_code": reason_code,
        "pairs_checked": 0,
        "flagged": 0,
        "unassessed": 0,
        "sentence_coverage": 0.0,
    }


def normalize_preservation(preservation: dict[str, Any] | None, *, exempt: bool = False) -> dict[str, Any]:
    if exempt:
        result = {
            "status": "not_applicable",
            "checks": [],
            "found": {},
            "retained": {},
            "dropped": [],
            "changed": [],
            "warnings": [],
        }
    else:
        result = dict(preservation or {})
        result.setdefault("status", "unverified")
        result.setdefault("checks", [])
        result.setdefault("dropped", [])
        result.setdefault("changed", [])
        result.setdefault("warnings", [])
        if result["status"] == "verified" and not result.get("checks"):
            result["status"] = "not_applicable"
    result["meaning_checked"] = False
    return result


def build_verification(
    preservation: dict[str, Any] | None,
    semantic: dict[str, Any] | None = None,
    *,
    exempt: bool = False,
) -> dict[str, Any]:
    form = normalize_preservation(preservation, exempt=exempt)
    semantic_block = dict(semantic or not_checked_semantics())
    return {
        "contract_version": VERIFICATION_CONTRACT_VERSION,
        "form_checks": {
            "status": form["status"],
            "checks": list(form.get("checks") or []),
        },
        "semantic_equivalence": semantic_block,
        "meaning_verified": False,
    }


def display_status(verification: dict[str, Any] | None) -> str:
    """Plain-language label clients and the browser desk should render."""
    if not verification:
        return "Meaning not checked"
    contract = verification.get("contract_version")
    if contract != VERIFICATION_CONTRACT_VERSION:
        return f"Unsupported verification contract: {contract}"
    form = (verification.get("form_checks") or {}).get("status", "unverified")
    if form == "not_applicable":
        return "Not applicable"
    if form == "rejected":
        return "Form checks rejected"
    if form == "needs_review":
        return "Form checks need review"
    if form == "unverified":
        return "Form checks could not run"
    semantic = verification.get("semantic_equivalence") or {}
    if semantic.get("status") == "advisory":
        if semantic.get("flagged"):
            return "Form checks passed; meaning needs review"
        if semantic.get("clean_summary_allowed"):
            return "Form checks passed; no contradiction found by this model"
        return "Form checks passed; meaning partially checked"
    return "Form checks passed; meaning not checked"
