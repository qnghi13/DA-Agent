"""What a run request may ask for (ADR 0051, ADR 0062)."""

import pytest
from pydantic import ValidationError

from da_agent.api.app import RunRequest


def test_a_deep_run_is_asked_with_deep() -> None:
    request = RunRequest(dataset_id="d", question="Tình hình thế nào?", deep=True)

    assert request.deep is True


def test_a_run_is_not_deep_by_default() -> None:
    assert RunRequest(dataset_id="d", question="Tổng?").deep is False


def test_deep_and_a_forced_kind_are_refused() -> None:
    with pytest.raises(ValidationError):
        RunRequest(dataset_id="d", question="Vì sao?", deep=True, analysis_kind="explain_change")
