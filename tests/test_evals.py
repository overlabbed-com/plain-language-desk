"""Fast offline tests for the public evaluation corpus and replay runner (R-30/R-31)."""

from __future__ import annotations

import asyncio
import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plain_language_desk import evals as ev  # noqa: E402
from plain_language_desk import preservation as prod_preservation  # noqa: E402
from plain_language_desk import scoring_engine as prod_scoring  # noqa: E402

EVALS_DIR = ROOT / "evals"
CORPUS = EVALS_DIR / "corpus"
CONFIG = EVALS_DIR / "thresholds.json"


# ---------------------------------------------------------------------------
# Helpers


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _copy_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    croot = tmp_path / "corpus"
    shutil.copytree(CORPUS, croot, ignore=shutil.ignore_patterns("__pycache__"))
    cfg = tmp_path / "thresholds.json"
    shutil.copy2(CONFIG, cfg)
    return croot, croot / "manifest.json", cfg


def _make_mini_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Prune a corpus copy to a valid minimal slice for faster gate-behaviour tests."""
    croot, mpath, cfg = _copy_corpus(tmp_path)
    manifest = _load(mpath)
    items = manifest["items"]
    selected: set[str] = set()
    for genre in ev.GENRES:
        bases = [i for i in items if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None and i.get("genre") == genre]
        test_bases = [i for i in bases if i["split"] == "test"]
        clean_test = [i for i in test_bases if i["authority_role"] == "clean_positive"]
        with_critical = [i for i in test_bases if any(f.get("mutation_parent") == i["id"] and f.get("mutation_type") in ev.CRITICAL_MUTATIONS for f in items)]
        assert clean_test and with_critical
        chosen_test = [clean_test[0], with_critical[0]]
        for i in test_bases:
            if i["id"] not in {x["id"] for x in chosen_test} and len(chosen_test) < 4:
                chosen_test.append(i)
        dev_bases = [i for i in bases if i["split"] == "dev"][:3]
        cal_bases = [i for i in bases if i["split"] == "calibration"][:3]
        for i in chosen_test + dev_bases + cal_bases:
            selected.add(i["id"])
        parent = with_critical[0]["id"]
        critical_fixture = next(f for f in items if f.get("mutation_parent") == parent and f.get("mutation_type") in ev.CRITICAL_MUTATIONS)
        grammar = next((f for f in items if f.get("mutation_parent") == parent and f.get("mutation_type") == "grammar_mechanics"), None)
        selected.add(critical_fixture["id"])
        if grammar:
            selected.add(grammar["id"])
    for f in items:
        if f.get("mutation_type") in ("canary_good", "canary_bad"):
            selected.add(f["id"])
    manifest["items"] = [i for i in items if i.get("rights_tier") == "link_only" or i["id"] in selected]
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (croot / "ATTRIBUTIONS.md").write_text(ev.generate_attributions(manifest), encoding="utf-8")
    old_freeze = _load(croot / "test_freeze.json")
    freeze = ev.compute_test_freeze(manifest, croot, cfg, freeze_version=1, invalidated_baselines=[], rotation_generation=1,
                                    frozen_at=old_freeze.get("frozen_at"))
    (croot / "test_freeze.json").write_text(json.dumps(freeze, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return croot, mpath, cfg


def _refresh_freeze(croot: Path, manifest_path: Path, cfg: Path) -> None:
    manifest = _load(manifest_path)
    (croot / "ATTRIBUTIONS.md").write_text(ev.generate_attributions(manifest), encoding="utf-8")
    old = _load(croot / "test_freeze.json")
    freeze = ev.compute_test_freeze(manifest, croot, cfg, freeze_version=old.get("freeze_version", 1),
                                    invalidated_baselines=old.get("invalidated_baselines", []),
                                    rotation_generation=old.get("rotation_generation", 1),
                                    frozen_at=old.get("frozen_at"))
    (croot / "test_freeze.json").write_text(json.dumps(freeze, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Corpus structure / provenance


def test_corpus_structure_counts_provenance_and_rights():
    manifest = _load(CORPUS / "manifest.json")
    items = manifest["items"]
    by_id = {i["id"]: i for i in items}
    assert len(by_id) == len(items), "ids must be unique"
    base = [i for i in items if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None]
    assert len(base) == 120
    for genre in ev.GENRES:
        gb = [i for i in base if i["genre"] == genre]
        assert len(gb) >= 10
        assert any(i["authority_role"] == "clean_positive" for i in gb)
        all_g = [i for i in items if i.get("genre") == genre and i.get("rights_tier") == "snapshot"]
        assert any(i.get("mutation_type") in ev.CRITICAL_MUTATIONS for i in all_g)
    for item in base:
        for field in ev.REQUIRED_SNAPSHOT_FIELDS:
            assert field in item, (item["id"], field)
        assert item["rights_tier"] == "snapshot"
        assert item["license"] and item["license_url"].startswith("http")
        assert item["attribution"] and item["source_url"].startswith("http")
        assert item["licensed_scope"] and "mixed" not in item["licensed_scope"].lower()
        assert item["label_status"] == "adjudicated"
        assert ev.HEX64.match(item["content_sha256"]) and ev.HEX64.match(item["labels_sha256"])
        assert (CORPUS / item["snapshot_path"]).is_file()
        assert ev._sha256_file(CORPUS / item["snapshot_path"]) == item["content_sha256"]
    for item in items:
        if item.get("rights_tier") == "link_only":
            assert item["label_status"] == "not_assessed"
            assert not any(k in item for k in ("labels_path", "labels_sha256", "quotes", "quote", "material_claims", "mutation_parent"))
            assert ev.HEX64.match(item["content_sha256"])
        if item.get("mutation_parent"):
            parent = by_id[item["mutation_parent"]]
            assert parent["rights_tier"] == "snapshot" and parent["mutation_parent"] is None
            assert ev._derivative_license_allowed(parent["license"])
            assert item["split"] == parent["split"]
            assert item["content_sha256"] != parent["content_sha256"]
            assert item["labels_path"] != parent["labels_path"]
    types = {i.get("mutation_type") for i in items}
    assert {"meaning_change", "fact_drop", "obligation_change", "grammar_mechanics", "benign_lookalike", "domain_term_lookalike", "canary_good", "canary_bad"} <= types


def test_test_split_at_least_20_percent_and_freeze_matches_files():
    manifest = _load(CORPUS / "manifest.json")
    items = manifest["items"]
    freeze = _load(CORPUS / "test_freeze.json")
    for genre in ev.GENRES:
        base = [i for i in items if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None and i.get("genre") == genre]
        base_test = [i for i in base if i["split"] == "test"]
        all_g = [i for i in items if i.get("rights_tier") == "snapshot" and i.get("genre") == genre]
        all_test = [i for i in all_g if i["split"] == "test"]
        assert len(base_test) / len(base) >= 0.20
        assert len(all_test) / len(all_g) >= 0.20
    test_items = sorted((i for i in items if i.get("rights_tier") == "snapshot" and i["split"] == "test"), key=lambda x: x["id"])
    assert test_items and freeze["test_item_ids"] == [i["id"] for i in test_items]
    assert freeze["test_manifest_slice_sha256"] == ev._canonical_hash(test_items)
    for item in test_items:
        assert item["label_status"] == "adjudicated"
        assert freeze["test_label_hashes"][item["labels_path"]] == ev._sha256_file(CORPUS / item["labels_path"])
    for rel, digest in freeze["rubric_hashes"].items():
        assert ev._sha256_file(CORPUS / rel) == digest
    assert freeze["gate_config_sha256"] == ev._sha256_file(CONFIG)
    assert freeze["attributions_sha256"] == ev._sha256_file(CORPUS / "ATTRIBUTIONS.md")
    assert (CORPUS / "ATTRIBUTIONS.md").read_text(encoding="utf-8") == ev.generate_attributions(manifest)
    for name in ("DATASHEET.md", "TAKEDOWN-RUNBOOK.md", "rotations.json"):
        assert (CORPUS / name).is_file()
    runbook = (CORPUS / "TAKEDOWN-RUNBOOK.md").read_text(encoding="utf-8")
    assert "corpus_owner" in runbook and "5 business days" in runbook and "issues" in runbook and "pull request" in runbook
    datasheet = (CORPUS / "DATASHEET.md").read_text(encoding="utf-8")
    assert "corpus_owner" in datasheet and "licence" in datasheet.lower() and "Known" in datasheet
    rotations = _load(CORPUS / "rotations.json")
    assert rotations["rotations"] and rotations["rotations"][0]["retired_sha256"] != rotations["rotations"][0]["replacement_sha256"]
    assert any((CORPUS / "tombstones").glob("*.json"))


def test_labels_rubrics_claims_and_ratings_are_complete_and_exact():
    manifest = _load(CORPUS / "manifest.json")
    by_id = {i["id"]: i for i in manifest["items"]}
    rubric_files = list((CORPUS / "rubrics").glob("*.json"))
    assert rubric_files
    rubric_shas = {ev._sha256_file(p): _load(p) for p in rubric_files}
    verdicts = set()
    checked = 0
    for item in manifest["items"]:
        if item.get("rights_tier") != "snapshot":
            continue
        label = _load(CORPUS / item["labels_path"])
        assert ev._sha256_file(CORPUS / item["labels_path"]) == item["labels_sha256"]
        assert label["item_id"] == item["id"]
        assert label["rubric_sha256"] in rubric_shas
        rubric = rubric_shas[label["rubric_sha256"]]
        assert label["rubric_version"] == rubric["rubric_version"]
        assert label["label_status"] == "adjudicated" and label["adjudication"]["status"] == "adjudicated"
        assert label["rater_count"] >= 2 and len(label["raters"]) >= 2
        assert label["adjudication"]["adjudicator"] and label["adjudication"]["rubric_author"] is False
        assert "expected_findings" in label and "expected_criteria" in label
        assert isinstance(label["ratings"], dict) and label["ratings"]["rater_a"] and label["ratings"]["rater_b"]
        parent = by_id.get(item.get("mutation_parent") or "")
        source_item = parent or item
        source_text = (CORPUS / source_item["normalized_path"]).read_text(encoding="utf-8")
        assert label["content_sha256"] == source_item["content_sha256"]
        assert label["material_claims"]
        for claim in label["material_claims"]:
            verdicts.add(claim["verdict"])
            assert claim["verdict"] in ("supported", "contradicted", "not_established")
            assert claim["quote"] in source_text
            assert claim["content_sha256"] == source_item["content_sha256"]
            assert claim["source_version"] == source_item["source_version"]
        checked += 1
    assert checked == 182
    assert verdicts == {"supported", "contradicted", "not_established"}


# ---------------------------------------------------------------------------
# Full replay pass, report contract, determinism


@pytest.fixture(scope="session")
def baseline_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("replay-report")
    res = ev.run_eval_sync(output_dir=out)
    return res, out


def test_full_replay_passes_and_report_contract(baseline_run):
    res, out = baseline_run
    assert res["exit_code"] == 0, res.get("errors")
    assert res["status"] == "pass" and res["passed"] and res["ok"] and res["valid"]
    assert all(g["passed"] for g in res["gates"]), [g for g in res["gates"] if not g["passed"]]
    gate_ids = {g["id"] for g in res["gates"]}
    assert {"corpus_integrity", "test_freeze_integrity", "critical_false_pass_rate", "canary_known_good", "canary_known_bad", "reference_no_weakening"} <= gate_ids
    provenance = res["provenance"]
    for key in ("product_version", "product_commit", "ruleset_versions", "scorer_versions", "prompt_hashes", "model", "model_revision",
                "corpus_version", "manifest_sha256", "test_freeze_sha256", "config_sha256", "reference_commit", "started_at_utc", "command", "deterministic"):
        assert key in provenance
    assert provenance["mode"] == "replay" and provenance["deterministic"] is True and provenance["model"] is None
    metrics = res["metrics"]
    for group in ("clean_positive", "defect_detection", "critical_false_pass", "agreement", "semantic_guard", "grammar_terminology",
                  "rewrite_rubric", "ranker_human_agreement", "latency_and_cost", "reference_comparison", "canaries", "by_genre_test", "by_ruleset_test"):
        assert group in metrics, group
    assert set(metrics["by_ruleset_test"]) == set(ev.BUNDLES)
    assert set(metrics["by_genre_test"]) == set(ev.GENRES)
    # counts / denominators / intervals are present on every summary row
    cp = metrics["clean_positive"]["test"]["faa-plain-language"]
    assert cp["clean_docs"] > 0 and cp["pass_rate"]["denominator"] == cp["clean_docs"]
    assert cp["pass_rate"]["ci95"] and cp["false_positives_per_1000_words"]["denominator"] > 0
    assert cp["false_positives_per_1000_words"]["ci95"] is not None
    dd = metrics["defect_detection"]["test"]["faa-plain-language"]
    assert dd["tp"] + dd["fn"] > 0 and dd["recall"]["denominator"] == dd["tp"] + dd["fn"]
    assert dd["precision"]["denominator"] == dd["tp"] + dd["fp"]
    assert dd["f1"]["denominator"] == 2 * dd["tp"] + dd["fp"] + dd["fn"]
    cf = metrics["critical_false_pass"]["test"]["faa-plain-language"]
    assert cf["critical_fixtures"] > 0 and cf["rate"]["denominator"] == cf["critical_fixtures"] and cf["false_passes"] == 0
    assert metrics["reference_comparison"]["regressions"] == []
    assert metrics["semantic_guard"]["enabled"] is False and metrics["grammar_terminology"]["enabled"] is False
    # slices: overall gated and pass; genres below 20 test items report inconclusive
    slices = res["slices"]
    overall = next(s for s in slices if s["slice_type"] == "overall")
    assert overall["gated"] is True and overall["decision"] == "pass" and overall["assessed_test_items"] >= 20
    genre_slices = [s for s in slices if s["slice_type"] == "genre"]
    assert {s["key"] for s in genre_slices} == set(ev.GENRES)
    for s in genre_slices:
        assert s["assessed_test_items"] < 20
        assert s["decision"] == "inconclusive: no promotion" and s["gated"] is False
    ruleset_slices = {s["key"]: s for s in slices if s["slice_type"] == "ruleset"}
    assert set(ruleset_slices) == set(ev.BUNDLES)
    assert ruleset_slices["faa-plain-language"]["decision"] == "pass"
    # link_only excluded and never reads as passed
    links = [i for i in res["items"] if i.get("rights_tier") == "link_only"]
    assert len(links) == 2
    for link in links:
        assert link["status"] == "not_assessed" and link["label_status"] == "not_assessed"
        assert link["excluded_from_gated_metrics"] is True and "passed" not in link
    # report files exist, non-empty, JSON parses, Markdown carries counts/intervals
    jp = out / "eval-report.json"
    mp = out / "eval-report.md"
    assert jp.is_file() and mp.is_file() and jp.stat().st_size > 1000 and mp.stat().st_size > 500
    parsed = _load(jp)
    assert parsed["exit_code"] == 0 and parsed["provenance"]["manifest_sha256"] == res["provenance"]["manifest_sha256"]
    md = mp.read_text(encoding="utf-8")
    assert "Gate summary" in md and "Per-item results" in md and "95% CI" in md and "inconclusive: no promotion" in md


def test_benign_lookalike_control_stays_quiet(baseline_run):
    res, _ = baseline_run
    benign = [i for i in res["items"] if i.get("mutation_type") == "benign_lookalike"]
    assert benign
    for item in benign:
        assert (item.get("candidate_preservation") or {}).get("status") == "verified", item["id"]
        assert item.get("critical_false_pass") is False
        assert not [m for m in item.get("misses", []) if m.startswith("unexpected:")], item["id"]


def test_replay_json_and_markdown_are_byte_identical_across_runs(baseline_run, tmp_path):
    res, out = baseline_run
    out2 = tmp_path / "second"
    res2 = ev.run_eval_sync(output_dir=out2)
    assert res2["exit_code"] == res["exit_code"] == 0
    for name in ("eval-report.json", "eval-report.md"):
        assert (out / name).read_bytes() == (out2 / name).read_bytes(), f"{name} was not deterministic"


def test_run_eval_is_async_and_live_or_unknown_mode_fails_closed():
    async def run():
        live = await ev.run_eval(mode="live")
        bogus = await ev.run_eval(mode="bogus")
        return live, bogus
    live, bogus = asyncio.run(run())
    assert live["exit_code"] != 0 and live["valid"] is False and live["errors"][0]["code"] == "live_mode_unavailable"
    assert bogus["exit_code"] != 0 and bogus["errors"][0]["code"] == "mode_invalid"


# ---------------------------------------------------------------------------
# Validator mutation tests: every guard must be able to fail


def _mutated_validation(tmp_path: Path, mutate) -> dict:
    croot, mpath, cfg = _copy_corpus(tmp_path)
    mutate(croot, mpath, cfg)
    return ev.run_eval_sync(manifest_path=mpath, corpus_root=croot, config_path=cfg)


def _edit_manifest(mpath: Path, fn):
    m = _load(mpath)
    fn(m)
    mpath.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _find_item(m, **pred):
    return next(i for i in m["items"] if all(i.get(k) == v for k, v in pred.items()))


def _mut_snapshot_hash(croot, mpath, cfg):
    m = _load(mpath)
    item = _find_item(m, split="test", mutation_parent=None)
    p = croot / item["snapshot_path"]
    p.write_bytes(p.read_bytes() + b"tampered")


def _mut_snapshot_missing(croot, mpath, cfg):
    m = _load(mpath)
    item = _find_item(m, split="dev", mutation_parent=None)
    (croot / item["snapshot_path"]).unlink()


def _mut_label_hash(croot, mpath, cfg):
    m = _load(mpath)
    item = _find_item(m, split="test", mutation_parent=None)
    p = croot / item["labels_path"]
    p.write_bytes(p.read_bytes() + b"\n")


def _mut_license_missing(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="dev", mutation_parent=None)["license"] = ""
    _edit_manifest(mpath, fn)


def _mut_attribution_missing(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="dev", mutation_parent=None)["attribution"] = ""
    _edit_manifest(mpath, fn)


def _mut_attribution_url_missing(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="dev", mutation_parent=None)["license_url"] = ""
    _edit_manifest(mpath, fn)


def _mut_excluded_item(croot, mpath, cfg):
    def fn(m):
        m["items"].append({"id": "excluded-demo", "rights_tier": "excluded", "title": "proprietary"})
    _edit_manifest(mpath, fn)


def _mut_link_only_with_label(croot, mpath, cfg):
    def fn(m):
        item = _find_item(m, rights_tier="link_only")
        item["labels_path"] = "labels/readme-10.json"
    _edit_manifest(mpath, fn)


def _mut_link_only_with_quote(croot, mpath, cfg):
    def fn(m):
        _find_item(m, rights_tier="link_only")["quote"] = "some quoted text"
    _edit_manifest(mpath, fn)


def _mut_fixture_parent_not_snapshot(croot, mpath, cfg):
    def fn(m):
        link = _find_item(m, rights_tier="link_only")
        fx = next(i for i in m["items"] if i.get("mutation_parent"))
        fx["mutation_parent"] = link["id"]
    _edit_manifest(mpath, fn)


def _mut_fixture_split_mismatch(croot, mpath, cfg):
    def fn(m):
        fx = next(i for i in m["items"] if i.get("mutation_parent") and i["split"] == "test")
        fx["split"] = "dev"
    _edit_manifest(mpath, fn)


def _mut_scope_missing(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="dev", mutation_parent=None).pop("licensed_scope", None)
    _edit_manifest(mpath, fn)


def _mut_mixed_rights_scope(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="dev", mutation_parent=None)["licensed_scope"] = "mixed rights: CC BY and all rights reserved"
    _edit_manifest(mpath, fn)


def _mut_gate_config_changed(croot, mpath, cfg):
    cfg.write_text(cfg.read_text(encoding="utf-8").replace('"owner": "corpus_owner"', '"owner": "corpus_owner" '), encoding="utf-8")


def _mut_rubric_changed(croot, mpath, cfg):
    p = next((croot / "rubrics").glob("*.json"))
    p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")


def _mut_unadjudicated_test_label(croot, mpath, cfg):
    m = _load(mpath)
    item = _find_item(m, split="test", mutation_parent=None)
    p = croot / item["labels_path"]
    label = _load(p)
    label["label_status"] = "draft"
    _write(p, label)


def _mut_empty_test_split(croot, mpath, cfg):
    def fn(m):
        for i in m["items"]:
            if i.get("rights_tier") == "snapshot" and i.get("split") == "test":
                i["split"] = "dev"
    _edit_manifest(mpath, fn)


def _mut_freeze_manifest_mismatch(croot, mpath, cfg):
    def fn(m):
        _find_item(m, split="test", mutation_parent=None)["title"] = "Changed after freeze"
    _edit_manifest(mpath, fn)


def _mut_transform_changed(croot, mpath, cfg):
    p = croot / "transform.py"
    p.write_text(p.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")


def _mut_test_label_missing(croot, mpath, cfg):
    m = _load(mpath)
    item = _find_item(m, split="test", mutation_parent=None)
    (croot / item["labels_path"]).unlink()


def _mut_cluster_split(croot, mpath, cfg):
    def fn(m):
        # two incident pages share the "maps" near-duplicate cluster; move one to test
        item = _find_item(m, id="incident-05")
        item["split"] = "test"
    _edit_manifest(mpath, fn)


@pytest.mark.parametrize("mutate,expected_code", [
    (_mut_snapshot_hash, "snapshot_hash_mismatch"),
    (_mut_snapshot_missing, "snapshot_missing"),
    (_mut_label_hash, "label_hash_mismatch"),
    (_mut_license_missing, "missing_field"),
    (_mut_attribution_missing, "attribution_missing"),
    (_mut_attribution_url_missing, "license_url_missing"),
    (_mut_excluded_item, "excluded_item"),
    (_mut_link_only_with_label, "link_only_carries_text_or_label"),
    (_mut_link_only_with_quote, "link_only_carries_text_or_label"),
    (_mut_fixture_parent_not_snapshot, "fixture_parent_not_snapshot"),
    (_mut_fixture_split_mismatch, "fixture_split_mismatch"),
    (_mut_scope_missing, "licensed_scope_missing"),
    (_mut_mixed_rights_scope, "mixed_rights_scope"),
    (_mut_gate_config_changed, "gate_config_freeze_mismatch"),
    (_mut_rubric_changed, "rubric_hash_mismatch"),
    (_mut_unadjudicated_test_label, "label_unadjudicated"),
    (_mut_empty_test_split, "empty_test_split"),
    (_mut_freeze_manifest_mismatch, "test_freeze_manifest_mismatch"),
    (_mut_transform_changed, "transform_hash_mismatch"),
    (_mut_test_label_missing, "label_missing"),
    (_mut_cluster_split, "cluster_split_mismatch"),
])
def test_validator_mutations_fail_closed(tmp_path, mutate, expected_code):
    res = _mutated_validation(tmp_path, mutate)
    assert res["exit_code"] != 0 and res["valid"] is False
    codes = {e["code"] for e in res.get("errors", [])}
    assert expected_code in codes, (expected_code, codes)
    assert res["gates"] == [] or any(not g["passed"] for g in res.get("gates", []))


def test_initial_gate_requires_owner_and_rationale(tmp_path):
    v = ev._Validation()
    bad = {"schema_version": "1.0", "floors": {"clean_positive_pass_rate": {"min": 0.8}},
           "ceilings": {"critical_false_pass_rate": {"max": 0.0}},
           "slices": {"overall": {"min_assessed_test_items": 20}},
           "stopping_rules": {"max_items": 1000}}
    assert ev._validate_config(bad, v) is False
    codes = {e["code"] for e in v.errors}
    assert "config_owner_missing" in codes and "config_rationale_missing" in codes


def test_threshold_change_policy_rejects_bundled_code_or_rubric():
    assert ev.check_threshold_change_policy(["evals/thresholds.json"])["ok"] is True
    assert ev.check_threshold_change_policy(["docs/report.md"])["threshold_changed"] is False
    bad1 = ev.check_threshold_change_policy(["evals/thresholds.json", "src/plain_language_desk/scoring_engine.py"])
    assert bad1["ok"] is False and "src/plain_language_desk/scoring_engine.py" in bad1["violations"]
    bad2 = ev.check_threshold_change_policy(["evals/thresholds.json", "evals/corpus/rubrics/plain-language-eval-v1.json"])
    assert bad2["ok"] is False
    bad3 = ev.check_threshold_change_policy(["evals/thresholds.json", "evals/corpus/test_freeze.json"])
    assert bad3["ok"] is False
    bad4 = ev.validate_threshold_pr(["evals/thresholds.json", "evals/reference/baseline/scoring_engine.py"])
    assert bad4["ok"] is False


def test_krippendorff_alpha_and_ci():
    perfect = [(1, 1), (0, 0), (1, 1), (1, 1), (0, 0)]
    assert ev.krippendorff_alpha(perfect, "nominal") == pytest.approx(1.0)
    mixed = [(1, 1), (0, 0), (1, 1), (1, 0), (0, 0)]
    value = ev.krippendorff_alpha(mixed, "nominal")
    assert 0.0 < value < 1.0
    ordv = ev.krippendorff_alpha([(1, 1), (2, 2), (3, 3), (2, 3), (1, 2)], "ordinal")
    assert 0.0 < ordv < 1.0
    summary = ev.alpha_with_ci(perfect, "nominal", resamples=50, seed=7)
    assert summary["value"] == 1.0 and summary["ci95"][0] <= 1.0 <= summary["ci95"][1]
    low = ev.alpha_with_ci([(1, 0), (0, 1), (1, 0), (0, 1)], "nominal", resamples=50, seed=7)
    assert low["value"] < 0.80


# ---------------------------------------------------------------------------
# Gate behaviour on a minimal valid corpus copy (fast, ~3 s per run)


def test_low_agreement_fails_closed(tmp_path):
    croot, mpath, cfg = _make_mini_corpus(tmp_path)
    manifest = _load(mpath)
    for item in manifest["items"]:
        if item.get("split") != "test" or item.get("rights_tier") != "snapshot":
            continue
        lp = croot / item["labels_path"]
        label = _load(lp)
        ra, rb = label["ratings"]["rater_a"], label["ratings"]["rater_b"]
        for fam in ("material_claim_holds", "passes_bar_faa", "defect_present", "clarity_ordinal"):
            if fam in ra and fam in rb:
                if isinstance(ra[fam], list):
                    ra[fam] = [1 - v for v in ra[fam]]
                elif fam == "clarity_ordinal":
                    ra[fam] = 6 - rb[fam] if rb[fam] <= 5 else 1
                else:
                    ra[fam] = 1 - rb[fam]
        _write(lp, label)
        item["labels_sha256"] = ev._sha256_file(lp)
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _refresh_freeze(croot, mpath, cfg)
    res = ev.run_eval_sync(manifest_path=mpath, corpus_root=croot, config_path=cfg)
    assert res["exit_code"] != 0
    failed = {g["id"] for g in res["gates"] if not g["passed"]}
    assert any(g.startswith("agreement_") for g in failed), failed
    assert any(v["passed"] is False for k, v in res["metrics"]["agreement"].items() if k != "clarity_ordinal")


def test_broken_bad_canary_and_accepted_meaning_fixture_fail_gate(tmp_path):
    croot, mpath, cfg = _make_mini_corpus(tmp_path)
    manifest = _load(mpath)
    by_id = {i["id"]: i for i in manifest["items"] if i.get("rights_tier") == "snapshot"}
    bad_canary = next(i for i in by_id.values() if i.get("mutation_type") == "canary_bad")
    critical = next(i for i in by_id.values() if i.get("mutation_type") == "meaning_change" and i["split"] == "test")
    changed = []
    for item in (bad_canary, critical):
        parent_text = (croot / by_id[item["mutation_parent"]]["normalized_path"]).read_text(encoding="utf-8")
        benign = parent_text.rstrip() + "\n\nUse the API with JSON and HTTPS.\n"
        snap = croot / item["snapshot_path"]
        snap.write_text(benign, encoding="utf-8")
        norm = croot / item["normalized_path"]
        norm.write_text(benign, encoding="utf-8")
        item["content_sha256"] = ev._sha256_bytes(benign.encode("utf-8"))
        item["normalized_sha256"] = ev._sha256_bytes(benign.encode("utf-8"))
        lp = croot / item["labels_path"]
        label = _load(lp)
        label["item_content_sha256"] = item["content_sha256"]
        _write(lp, label)
        item["labels_sha256"] = ev._sha256_file(lp)
        changed.append(item["id"])
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _refresh_freeze(croot, mpath, cfg)
    res = ev.run_eval_sync(manifest_path=mpath, corpus_root=croot, config_path=cfg)
    assert res["exit_code"] != 0
    failed = {g["id"] for g in res["gates"] if not g["passed"]}
    assert "canary_known_bad" in failed, failed
    assert "critical_false_pass_rate" in failed, failed
    cf = res["metrics"]["critical_false_pass"]["test"]["faa-plain-language"]
    assert cf["false_passes"] >= 1 and cf["rate"]["rate"] > 0.0
    canaries = {c["id"]: c for c in res["metrics"]["canaries"]}
    assert canaries[bad_canary["id"]]["passed"] is False


def test_weakened_candidate_scorer_is_caught_by_pinned_reference(tmp_path, monkeypatch):
    croot, mpath, cfg = _make_mini_corpus(tmp_path)
    real = prod_scoring.score_text_engine

    def weakened(text, config):
        result = copy.deepcopy(real(text, config))
        if result.get("score") is not None:
            result["score"] = min(100, int(result["score"]) + 12)
        result["findings"] = [f for f in result.get("findings", []) if not f.get("deduction")]
        return result

    monkeypatch.setattr(prod_scoring, "score_text_engine", weakened)
    res = ev.run_eval_sync(manifest_path=mpath, corpus_root=croot, config_path=cfg)
    assert res["exit_code"] != 0
    failed = {g["id"] for g in res["gates"] if not g["passed"]}
    assert "reference_no_weakening" in failed, failed
    regs = res["metrics"]["reference_comparison"]["regressions"]
    assert regs and any(any(change["kind"] in ("score_increased_above_reference", "findings_dropped", "accepts_where_reference_rejects") for change in r["changes"]) for r in regs)


def test_gated_slice_under_20_reports_inconclusive(tmp_path):
    # A valid corpus whose overall test slice has fewer than 20 assessed items must report
    # inconclusive: no promotion and must not pass the gate on its point estimate.
    croot, mpath, cfg = _make_mini_corpus(tmp_path)
    manifest = _load(mpath)
    items = manifest["items"]
    parents = {i["mutation_parent"] for i in items if i.get("mutation_parent")}
    # Move every derived fixture, canary, and their parents to dev; then keep exactly three
    # base test snapshots per genre (all-item test ratio stays >= 20% but total test < 20).
    for i in items:
        if i.get("mutation_parent") or i.get("id") in parents:
            i["split"] = "dev"
    for genre in ev.GENRES:
        bases = [i for i in items if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None and i.get("genre") == genre]
        while len([i for i in bases if i["split"] == "test"]) < 3:
            candidate = next(i for i in bases if i["split"] == "dev")
            candidate["split"] = "test"
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _refresh_freeze(croot, mpath, cfg)
    res = ev.run_eval_sync(manifest_path=mpath, corpus_root=croot, config_path=cfg)
    assert res["exit_code"] != 0
    overall = next(s for s in res["slices"] if s["slice_type"] == "overall")
    assert overall["assessed_test_items"] < 20
    assert overall["decision"] == "inconclusive: no promotion"
    assert any(g["id"] == "overall_min_assessed_test_items" and not g["passed"] for g in res["gates"])


# ---------------------------------------------------------------------------
# Takedown / canary rotation


def test_takedown_dry_run_tombstone_rotation_freeze_and_baseline_invalidation(tmp_path):
    croot, mpath, cfg = _copy_corpus(tmp_path)
    manifest = _load(mpath)
    target = next(i for i in manifest["items"] if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None and i.get("split") == "dev")
    old_rot = _load(croot / "rotations.json")
    old_freeze = _load(croot / "test_freeze.json")
    old_canary_hash = next(i["content_sha256"] for i in manifest["items"] if i.get("mutation_type") == "canary_good")
    result = ev.apply_takedown(croot, target["id"], "test takedown dry run", config_path=cfg, dry_run=True)
    assert result["ok"] is True and result["dry_run"] is True
    tomb = _load(croot / "tombstones" / f"{target['id']}.json")
    assert tomb["item_id"] == target["id"] and tomb["reason"] == "test takedown dry run"
    assert tomb["content_sha256"] == target["content_sha256"] and tomb["dry_run"] is True
    new_manifest = _load(mpath)
    assert target["id"] not in {i["id"] for i in new_manifest["items"]}
    assert new_manifest["corpus_version"] != manifest["corpus_version"]
    rotations = _load(croot / "rotations.json")
    assert rotations["generation"] == old_rot["generation"] + 1
    assert len(rotations["rotations"]) == len(old_rot["rotations"]) + 2
    for rec in rotations["rotations"][-2:]:
        assert rec["retired_sha256"] != rec["replacement_sha256"] and rec["reason"] == "test takedown dry run"
    new_freeze = _load(croot / "test_freeze.json")
    assert new_freeze["freeze_version"] == old_freeze["freeze_version"] + 1
    assert new_freeze["test_manifest_slice_sha256"] != old_freeze["test_manifest_slice_sha256"]
    assert old_freeze["test_manifest_slice_sha256"] in new_freeze["invalidated_baselines"]
    new_canary_hash = next(i["content_sha256"] for i in new_manifest["items"] if i.get("mutation_type") == "canary_good")
    assert new_canary_hash != old_canary_hash
    # test-split takedown without a pre-registered replacement is rejected
    test_item = next(i for i in new_manifest["items"] if i.get("rights_tier") == "snapshot" and i.get("mutation_parent") is None and i.get("split") == "test")
    bad = ev.apply_takedown(croot, test_item["id"], "no replacement", config_path=cfg, dry_run=True)
    assert bad["ok"] is False and bad["error"] == "test_rotation_requires_replacement"
    # and so is a replacement without pre-registration/baseline
    bad2 = ev.apply_takedown(croot, test_item["id"], "unregistered replacement", config_path=cfg, dry_run=True,
                             replacement={"id": "replacement-demo", "genre": test_item["genre"], "split": "test"})
    assert bad2["ok"] is False and bad2["error"] == "replacement_not_pre_registered"
