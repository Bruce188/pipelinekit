"""Check the registered Serena interface without disclosing configuration."""

import json

import pytest
from check_fixtures import check, edit_json


def test_serena_without_tools_warns_once_and_keeps_config_private(kit):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=True))
    servers = {
        "serena": {"args": ["start-mcp-server", "PLANTED_ARG"]},
        "PLANTED_SERVER": {"args": ["--agent-interface", "tools"]},
    }
    config = kit["user"] / ".claude.json"
    config.write_text(json.dumps({"mcpServers": servers}))
    rc, out = check(kit)
    assert rc == 0 and out.count("[warn]") == 1, out
    assert "[warn] serena" in out and "--agent-interface tools" in out
    assert "fix: upgrade serena" in out and "run the installer again" in out
    assert "PLANTED" not in out

    servers["serena"]["args"] += ["--agent-interface", "repl", "tools"]
    config.write_text(json.dumps({"mcpServers": servers}))
    rc, out = check(kit, "--quick", "--json")
    assert rc == 0 and "PLANTED" not in out, out
    assert json.loads(out)["counts"]["warn"] == 1


@pytest.mark.parametrize(
    ("enabled", "args"),
    [
        (
            True,
            ["start-mcp-server", "--agent-interface", "tools", "--project-from-cwd"],
        ),
        (True, ["start-mcp-server", "--agent-interface=tools"]),
        (False, ["start-mcp-server"]),
        ("true", ["start-mcp-server"]),
    ],
)
def test_serena_with_tools_or_skipped_is_quiet(kit, enabled, args):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=enabled))
    config = {"mcpServers": {"serena": {"args": args}}}
    (kit["user"] / ".claude.json").write_text(json.dumps(config))
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[warn]" not in out, out


@pytest.mark.parametrize(
    "data",
    [
        None,
        "directory",
        b"{PLANTED",
        b"\xff",
        b"{}",
        b'{"mcpServers":[]}',
        b'{"mcpServers":{"serena":{"args":"PLANTED"}}}',
        b'{"mcpServers":{"serena":{"args":[null]}}}',
    ],
)
def test_serena_without_readable_registration_is_quiet(kit, data):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=True))
    path = kit["user"] / ".claude.json"
    if data == "directory":
        path.mkdir()
    elif data is not None:
        path.write_bytes(data)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[warn]" not in out and "PLANTED" not in out, out
