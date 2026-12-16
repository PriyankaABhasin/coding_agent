"""read_file tool: read a text file (or list a directory) inside the workspace."""

from __future__ import annotations

from .paths import ToolError, resolve_in_workspace, workspace_root

MAX_FILE_BYTES = 10 * 1024 * 1024  # refuse files larger than 10 MB
DEFAULT_LIMIT = 2000  # lines returned when the model gives no limit
MAX_LINE_CHARS = 2000  # longer lines are cut
MAX_OUTPUT_CHARS = 100_000  # hard cap on the size of one result


def read_file(path: str, offset: int = 1, limit: int = DEFAULT_LIMIT) -> str:
    if not isinstance(offset, int) or offset < 1:
        raise ToolError("offset must be a whole number of 1 or more.")
    if not isinstance(limit, int) or limit < 1:
        raise ToolError("limit must be a whole number of 1 or more.")

    root = workspace_root()
    target = resolve_in_workspace(path, root)
    if not target.exists():
        raise ToolError(f"file not found: {target.relative_to(root)}")

    if target.is_dir():
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        shown = entries[:500]
        text = "\n".join(shown) if shown else "(empty directory)"
        if len(entries) > len(shown):
            text += f"\n... {len(entries) - len(shown)} more entries not shown"
        return f"Directory {target.relative_to(root) or '.'}:\n{text}"

    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ToolError(f"file is {size} bytes. The limit is {MAX_FILE_BYTES} bytes.")
    with target.open("rb") as handle:
        head = handle.read(8192)
        if b"\x00" in head:
            raise ToolError("file looks like binary data. This tool reads text files only.")
        handle.seek(0)
        try:
            lines = handle.read().decode("utf-8").splitlines()
        except UnicodeDecodeError:
            raise ToolError("file is not valid UTF-8 text.") from None

    total = len(lines)
    if total == 0:
        return "(file is empty)"
    if offset > total:
        raise ToolError(f"offset {offset} is past the end of the file ({total} lines).")

    end = min(offset - 1 + limit, total)
    out: list[str] = []
    used = 0
    for number in range(offset, end + 1):
        line = lines[number - 1]
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + " [line cut]"
        row = f"{number:>6}\t{line}"
        if used + len(row) > MAX_OUTPUT_CHARS:
            end = number - 1
            break
        out.append(row)
        used += len(row) + 1

    footer = f"(lines {offset}-{end} of {total})"
    if end < total:
        footer += f" Use offset={end + 1} to read more."
    return "\n".join(out) + "\n" + footer
