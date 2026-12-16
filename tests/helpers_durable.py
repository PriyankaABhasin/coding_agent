"""Helpers for the workflow tests: a scripted model, and a worker that uses it."""

import contextlib
import threading
import uuid
from types import SimpleNamespace as NS

from coding_agent.durable.activities import make_worker
from test_loop import call, make_client, reply, text  # noqa: F401  (re-exported for the tests)


def agent_of(kwargs):
    first = str(kwargs["messages"][0]["content"])
    for agent, task in (("product_architect", "Write the Product PRD"), ("backend", "Write the Backend PRD"),
                        ("frontend", "Write the Frontend PRD"), ("data_modelling", "Write the Data Modelling PRD"),
                        ("orchestrator", "Reconcile the PRDs"), ("coder", "Implement")):
        if task in first:
            return agent
    raise AssertionError("unknown agent: " + first[:80])


class FakeModel:
    """A scripted model. One list of items for each agent. An item is a response, an exception to raise,
    or a function (called with no arguments) that returns one of those. Thread safe: activities run in threads."""

    def __init__(self, **scripts):
        self.scripts = {name: list(items) for name, items in scripts.items()}
        self.requests = []  # (agent, number of messages), one for each model call
        self.lock = threading.Lock()

    def client(self):
        return NS(messages=NS(stream=self._stream))

    def calls(self, agent):
        return [n for a, n in self.requests if a == agent]

    def _stream(self, **kwargs):
        agent = agent_of(kwargs)
        with self.lock:
            self.requests.append((agent, len(kwargs["messages"])))
            item = self.scripts[agent].pop(0)
        if callable(item):
            item = item()
        if isinstance(item, BaseException):
            raise item
        return make_client(item).messages.stream(**kwargs)


def prd_script(agent, extra_turns=0):
    """The turns of an agent that writes its PRD, perhaps after some more tool calls, and then says it is done."""
    turns = [reply([call(f"{agent}-x{i}", "write_file", path=f"{agent}-note{i}.txt", content="note")], "tool_use") for i in range(extra_turns)]
    return turns + [reply([call(f"{agent}-w", "write_file", path=f"{agent}.md", content=f"# {agent} PRD")], "tool_use"),
                    reply([text("Done.")])]


def new_queue():
    return "test-" + uuid.uuid4().hex[:8]


@contextlib.asynccontextmanager
async def running_worker(client, store, model, queue):
    async with make_worker(client, store, model.client, task_queue=queue):
        yield


class WorkerThread:
    """A Temporal worker in its own thread and event loop, like a worker process. `stop()` ends it.
    The web tests use it, because the web server has its own loop in a thread of the test process."""

    def __init__(self, address, store, model, queue):
        import asyncio

        self.address, self.store, self.model, self.queue = address, store, model, queue
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.stop_event = None
        self.thread = threading.Thread(target=lambda: self.loop.run_until_complete(self._main()), daemon=True)

    async def _main(self):
        import asyncio

        from temporalio.client import Client

        self.stop_event = asyncio.Event()
        client = await Client.connect(self.address)
        async with make_worker(client, self.store, self.model.client, task_queue=self.queue):
            self.ready.set()
            await self.stop_event.wait()

    def start(self):
        self.thread.start()
        assert self.ready.wait(30), "the worker did not start"
        return self

    def stop(self):
        self.loop.call_soon_threadsafe(self.stop_event.set)
        self.thread.join(30)
