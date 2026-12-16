"""Chapter 3, Topic 34 (docs/TEMPORAL_PLAN.md sections 7 and 9): tell a paused review the balance is topped up.

    python -m reviewer.temporal.resume <sha>

A review that ran out of credit is in status "awaiting_funds" (see temporal.status). Top up the
account first, then run this: every paused agent continues from its last checkpoint.
"""

import argparse
import asyncio

from reviewer.temporal.start import connect, full_sha
from reviewer.temporal.workflow import ReviewWorkflow, workflow_id


async def main(argv: list[str] | None = None) -> None:
    """Send the resume signal to the commit's workflow. It does nothing if no agent is paused."""
    parser = argparse.ArgumentParser(description="Resume a review that is waiting for credit.")
    parser.add_argument("sha")
    args = parser.parse_args(argv)
    handle = (await connect()).get_workflow_handle(workflow_id(full_sha(args.sha)))
    await handle.signal(ReviewWorkflow.resume)
    print(f"Sent resume to {handle.id}")


if __name__ == "__main__":
    asyncio.run(main())
