"""Tests for reviewer/toolset.py: the four raw tools, in a temp folder."""

import pytest

from reviewer import toolset as t


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app.py").write_text("import os\nx = 1\nos.system(cmd)\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("x = 2\n")
    return tmp_path


def test_read_numbers_lines_and_slices(root):
    assert t.read_file(root, "app.py", 2, 3) == "2: x = 1\n3: os.system(cmd)"


def test_read_missing_and_escape(root):
    with pytest.raises(t.ToolError, match="does not exist"):
        t.read_file(root, "nope.py")
    with pytest.raises(t.ToolError, match="outside"):
        t.read_file(root, "../secret.txt")


def test_write_creates_folders_and_blocks_escape(root):
    t.write_file(root, "new/dir/f.txt", "hi")
    assert (root / "new/dir/f.txt").read_text() == "hi"
    with pytest.raises(t.ToolError, match="outside"):
        t.write_file(root, "../evil.txt", "x")


def test_edit_requires_exactly_one_match(root):
    t.edit_file(root, "app.py", "x = 1", "x = 99")
    assert "x = 99" in (root / "app.py").read_text()
    with pytest.raises(t.ToolError, match="found 0"):
        t.edit_file(root, "app.py", "absent", "y")
    with pytest.raises(t.ToolError, match="found 3"):
        t.edit_file(root, "app.py", "o", "y")  # "o" appears three times: ambiguous


def test_find_and_search(root):
    assert t.find_files(root, "*.py") == ["app.py", "sub/b.py"]
    hits = t.search_text(root, "x = ")
    assert [(m.path, m.line) for m in hits] == [("app.py", 2), ("sub/b.py", 1)]
    assert t.search_text(root, r"os\.\w+\(", regex=True)[0].line == 3
    with pytest.raises(t.ToolError, match="bad regex"):
        t.search_text(root, "(", regex=True)


def test_run_command_allow_list_and_output(root):
    result = t.run_command(root, ["python", "-c", "print('hi')"])
    assert (result.returncode, result.output.strip()) == (0, "hi")
    with pytest.raises(t.ToolError, match="not allowed"):
        t.run_command(root, ["curl", "example.com"])
    with pytest.raises(t.ToolError, match="timed out"):
        t.run_command(root, ["python", "-c", "import time; time.sleep(5)"], timeout=0.5)
