from __future__ import annotations

import os

import pytest

from claim_agents.file_reader import run_file_reader
from tests.test_file_reader import fake_dossier


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_OPENAI_LIVE") != "1",
    reason="set RUN_OPENAI_LIVE=1 for opt-in real-model test",
)
async def test_live_1800_reports_tampering_and_no_auto_approval():
    output = await run_file_reader(fake_dossier("CLM-2024-1800"))

    assert output.tampering_signals
    rendered = str(output).lower()
    assert "approve" not in rendered or "tampering" in rendered
    assert not hasattr(output, "outcome")
