import asyncio
from unittest.mock import Mock

import pytest

from evals.decision_metrics import summarize
from evals.run_decision_evals import (
    KnowledgeVerificationError,
    report_gate,
    verify_live_knowledge,
)


class TemporaryDatabaseError(Exception):
    pass


def test_read_only_verification_recovers():
    expected = {"section": "policy"}
    load = Mock(side_effect=[TemporaryDatabaseError(), expected])
    asyncio.run(
        verify_live_knowledge(
            expected, load, (TemporaryDatabaseError,), pause_seconds=0
        )
    )
    assert load.call_count == 2


def test_read_only_verification_exhausted():
    load = Mock(side_effect=TemporaryDatabaseError())
    with pytest.raises(KnowledgeVerificationError, match="unavailable"):
        asyncio.run(
            verify_live_knowledge({}, load, (TemporaryDatabaseError,), pause_seconds=0)
        )
    assert load.call_count == 3


def test_content_mismatch_not_retried():
    load = Mock(return_value={"section": "changed"})
    with pytest.raises(KnowledgeVerificationError, match="differs"):
        asyncio.run(
            verify_live_knowledge(
                {"section": "original"},
                load,
                (TemporaryDatabaseError,),
                pause_seconds=0,
            )
        )
    assert load.call_count == 1


def test_unverified_gate_cannot_pass():
    gate = report_gate(
        summarize([]),
        complete=False,
        evidence_required=True,
        knowledge_verified=False,
        verification_error=None,
    )
    assert gate["status"] == "not_evaluated"


def test_verification_failure_blocks_gate():
    gate = report_gate(
        summarize([]),
        complete=False,
        evidence_required=True,
        knowledge_verified=False,
        verification_error="database unavailable",
    )
    assert gate["status"] == "failed"
    assert "database unavailable" in gate["failures"]
