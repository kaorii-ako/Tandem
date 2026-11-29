"""Desktop control: off by default, every action needs approval, guests never get it, key names map to codes."""
import pytest

from evals.harness import make_cfg
from tandem import permissions
from tandem.tools.builtin import default_registry
from tandem.tools.desktop import key_args, png_size, portal_refusal


def test_desktop_tools_off_by_default_and_ask_first(tmp_path):
    cfg = make_cfg(tmp_path, {})
    assert not any(n.startswith("desktop_") for n in default_registry(cfg).tools)
    cfg.desktop.enabled = True
    reg = default_registry(cfg)
    names = [n for n in reg.tools if n.startswith("desktop_")]
    assert {"desktop_screenshot", "desktop_click", "desktop_type", "desktop_key"} <= set(names)
    task = {"scope_dir": None, "max_level": "L2"}
    assert {permissions.decide(cfg, task, reg.tools[n]).verdict for n in names} == {"approve"}
    guest = {**task, "owner_admin": False}
    assert {permissions.decide(cfg, guest, reg.tools[n]).verdict for n in names} == {"deny"}


def test_key_names():
    assert key_args("ctrl+s") == ["29:1", "31:1", "31:0", "29:0"]
    assert key_args("Enter") == ["28:1", "28:0"]
    with pytest.raises(ValueError):
        key_args("ctrl+banana")


def test_png_size(tmp_path):
    p = tmp_path / "x.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (1920).to_bytes(4, "big") + (1080).to_bytes(4, "big"))
    assert png_size(p) == (1920, 1080)


def test_portal_refusal_says_what_to_do():

    assert "permission-remove screenshot" in portal_refusal("code 1")
    assert "Allow" in portal_refusal("timeout")
    assert "locked" in portal_refusal("code 2")


def test_portal_script_runs_its_loop():
    import ast
    from tandem.tools.desktop import PORTAL_SHOT
    calls = {ast.unparse(n.func) for n in ast.walk(ast.parse(PORTAL_SHOT)) if isinstance(n, ast.Call)}
    assert "loop.run" in calls  # a stray comment once swallowed it and every screenshot timed out
