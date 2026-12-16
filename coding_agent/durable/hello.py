"""The smallest workflow: phase 0 of docs/TEMPORAL_PLAN.md. It shows that the server, the worker and
the client work together, before any agent code uses them.

    temporal server start-dev                       # in one terminal
    python -m coding_agent.durable.hello Ada        # in another: starts a worker, runs one workflow, prints the result
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.worker import Worker

TASK_QUEUE = "coding-agent-hello"


@activity.defn
async def greet(name: str) -> str:
    return f"Hello, {name}!"


@workflow.defn
class HelloWorkflow:
    @workflow.run
    async def run(self, name: str) -> str:
        # Effects (here: a greeting) go in activities. The workflow only decides the order.
        return await workflow.execute_activity(greet, name, start_to_close_timeout=timedelta(seconds=10))


async def run_hello(client: Client, name: str) -> str:
    async with Worker(client, task_queue=TASK_QUEUE, workflows=[HelloWorkflow], activities=[greet]):
        return await client.execute_workflow(HelloWorkflow.run, name, id=f"hello-{uuid.uuid4().hex[:8]}", task_queue=TASK_QUEUE)


async def _main(name: str) -> None:
    client = await Client.connect("localhost:7233")
    print(await run_hello(client, name))


if __name__ == "__main__":
    asyncio.run(_main(sys.argv[1] if len(sys.argv) > 1 else "world"))
