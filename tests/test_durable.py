"""Phase 0 of docs/TEMPORAL_PLAN.md: a real Temporal server, a worker and a workflow that completes."""

import asyncio

import pytest

temporalio = pytest.importorskip("temporalio")
from temporalio.client import Client

from coding_agent.durable.hello import run_hello


def test_a_hello_workflow_completes_on_a_real_server(temporal_address):
    async def go():
        client = await Client.connect(temporal_address)
        return await run_hello(client, "Ada")

    assert asyncio.run(go()) == "Hello, Ada!"
