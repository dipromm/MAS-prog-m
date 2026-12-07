from pathlib import Path

import pytest

from mas import policy, timeline as tl

PLAN = Path(__file__).resolve().parent.parent / "plan" / "timeline.md"


def test_default_assignment():
    p = policy.DEFAULT
    assert set(p) == {"auto", "critical", "training", "manual"}
    assert p["critical"] == ["F2-2", "F3-3", "F3-14", "F7-5", "F8-1"]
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
