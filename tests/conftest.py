import os

# The tests start no graph watcher, unless a test turns it on.
os.environ.setdefault("CODING_AGENT_GRAPH_WATCH", "0")


# ---- a real Temporal server for the workflow tests -------------------------------------------
# The tests start the development server of the Temporal CLI (`temporal server start-dev`) once per
# test session, on a free port, with its history in memory. They are skipped if the CLI is not found.
# Set TEMPORAL_CLI to its path if it is not on PATH.

import shutil
import socket
import subprocess
import time

import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def temporal_address(tmp_path_factory):
    cli = os.environ.get("TEMPORAL_CLI") or shutil.which("temporal")
    if not cli:
        pytest.skip("the Temporal CLI is not installed (brew install temporal), so the workflow tests are skipped")
    pytest.importorskip("temporalio")
    port = _free_port()
    log = (tmp_path_factory.mktemp("temporal") / "server.log").open("w")
    process = subprocess.Popen(
        [cli, "server", "start-dev", "--headless", "--ip", "127.0.0.1", "--port", str(port), "--ui-port", str(_free_port()),
         "--log-level", "error"], stdout=log, stderr=log)
    address = f"127.0.0.1:{port}"
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            if process.poll() is not None:
                pytest.fail("the Temporal dev server stopped at start. See " + log.name)
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.3)
        else:
            pytest.fail("the Temporal dev server did not start in 60 seconds")
        time.sleep(1)  # the port is open a moment before the server answers
        yield address
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture
def plain_agents(monkeypatch):
    """Every agent of the flow gets the plain spec of `backend`. The real frontend agent needs the design
    library (a git submodule) and its required tool; tests of saving and of workflows are not about that."""
    import dataclasses

    from coding_agent import pipeline
    from coding_agent.agents import get_agent

    base = get_agent("backend")
    plain = lambda name, **kw: dataclasses.replace(base, name=name)  # noqa: E731
    monkeypatch.setattr(pipeline, "get_agent", plain)
    try:
        from coding_agent.durable import activities
    except ImportError:  # temporalio is not installed
        return
    monkeypatch.setattr(activities, "get_agent", plain)
