"""The model of a worker that runs as a separate process (tests/test_worker.py). The worker loads this module with
--client-factory helpers_worker:make_client.

The model is stateless: what it answers depends only on the messages it is given, so a second worker answers the
same as the first. It writes one line for each request to the file in FAKE_MODEL_LOG, so the test can count them.
If FAKE_MODEL_SLOW is set, the Backend agent's second turn takes that many seconds: time to kill the worker.
"""

import dataclasses
import os
import time
from types import SimpleNamespace as NS

from coding_agent.agents import get_agent
from coding_agent.durable import activities
from helpers_durable import agent_of, call, reply, text
from test_loop import make_client as _scripted

# The real Frontend agent needs the design library (a git submodule). This test is about the worker, not about that.
_base = get_agent("backend")
activities.get_agent = lambda name, **kw: dataclasses.replace(_base, name=name)


def make_client():
    def stream(**kwargs):
        agent = agent_of(kwargs)
        done_turns = sum(1 for m in kwargs["messages"] if m["role"] == "assistant")
        with open(os.environ["FAKE_MODEL_LOG"], "a") as log:
            log.write(f"{agent},{len(kwargs['messages'])},{os.getpid()}\n")
        if agent == "backend" and done_turns == 1 and os.environ.get("FAKE_MODEL_SLOW"):
            time.sleep(float(os.environ["FAKE_MODEL_SLOW"]))
        if done_turns == 0:
            response = reply([call(f"{agent}-w", "write_file", path=f"{agent}.md", content=f"# {agent} PRD")], "tool_use")
        else:
            response = reply([text("Done.")])
        return _scripted(response).messages.stream(**kwargs)

    return NS(messages=NS(stream=stream))



