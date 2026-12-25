"""Rule catalog examples: shape, illustration, and load-time validation."""

import copy
import dataclasses
from pathlib import Path

import pytest

from plain_language_desk.bundle_scorer import _load_bundle_config
from plain_language_desk.ruleset import Ruleset, RulesetError
from plain_language_desk.scoring_engine import (
    rule_catalog,
    score_text_engine,
    validate_rule_catalog_examples,
)

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "src" / "plain_language_desk" / "rulesets" / "faa-plain-language"
BUNDLES = ROOT / "src" / "plain_language_desk" / "rulesets"


def test_every_shipped_rule_has_the_required_examples():
    catalog = rule_catalog()
    assert sum(len(rules) for rules in catalog.values()) == 35
    for rules in catalog.values():
        for rule_id, metadata in rules.items():
            examples = metadata["examples"]
            assert isinstance(examples["violation"], str) and examples["violation"].strip(), rule_id
            assert isinstance(examples["fix"], str) and examples["fix"].strip(), rule_id
            if "keep" in examples:
                assert isinstance(examples["keep"], str) and examples["keep"].strip(), rule_id


def test_violation_examples_fire_their_own_rule_and_fixes_are_clean():
    catalog = rule_catalog()
    for bundle_id, rules in catalog.items():
        config = dataclasses.replace(
            _load_bundle_config(BUNDLES / bundle_id, bundle_id, None),
            exempt_below_words=0,
        )
        for rule_id, metadata in rules.items():
            violation = score_text_engine(metadata["examples"]["violation"], config)
            fix = score_text_engine(metadata["examples"]["fix"], config)
            assert rule_id in {item["rule"] for item in violation["findings"]}, rule_id
            assert rule_id not in {item["rule"] for item in fix["findings"]}, rule_id


@pytest.mark.parametrize("bad_value", ["", "   ", None, 7])
def test_validator_rejects_an_invalid_required_example(bad_value):
    catalog = copy.deepcopy(rule_catalog())
    catalog["faa-plain-language"]["WS-01a"]["examples"]["fix"] = bad_value
    assert validate_rule_catalog_examples(catalog["faa-plain-language"]) == ["WS-01a"]


def test_validator_rejects_a_missing_examples_object_and_bad_keep():
    catalog = copy.deepcopy(rule_catalog())
    del catalog["faa-plain-language"]["WS-01a"]["examples"]
    assert validate_rule_catalog_examples(catalog["faa-plain-language"]) == ["WS-01a"]
    catalog = copy.deepcopy(rule_catalog())
    catalog["faa-plain-language"]["WS-01a"]["examples"]["keep"] = ""
    assert validate_rule_catalog_examples(catalog["faa-plain-language"]) == ["WS-01a"]


def test_loading_a_ruleset_fails_and_names_a_rule_with_no_example(monkeypatch):
    import plain_language_desk.ruleset as ruleset_module

    catalog = copy.deepcopy(rule_catalog())
    catalog["faa-plain-language"]["WS-01a"]["examples"]["fix"] = " "
    monkeypatch.setattr(ruleset_module, "rule_catalog", lambda: catalog)
    with pytest.raises(RulesetError, match="WS-01a"):
        Ruleset(BUNDLE)
