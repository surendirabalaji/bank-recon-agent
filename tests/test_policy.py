"""Resolution policy table (D22): learned from TRAIN, complete, and used as a lookup."""

import sys
from pathlib import Path
from typing import get_args

import pytest

from app.agent.policy import POLICY_PATH, load_policy, policy_resolution
from app.agent.schema import ExceptionType

sys.path.insert(0, "data")
from learn_policy import learn  # noqa: E402


def test_learn_marks_impure_or_small_types_as_judgment():
    pairs = ([("A", "reject")] * 40 + [("B", "rebook")] * 30 + [("B", "flag-review")] * 2
             + [("C", "auto-adjust")] * 5)
    table = learn(pairs)
    assert table["A"]["resolution"] == "reject" and table["A"]["purity"] == 1.0
    assert table["B"]["resolution"] == "judgment"  # 30/32 = 94% < 99%
    assert table["C"]["resolution"] == "judgment"  # n = 5 < 30


def test_every_schema_type_and_match_has_an_entry():
    policy = load_policy()
    assert set(get_args(ExceptionType)) | {"MATCH"} == set(policy)


def test_lookup():
    policy = load_policy()
    assert policy_resolution(policy, "MATCH", None) == "auto-adjust"
    assert policy_resolution(policy, "EXCEPTION", "FX_CONVERSION_ERROR") == "rebook"
    assert policy_resolution(policy, "EXCEPTION", "BENEFICIARY_MISMATCH") == "reject"
    assert policy_resolution(policy, "EXCEPTION", None) is None
    assert policy_resolution(policy, "EXCEPTION", "SOMETHING_NEW") is None
    assert policy_resolution({"X": "judgment"}, "EXCEPTION", "X") is None


@pytest.mark.skipif(not Path("data/raw/recon-eval").exists(), reason="needs the ReconEval download")
def test_committed_table_matches_a_fresh_train_recount():
    from learn_policy import train_pairs

    fresh = learn(train_pairs())
    committed = load_policy(POLICY_PATH)
    assert {t: e["resolution"] for t, e in fresh.items()} == \
        {t: r for t, r in committed.items() if t in fresh}
