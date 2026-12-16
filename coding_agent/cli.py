"""Command line: run one agent.

Examples
  python -m coding_agent --agent coder --prds prds/ --workspace build/
  python -m coding_agent --agent orchestrator --prds prds/ --workspace prds/ --task "Reconcile these PRDs."
  python -m coding_agent --agent frontend --workspace prds/ --task "Write the Frontend PRD." --prds prds/product.md

Resume after a stop (for example, no credit left). The state is saved after every turn:
  python -m coding_agent --agent coder --prds prds/ --workspace build/ --state-file build.state.json
  python -m coding_agent --agent coder --workspace build/ --state-file build.state.json --resume
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import loop, providers
from .agents import PROMPT_FILES, ArchitectureError, get_agent
from .prds import CODER_TASK, PrdError, build_user_message
from .store import Ledger
from .design_library import DesignLibraryError


def _print_event(kind: str, data: dict) -> None:
    if kind == "start":
        again = f", continuing after turn {data['resumed_from_turn']}" if "resumed_from_turn" in data else ""
        print(f"[{data['agent']}] model {data['model']}, workspace {data['workspace']}{again}")
    elif kind == "turn":
        u = data["usage"]
        print(f"  turn {data['turn']}: {data['stop_reason']}  (tokens in {u['input_tokens']}, out {u['output_tokens']}, cached {u['cache_read_input_tokens']})")
    elif kind == "tool":
        flag = "ERROR " if data["is_error"] else ""
        shown = data["input"].get("path") or data["input"].get("name") or data["input"].get("query") or ""
        print(f"    {flag}{data['name']} {shown}")
    elif kind == "gate":
        print(f"  gate round {data['round']}: {len(data['problems'])} problem group(s) sent back to the model")
    elif kind == "done":
        print(f"[done] {data['status']}" + (f": {data['error']}" if data["error"] else ""))


def _build_graph(workspace: Path) -> int:
    from .tools import run_tool
    from .tools.paths import use_workspace

    if not workspace.is_dir():
        print(f"error: workspace not found: {workspace}", file=sys.stderr)
        return 2
    with use_workspace(workspace):
        result = run_tool("graph_build", {})
    print(result.content, file=sys.stderr if result.is_error else sys.stdout)
    return 2 if result.is_error else 0


def _watch_graph(workspace: Path) -> int:
    import os
    import time

    from .tools import graph
    from .tools.paths import ToolError

    if not workspace.is_dir():
        print(f"error: workspace not found: {workspace}", file=sys.stderr)
        return 2
    root = workspace.resolve()
    os.environ["CODING_AGENT_GRAPH_WATCH"] = "1"
    try:
        print(graph.build_graph(root))
    except ToolError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not graph.start_watcher(root):
        print("error: the watcher did not start. Is the package 'watchdog' installed?", file=sys.stderr)
        return 2
    process = graph._WATCHERS[root]
    print(f"Watching {root} (watcher pid {process.pid}). Log: {root / graph.GRAPH_DIR / 'watch.log'}. Press Ctrl+C to stop.", flush=True)
    try:
        while graph.watcher_running(root):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        graph.stop_watcher(root)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coding_agent", description="Run one agent of the multi-agent system.")
    parser.add_argument("--agent", choices=sorted(PROMPT_FILES))
    parser.add_argument("--build-graph", action="store_true",
                        help="Build the knowledge graph of --workspace, print its size, and stop. No agent runs.")
    parser.add_argument("--watch-graph", action="store_true",
                        help="Build the knowledge graph of --workspace, then keep it current with a live watcher until Ctrl+C. No agent runs.")
    parser.add_argument("--workspace", required=True, help="Directory where the agent reads and writes files. It is created if needed.")
    parser.add_argument("--prds", nargs="*", default=[], help="PRD files or directories (.md) to give to the agent.")
    parser.add_argument("--task", default=None, help="The task in words. The coder agent has a default task.")
    parser.add_argument("--provider", default="anthropic", choices=["anthropic", "openrouter"],
                        help="Where the model runs. 'openrouter' uses OPENROUTER_API_KEY and leaves out the Claude-only request fields.")
    parser.add_argument("--env-file", default=None,
                        help="A file to read the provider key from if it is not in the environment. Only the one key name is read.")
    parser.add_argument("--model", default=loop.DEFAULT_MODEL,
                        help="Model id. For openrouter you can use the short names: " + ", ".join(providers.OPENROUTER_MODELS) + ".")
    parser.add_argument("--max-tokens", type=int, default=loop.DEFAULT_MAX_TOKENS)
    parser.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--max-turns", type=int, default=loop.DEFAULT_MAX_TURNS)
    parser.add_argument("--run-tests", action="store_true",
                        help="Give the coder agent the run_tests tool. It runs the generated tests on this computer.")
    parser.add_argument("--state-file", default=None,
                        help="Save the state of the run to this file after every turn. If the run stops, for example "
                             "when the credit is used up, run the same command again with --resume.")
    parser.add_argument("--resume", action="store_true",
                        help="Continue the run saved in --state-file, from its last turn. Use the same --agent and "
                             "--workspace. --task and --prds are not needed. Use --max-turns to allow more turns.")
    parser.add_argument("--log-dir", default=".coding_agent_runs", help="Directory for the JSON-lines log of each run.")
    args = parser.parse_args(argv)

    if args.watch_graph:
        return _watch_graph(Path(args.workspace))
    if args.build_graph:
        return _build_graph(Path(args.workspace))
    if not args.agent:
        parser.error("--agent is required unless you use --build-graph or --watch-graph.")

    if args.resume and not args.state_file:
        parser.error("--resume needs --state-file.")
    state = None
    message = ""
    if args.resume:
        try:
            state = loop.AgentState.load(args.state_file)
        except loop.StateError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    else:
        # A new run must not replace the saved state of an earlier run: that state may be the only copy.
        if args.state_file and Path(args.state_file).exists():
            print(f"error: {args.state_file} already exists. Use --resume to continue that run, "
                  "or delete the file to start again.", file=sys.stderr)
            return 2
        task = args.task or (CODER_TASK if args.agent == "coder" else None)
        if not task:
            parser.error("--task is required for this agent.")
        if args.agent == "coder" and not args.prds:
            parser.error("the coder agent needs --prds.")

    try:
        spec = get_agent(args.agent, run_tests=args.run_tests)
        if not args.resume:
            message = build_user_message(task, args.prds)
    except (PrdError, DesignLibraryError, ArchitectureError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    log = loop.jsonl_logger(Path(args.log_dir) / f"{args.agent}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")

    def handler(kind: str, data: dict) -> None:
        _print_event(kind, data)
        log(kind, data)

    try:
        client = providers.make_client(args.provider, args.env_file)
    except providers.ProviderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    save = (lambda current: current.save(args.state_file)) if args.state_file else None
    # The ledger keeps each tool result by call id, so a continued run does not run a finished tool call again.
    ledger = Ledger(Path(str(args.state_file) + ".ledger")) if args.state_file else None
    try:
        result = loop.run_agent(spec, message, args.workspace, client=client,
                                model=providers.resolve_model(args.provider, args.model), effort=args.effort,
                                max_turns=args.max_turns, max_tokens=args.max_tokens,
                                compat=args.provider != "anthropic", on_event=handler,
                                state=state, on_state=save, ledger=ledger)
    except loop.StateError as error:  # the state is for another agent, or the run already ended
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"\nFiles written ({len(result.files_written)}):")
    for path in result.files_written:
        print(f"  {path}")
    if result.final_text:
        print("\n--- final message ---\n" + result.final_text)
    if args.state_file and result.status in ("api_error", "max_turns", "stopped"):
        print(f"\nThe state is saved in {args.state_file}. To continue from turn {result.turns}, run the same "
              "command with --resume.", file=sys.stderr)
    return 0 if result.status == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
