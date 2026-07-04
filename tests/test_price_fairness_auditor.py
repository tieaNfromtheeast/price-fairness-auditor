# tests/test_price_fairness_auditor.py
#
# Tests for PriceFairnessAuditor using genlayer-test's "direct" runner
# (gltest.direct pytest plugin: direct_deploy / direct_vm fixtures).
#
# This mode executes the contract locally against the real genlayer-py SDK
# (no RPC / no live network node needed). gl.vm.run_nondet_unsafe(leader_fn,
# validator_fn) is patched so that:
#   - calling a @gl.public.write method runs leader_fn() once immediately
#     and stores the (leader_fn, validator_fn, leader_result) tuple, and
#   - direct_vm.run_validator() re-invokes the *stored* validator_fn against
#     a chosen leader result, so we can assert the validator's actual
#     agree/disagree behavior -- the exact thing the portal cares about.

import json
import pytest

CONTRACT_PATH = "contracts/price_fairness_auditor.py"

SOURCE_A = "https://example-shop-a.test/item"
SOURCE_B = "https://example-shop-b.test/item"
SOURCE_C = "https://example-shop-c.test/item"


def set_llm(vm, verdict, confidence, outlier_source_index, reason):
    vm._llm_mocks.clear()
    vm.mock_llm(
        r".*",
        json.dumps(
            {
                "verdict": verdict,
                "confidence": confidence,
                "outlier_source_index": outlier_source_index,
                "reason": reason,
            }
        ),
    )


def set_web(vm, body="Listed price: 100 USD"):
    vm._web_mocks.clear()
    vm.mock_web(r".*", {"status": 200, "body": body})


@pytest.fixture()
def contract(direct_deploy):
    # Pin to the exact GenVM release matching this contract's "# v0.2.16"
    # header, instead of "latest" (which currently has no published
    # universal tarball asset for direct-mode testing).
    return direct_deploy(CONTRACT_PATH, sdk_version="v0.2.16")


def test_happy_path_fair_verdict(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 92, 999, "All three sources list a comparable price.")

    contract.audit(
        [SOURCE_A, SOURCE_B, SOURCE_C],
        "Widget X, reference market",
        "Flag any source priced more than 30 percent above or below the others.",
    )

    assert contract.get_count() == 1

    result = json.loads(contract.get_audit("0"))
    assert result["verdict"] == "FAIR"
    assert result["confidence"] == 92
    assert result["outlier_source_index"] == 999
    assert result["source_urls"] == [SOURCE_A, SOURCE_B, SOURCE_C]

    # A validator that independently reaches the same conclusion must agree.
    assert direct_vm.run_validator() is True


def test_happy_path_fraudulent_verdict_with_outlier(contract, direct_vm):
    set_web(direct_vm)
    set_llm(
        direct_vm,
        "FRAUDULENT",
        88,
        1,
        "Source 1 lists a price 4x higher with a fake discount banner.",
    )

    contract.audit(
        [SOURCE_A, SOURCE_B],
        "Gadget Y, reference market",
        "Flag prices that are wildly inconsistent or use manipulated discount displays.",
    )

    result = json.loads(contract.get_audit("0"))
    assert result["verdict"] == "FRAUDULENT"
    assert result["outlier_source_index"] == 1
    assert result["confidence"] >= 80
    assert direct_vm.run_validator() is True


def test_validator_rejects_a_different_verdict(contract, direct_vm):
    # This is the core "meaning, not format" test: the leader and the
    # validator both produce syntactically valid JSON, but they disagree
    # on the actual conclusion. The validator must return False.
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 90, 999, "Looks consistent.")

    contract.audit(
        [SOURCE_A, SOURCE_B],
        "Disagreement test item",
        "Flag any clearly inconsistent pricing.",
    )

    # Now simulate a validator whose independent LLM run reaches FRAUDULENT
    # instead of FAIR for the same inputs.
    set_llm(direct_vm, "FRAUDULENT", 91, 0, "Totally different reasoning.")
    assert direct_vm.run_validator() is False


def test_validator_ignores_reason_wording_only(contract, direct_vm):
    # Same verdict, same confidence band, same outlier index, but a totally
    # different "reason" sentence. Consensus must still hold, because the
    # free-form reason text is explicitly excluded from the comparison.
    set_web(direct_vm)
    set_llm(direct_vm, "SUSPICIOUS", 50, 999, "Wording A: mild concern noted.")

    contract.audit(
        [SOURCE_A, SOURCE_B],
        "Reason-wording test item",
        "Flag any moderate pricing inconsistency.",
    )

    set_llm(
        direct_vm,
        "SUSPICIOUS",
        55,
        999,
        "Completely different phrasing describing the same moderate concern in other words.",
    )
    assert direct_vm.run_validator() is True


def test_rejects_fewer_than_two_urls(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 90, 999, "n/a")
    with direct_vm.expect_revert("at least 2 URLs"):
        contract.audit([SOURCE_A], "Solo item", "Any criteria")


def test_rejects_invalid_url_scheme(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 90, 999, "n/a")
    with direct_vm.expect_revert("http:// or https://"):
        contract.audit(
            ["ftp://not-http.test/item", SOURCE_B], "Bad scheme item", "Any criteria"
        )


def test_rejects_empty_criteria(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 90, 999, "n/a")
    with direct_vm.expect_revert("criteria must not be empty"):
        contract.audit([SOURCE_A, SOURCE_B], "Empty criteria item", "   ")


def test_rejects_empty_reference_label(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 90, 999, "n/a")
    with direct_vm.expect_revert("reference_label must not be empty"):
        contract.audit([SOURCE_A, SOURCE_B], "   ", "Any criteria")


def test_unreadable_source_yields_suspicious_not_crash(contract, direct_vm):
    # An empty web body simulates an unreachable/unrenderable page. The
    # prompt marks it [UNREADABLE] and the jury is instructed to respond
    # SUSPICIOUS with low confidence rather than assume fraud.
    set_web(direct_vm, body="")
    set_llm(
        direct_vm,
        "SUSPICIOUS",
        20,
        999,
        "One source could not be read, so a fair comparison was not possible.",
    )

    contract.audit(
        [SOURCE_A, SOURCE_C],
        "Partially unreadable item",
        "Flag any clearly inconsistent pricing.",
    )

    result = json.loads(contract.get_audit("0"))
    assert result["verdict"] == "SUSPICIOUS"
    assert result["confidence"] < 35


def test_get_audit_missing_id_raises(contract, direct_vm):
    with direct_vm.expect_revert("audit not found"):
        contract.get_audit("999")


def test_get_all_audits_and_count_accumulate(contract, direct_vm):
    set_web(direct_vm)
    set_llm(direct_vm, "FAIR", 80, 999, "first")
    contract.audit([SOURCE_A, SOURCE_B], "Item 1", "criteria 1")

    set_llm(direct_vm, "SUSPICIOUS", 50, 0, "second")
    contract.audit([SOURCE_A, SOURCE_C], "Item 2", "criteria 2")

    assert contract.get_count() == 2
    all_audits = json.loads(contract.get_all_audits())
    assert len(all_audits) == 2
    assert all_audits[0]["reference_label"] == "Item 1"
    assert all_audits[1]["reference_label"] == "Item 2"
