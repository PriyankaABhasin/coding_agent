"""The Temporal worker: the process that runs the agents (docs/TEMPORAL_PLAN.md, phase 6).

    temporal server start-dev                                   # the server, in one terminal
    python -m coding_agent.worker --runs-dir runs --provider openrouter --env-file .env
    python -m coding_agent.web --runs-dir runs                  # the page. It starts runs and shows them.

The worker does the model calls and the tool calls. If it stops (a crash, a closed laptop, `kill`), the
runs do not stop with it: Temporal keeps them. Start the worker again and each agent continues from its
last finished step. The web server and the worker must use the same --runs-dir.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
from pathlib import Path
from typing import Any, Callable

DEFAULT_ADDRESS = "localhost:7233"


def model_client_factory(provider: str, env_file: str | None) -> Callable[[], Any]:
    """How the worker makes its model client, on the first model call. The key is read at that moment."""
    from . import providers

    def make() -> Any:
        import anthropic

        return providers.make_client(provider, env_file) or anthropic.Anthropic()

    return make


def custom_factory(spec: str) -> Callable[[], Any]:
    """`module:function`. The function returns the model client. For tests and for other model back ends."""
    module_name, _, function = spec.partition(":")
    if not module_name or not function:
        raise SystemExit("--client-factory must look like package.module:function")
    return getattr(importlib.import_module(module_name), function)


async def serve(address: str, runs_dir: str, factory: Callable[[], Any], task_queue: str, namespace: str = "default") -> None:
    from temporalio.client import Client

    from .durable.activities import make_worker
    from .store import RunStore

    client = await Client.connect(address, namespace=namespace)
    worker = make_worker(client, RunStore(runs_dir), factory, task_queue=task_queue)
    print(f"Worker ready. Temporal {address}, task queue {task_queue}, runs in {Path(runs_dir).resolve()}", flush=True)
    await worker.run()


def main(argv: list[str] | None = None) -> int:
    from .durable.activities import TASK_QUEUE

    parser = argparse.ArgumentParser(prog="coding_agent.worker", description="Run the agents for the Temporal workflows.")
    parser.add_argument("--address", default=DEFAULT_ADDRESS, help="The Temporal server. Default: %(default)s")
    parser.add_argument("--namespace", default="default")
    parser.add_argument("--task-queue", default=TASK_QUEUE)
    parser.add_argument("--runs-dir", default="coding_agent_runs", help="The run store. It must be the same for the web server.")
    parser.add_argument("--provider", default="openrouter", choices=["anthropic", "openrouter"])
    parser.add_argument("--env-file", default=None, help="Read the provider key from this file if it is not in the environment.")
    parser.add_argument("--client-factory", default=None, help="package.module:function that returns the model client (tests).")
    args = parser.parse_args(argv)
    factory = custom_factory(args.client_factory) if args.client_factory else model_client_factory(args.provider, args.env_file)
    try:
        asyncio.run(serve(args.address, args.runs_dir, factory, args.task_queue, args.namespace))
    except KeyboardInterrupt:
        print("\nWorker stopped. Runs that were in the middle of a step continue when a worker starts again.")
    except RuntimeError as error:  # for example: the server is not running
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
