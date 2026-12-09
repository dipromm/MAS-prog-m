from pathlib import Path

import pytest

from mas import policy, timeline as tl

PLAN = Path(__file__).resolve().parent.parent / "plan" / "timeline.md"


def test_default_assignment():
    p = policy.DEFAULT
    assert set(p) == {"auto", "critical", "training", "manual"}
    assert p["critical"] == ["F2-0", "F2-2", "F3-0", "F3-3", "F3-14", "F7-5", "F8-1"]
    assert p["training"] == ["F4-7", "F5-3", "F5-4", "F5-5", "F5-6", "F5-7", "F6-4", "F9-3"]
    assert p["manual"] == ["F1-0", "F5-1", "F5-2", "F10-4"]


def test_write_and_load(tmp_path):
    f = tmp_path / "policy.yaml"
    assert policy.write_default(f) is True
    m = policy.load(f)
    assert m["F2-2"] == "critical" and m["F5-5"] == "training"
    assert m["F1-0"] == "manual"
    assert policy.class_of(m, "F1-1") == "auto"


def test_write_does_not_overwrite(tmp_path):
    f = tmp_path / "policy.yaml"
    f.write_text("classes:\n  auto: {}\n", encoding="utf-8")
    assert policy.write_default(f) is False
    assert f.read_text(encoding="utf-8") == "classes:\n  auto: {}\n"


def test_load_rejects_unknown_class(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("classes:\n  raro:\n    steps: [F1-1]\n", encoding="utf-8")
    with pytest.raises(policy.PolicyError):
        policy.load(f)


def test_load_rejects_duplicate(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("classes:\n  critical:\n    steps: [F1-1]\n  manual:\n    steps: [F1-1]\n",
                 encoding="utf-8")
    with pytest.raises(policy.PolicyError, match="F1-1"):
        policy.load(f)


def test_every_id_exists_in_real_timeline(tmp_path):
    steps = tl.parse(PLAN.read_text(encoding="utf-8"))
    f = tmp_path / "p.yaml"
    policy.write_default(f)
    ids = {s.id for s in steps}
    policy.check_ids(policy.load(f), ids)
    with pytest.raises(policy.PolicyError, match="F99-1"):
        policy.check_ids({"F99-1": "manual"}, ids)


PROTECTED = ["data", "IA_OWL", "IA_JSON", "mazos/bloomburrow_jsonld", ".github"]
EXPECTED_ALLOW = {"F2-2": [".github/workflows/"], "F2-3": [".github/workflows/"], "F3-11": [".github/workflows/"],
                  "F3-14": ["mazos/bloomburrow_jsonld/"], "F7-1": ["data/MANIFEST.json"],
                  "F7-5": ["IA_OWL/", "IA_JSON/"]}


def write_policy(tmp_path, body):
    f = tmp_path / "p.yaml"
    f.write_text(body, encoding="utf-8")
    return f


def test_default_allowances_and_they_are_written_to_a_new_policy(tmp_path):
    assert policy.DEFAULT_ALLOW == EXPECTED_ALLOW
    f = tmp_path / "policy.yaml"
    policy.write_default(f)
    assert policy.load_allow(f, PROTECTED) == policy.DEFAULT_ALLOW


def test_the_real_policy_file_allows_exactly_those_paths():
    f = Path(__file__).resolve().parent.parent / "plan" / "policy.yaml"
    steps = tl.parse(PLAN.read_text(encoding="utf-8"))
    allow = policy.load_allow(f, PROTECTED)
    assert allow == EXPECTED_ALLOW
    policy.check_ids(allow, {s.id for s in steps})
    assert policy.class_of(policy.load(f), "F7-5") == "critical"  # F2-3 pasa a critical por tener excepciones


def test_no_allow_protected_section_means_no_exceptions(tmp_path):
    f = write_policy(tmp_path, "classes:\n  auto: {}\n")
    assert policy.load_allow(f, PROTECTED) == {}


def test_allow_rejects_paths_that_are_not_protected(tmp_path):
    f = write_policy(tmp_path, "allow_protected:\n  F1-1: [src/]\n")
    with pytest.raises(policy.PolicyError, match="src/"):
        policy.load_allow(f, PROTECTED)


def test_allow_rejects_bad_shapes(tmp_path):
    for body in ("allow_protected:\n  F1-1: data/\n", "allow_protected: [F1-1]\n", "allow_protected:\n  F1-1: []\n"):
        with pytest.raises(policy.PolicyError):
            policy.load_allow(write_policy(tmp_path, body), PROTECTED)


def test_allow_is_incompatible_with_manual_steps(tmp_path):
    f = write_policy(tmp_path, "classes:\n  manual:\n    steps: [F1-1]\nallow_protected:\n  F1-1: [data/]\n")
    with pytest.raises(policy.PolicyError, match="manual"):
        policy.check_allow(policy.load(f), policy.load_allow(f, PROTECTED))


def test_allow_implies_critical_unless_it_is_already_demanding():
    assert policy.effective_class({}, {"F2-3": ["data/"]}, "F2-3") == "critical"
    assert policy.effective_class({"F2-3": "training"}, {"F2-3": ["data/"]}, "F2-3") == "training"
    assert policy.effective_class({}, {}, "F2-3") == "auto"


def test_every_allowance_is_inside_a_protected_path_and_its_step_is_not_manual():
    f = Path(__file__).resolve().parent.parent / "plan" / "policy.yaml"
    allow = policy.load_allow(f, PROTECTED)  # valida que cada ruta es protegida
    policy.check_allow(policy.load(f), allow)
    assert {i: policy.effective_class(policy.load(f), allow, i) for i in allow} == {
        "F2-2": "critical", "F2-3": "critical", "F3-11": "critical", "F3-14": "critical", "F7-1": "critical", "F7-5": "critical"}
