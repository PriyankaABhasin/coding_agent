import os

# The tests start no graph watcher, unless a test turns it on.
os.environ.setdefault("CODING_AGENT_GRAPH_WATCH", "0")
