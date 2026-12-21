import pandas as pd
from app.curation.cross_column import CrossColumnRule, evaluate_cross_column_rules


def test_co_null_passes():
    df = pd.DataFrame({"a": [None, "x"], "b": [None, "y"]})
    rules = [CrossColumnRule(id="R-1", description="co-null", columns=["a", "b"], rule_type="co_null")]
    checks = evaluate_cross_column_rules(df, rules)
    assert checks[0].status == "pass"


def test_implies_fails():
    df = pd.DataFrame({"a": ["x", "y"], "b": ["z", None]})
    rules = [CrossColumnRule(id="R-2", description="implies", columns=["a", "b"], rule_type="implies")]
    checks = evaluate_cross_column_rules(df, rules)
    assert checks[0].status == "fail"


def test_missing_column_emits_warn_not_exception():
    df = pd.DataFrame({"a": ["x"], "b": ["y"]})
    rules = [CrossColumnRule(id="R-3", description="x", columns=["a", "b", "MISSING"], rule_type="co_null")]
    checks = evaluate_cross_column_rules(df, rules)
    assert checks[0].status == "warn"
    assert "MISSING" in checks[0].message


def test_mutually_exclusive_fails_when_both_set():
    df = pd.DataFrame({"a": ["x"], "b": ["y"]})
    rules = [CrossColumnRule(id="R-4", description="mutex", columns=["a", "b"], rule_type="mutually_exclusive")]
    checks = evaluate_cross_column_rules(df, rules)
    assert checks[0].status == "fail"


def test_custom_rule_registered_and_invoked():
    from app.curation.cross_column import register_rule

    def _always_pass(df, rule):
        from app.agents.schemas import VerificationCheck
        return VerificationCheck(rule_id=rule.id, status="pass", message="ok")

    register_rule("always_pass", _always_pass)
    df = pd.DataFrame({"a": [1]})
    rules = [CrossColumnRule(id="R-5", description="x", columns=["a"], rule_type="always_pass")]
    checks = evaluate_cross_column_rules(df, rules)
    assert checks[0].status == "pass"
