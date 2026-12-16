from types import SimpleNamespace as NS

import pytest

from tools import default_registry
from tools.web_search import make_web_search


class FakeClient:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.responses.pop(0)


def resp(content, stop="end_turn"):
    return NS(content=content, stop_reason=stop)


@pytest.fixture
def reg(tmp_path):
    return default_registry(str(tmp_path), search_client=FakeClient())


def test_specs_have_descriptions_and_schemas(reg):
    specs = {s["name"]: s for s in reg.specs()}
    assert set(specs) == {"find", "read", "write", "web_search"}
    for s in specs.values():
        assert len(s["description"]) > 80 and s["input_schema"]["additionalProperties"] is False


def test_write_then_read_roundtrip(reg):
    r = reg.execute("write", {"path": "prd/a.md", "content": "# T\nline2\n"})
    assert not r.is_error and "Created prd/a.md" in r.content
    r = reg.execute("read", {"path": "prd/a.md"})
    assert r.content == "1\t# T\n2\tline2"


def test_write_overwrite_flag(reg):
    reg.execute("write", {"path": "a.txt", "content": "x"})
    r = reg.execute("write", {"path": "a.txt", "content": "y", "overwrite": False})
    assert r.is_error and "already exists" in r.content
    assert "Overwrote" in reg.execute("write", {"path": "a.txt", "content": "y"}).content


@pytest.mark.parametrize("path", ["../x.txt", "/etc/passwd", "a/../../x"])
def test_paths_outside_workspace_rejected(reg, path):
    assert reg.execute("write", {"path": path, "content": "x"}).is_error
    assert reg.execute("read", {"path": path}).is_error


def test_symlink_escape_rejected(reg, tmp_path):
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("s")
    (tmp_path / "link").symlink_to(outside)
    assert "outside the workspace" in reg.execute("read", {"path": "link"}).content


def test_read_paging_and_errors(reg):
    reg.execute("write", {"path": "big.txt", "content": "\n".join(str(i) for i in range(10))})
    r = reg.execute("read", {"path": "big.txt", "offset": 3, "limit": 2})
    assert r.content.startswith("3\t2\n4\t3") and "offset=5" in r.content
    assert reg.execute("read", {"path": "nope"}).is_error
    assert reg.execute("read", {"path": "big.txt", "offset": 99}).is_error
    assert reg.execute("read", {"path": "."}).is_error


def test_read_binary_rejected(reg, tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\xff\xfe\x00")
    assert "UTF-8" in reg.execute("read", {"path": "b.bin"}).content


def test_unknown_tool_and_bad_args(reg):
    assert reg.execute("nope", {}).is_error
    assert "invalid arguments" in reg.execute("read", {"bogus": 1}).content


def test_web_search_formats_answer_and_sources():
    block_text = NS(type="text", text="Python 3.13 is current.",
                    citations=[NS(url="https://python.org", title="Python")])
    result = NS(type="web_search_tool_result",
                content=[NS(url="https://python.org", title="Python"), NS(url="https://x.org", title="X")])
    c = FakeClient(resp([NS(type="server_tool_use", input={"query": "q"}), result, block_text]))
    out = make_web_search(c).run("python version", allowed_domains=["python.org"])
    assert out.startswith("Python 3.13 is current.") and "[2] X - https://x.org" in out
    sent = c.calls[0]
    assert sent["tools"][0]["type"] == "web_search_20260318" and sent["tools"][0]["allowed_domains"] == ["python.org"]


def test_web_search_resumes_on_pause_turn():
    c = FakeClient(resp([NS(type="server_tool_use", input={"query": "q"})], "pause_turn"),
                   resp([NS(type="text", text="done", citations=None)]))
    assert make_web_search(c).run("q") == "done"
    assert c.calls[1]["messages"][-1]["role"] == "assistant" and len(c.calls) == 2


def test_web_search_error_object_and_bad_input():
    err = NS(type="web_search_tool_result", content=NS(error_code="max_uses_exceeded"))
    r = default_registry("/tmp/mac-ws-test", FakeClient(resp([err]))).execute("web_search", {"query": "q"})
    assert r.is_error and "max_uses_exceeded" in r.content
    both = default_registry("/tmp/mac-ws-test", FakeClient()).execute(
        "web_search", {"query": "q", "allowed_domains": ["a"], "blocked_domains": ["b"]})
    assert both.is_error


def test_web_search_gives_up_if_always_paused():
    c = FakeClient(*[resp([], "pause_turn")] * 4)
    r = default_registry("/tmp/mac-ws-test", c).execute("web_search", {"query": "q"})
    assert r.is_error and "did not finish" in r.content
