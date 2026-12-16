import ast
import textwrap

import pytest

from coding_agent.tools import run_tool

SAMPLE = '''\
"""Module doc."""
import os

LIMIT = 5


def helper(x):
    """Help."""
    return x + 1


class Repo:
    """A repo."""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def make(n: int) -> "Repo":
        text = """keep
   this indent"""
        return Repo(n)

    def get(self, id):
        return self.db.execute("SELECT 1 WHERE id = ?", (id,))


def last():
    return helper(1)
'''


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_ROOT", str(tmp_path))
    (tmp_path / "app.py").write_text(SAMPLE)
    return tmp_path


def ok(tool_, /, **kwargs):
    result = run_tool(tool_, kwargs)
    assert not result.is_error, result.content
    return result.content


def bad(tool_, /, **kwargs):
    result = run_tool(tool_, kwargs)
    assert result.is_error, result.content
    return result.content


def test_list_and_read_symbols():
    outline = ok("list_symbols", path="app.py")
    assert "helper: def helper(x)" in outline and "# Help." in outline
    assert "Repo.make: def make(n: int) -> 'Repo'" in outline
    assert "variables: LIMIT" in outline
    source = ok("read_symbol", path="app.py", symbol="Repo.make")
    assert "@staticmethod" in source and "return Repo(n)" in source and "def get" not in source
    assert "not found" in bad("read_symbol", path="app.py", symbol="Nope")


def test_replace_method_keeps_indent_strings_and_neighbours(workspace):
    new = textwrap.dedent('''\
        def get(self, id):
            """Fetch one row."""
            note = """a
          b"""
            return self.db.execute("SELECT 2 WHERE id = ?", (id,))
    ''')
    ok("replace_symbol", path="app.py", symbol="Repo.get", new_source=new)
    text = (workspace / "app.py").read_text()
    ast.parse(text)
    assert '    def get(self, id):\n        """Fetch one row."""' in text
    assert 'note = """a\n  b"""' in text  # lines inside the string are not indented
    assert 'text = """keep\n   this indent"""' in text  # untouched code keeps its string
    assert "def last():" in text and "def helper(x):" in text


def test_replace_rejects_bad_input(workspace):
    before = (workspace / "app.py").read_text()
    assert "named" in bad("replace_symbol", path="app.py", symbol="helper", new_source="def other(x):\n    return x\n")
    assert "syntax error" in bad("replace_symbol", path="app.py", symbol="helper", new_source="def helper(x:\n    return x\n")
    assert "exactly one" in bad("replace_symbol", path="app.py", symbol="helper", new_source="x = 1\n")
    assert "exactly one" in bad("replace_symbol", path="app.py", symbol="helper", new_source="def helper(x):\n    pass\ndef b():\n    pass\n")
    assert (workspace / "app.py").read_text() == before


def test_replace_symbol_with_decorator_range(workspace):
    ok("replace_symbol", path="app.py", symbol="Repo.make",
       new_source="@staticmethod\ndef make(n: int) -> 'Repo':\n    return Repo(n * 2)\n")
    text = (workspace / "app.py").read_text()
    assert text.count("@staticmethod") == 1 and "Repo(n * 2)" in text
    ast.parse(text)


def test_add_symbol_variants(workspace):
    ok("add_symbol", path="app.py", source="def extra():\n    return 1\n")
    ok("add_symbol", path="app.py", parent="Repo", source="def count(self):\n    return 0\n")
    ok("add_symbol", path="app.py", after="helper", source="def mid():\n    return 2\n")
    text = (workspace / "app.py").read_text()
    tree = ast.parse(text)
    top = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    assert top == ["helper", "mid", "Repo", "last", "extra"]
    repo = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    assert [m.name for m in repo.body if isinstance(m, ast.FunctionDef)] == ["__init__", "make", "get", "count"]
    assert "\n\n\ndef mid" in text and "\n\n    def count" in text
    assert "already exists" in bad("add_symbol", path="app.py", source="def extra():\n    pass\n")
    assert "not a class" in bad("add_symbol", path="app.py", parent="helper", source="def z(self):\n    pass\n")


def test_delete_symbol(workspace):
    ok("delete_symbol", path="app.py", symbol="helper")
    text = (workspace / "app.py").read_text()
    assert "def helper" not in text and "def last" in text
    ast.parse(text)
    ok("delete_symbol", path="app.py", symbol="Repo.get")
    assert "def get" not in (workspace / "app.py").read_text()


def test_delete_only_member_is_refused(workspace):
    (workspace / "one.py").write_text("class A:\n    def only(self):\n        return 1\n")
    bad("delete_symbol", path="one.py", symbol="A.only")
    assert "def only" in (workspace / "one.py").read_text()


def test_non_python_and_missing_files_are_refused(workspace):
    (workspace / "x.txt").write_text("hi")
    assert "Python files" in bad("list_symbols", path="x.txt")
    bad("list_symbols", path="nope.py")
    bad("list_symbols", path="../app.py")


def test_check_syntax(workspace):
    assert "No syntax problems" in ok("check_syntax")
    (workspace / "broken.py").write_text("def f(:\n")
    (workspace / "bad.json").write_text("{")
    out = ok("check_syntax")
    assert "broken.py:1" in out and "bad.json" in out


def write_and_check(workspace, code, name="m.py"):
    (workspace / name).write_text(textwrap.dedent(code))
    return ok("check_constraints", path=name)


def test_constraints_orm_imports(workspace):
    assert "NO-ORM" in write_and_check(workspace, "import sqlalchemy\n")
    assert "NO-ORM" in write_and_check(workspace, "from sqlalchemy.orm import Session\n")
    assert "NO-ORM" in write_and_check(workspace, "from django.db import models\n")
    assert "NO-ORM" in write_and_check(workspace, "import peewee\n")
    assert "No violations" in write_and_check(workspace, "import sqlite3\nimport psycopg\nfrom django.db import connection\n")


def test_constraints_dynamic_sql(workspace):
    cases = {
        'cur.execute(f"SELECT * FROM t WHERE id = {x}")': True,
        'cur.execute("SELECT * FROM t WHERE id = %s" % x)': True,
        'cur.execute("SELECT * FROM t WHERE id = {}".format(x))': True,
        'cur.execute("SELECT * FROM t WHERE id = " + x)': True,
        'q = f"DELETE FROM t WHERE id = {x}"\ncur.execute(q)': True,
        'cur.execute("SELECT * FROM t WHERE id = ?", (x,))': False,
        'cur.execute("SELECT a " "FROM t WHERE id = ?", (x,))': False,
        'q = "SELECT 1"\ncur.execute(q)': False,
        'cur.execute(f"SELECT * FROM {T}")  # sql-ok: T is a fixed table name': False,
    }
    for code, should_flag in cases.items():
        out = write_and_check(workspace, code + "\n")
        assert ("SQL-DYNAMIC" in out) == should_flag, (code, out)


def test_constraints_function_scope_is_separate(workspace):
    code = '''
    def a(x):
        q = f"SELECT {x}"
        return q

    def b(cur):
        q = "SELECT 1"
        cur.execute(q)
    '''
    assert "No violations" in write_and_check(workspace, code)


def test_constraints_manifests(workspace):
    (workspace / "requirements.txt").write_text("requests==2.0\nSQLAlchemy>=2\n")
    (workspace / "package.json").write_text('{"dependencies": {"express": "4", "prisma": "5"}}')
    (workspace / "pyproject.toml").write_text('[project]\nname="x"\ndependencies=["peewee>=3", "httpx"]\n')
    out = ok("check_constraints")
    assert "requirements.txt:1 [NO-ORM] dependency 'sqlalchemy'" in out
    assert "package.json:1 [NO-ORM] dependency 'prisma'" in out
    assert "pyproject.toml:1 [NO-ORM] dependency 'peewee'" in out
    assert "express" not in out and "httpx" not in out


def test_run_tests(workspace, monkeypatch):
    monkeypatch.setenv("SOME_SECRET_TOKEN", "hunter2")
    (workspace / "test_x.py").write_text(
        "import os\ndef test_ok():\n    assert 'SOME_SECRET_TOKEN' not in os.environ\n    assert 1 + 1 == 2\n"
    )
    assert ok("run_tests").startswith("PASSED")
    (workspace / "test_y.py").write_text("def test_bad():\n    assert False\n")
    assert ok("run_tests").startswith("FAILED")
