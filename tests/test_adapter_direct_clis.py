"""Conformance and invocation tests for the two standalone review CLIs."""

import json
import os
from pathlib import Path

import pytest

from skodun.adapters import NORMAL_STOP_REASONS, REFUTER_CONTRACT, get_adapter
from skodun.config import EFFORTS, Defaults, Reviewer
from tests.adapter_conformance import (  # noqa: F401
    AdapterConformance,
    test_coverage_gate_fails_without_a_conformance_subclass,
    test_every_registered_adapter_has_conformance_coverage,
    test_load_fixture_rejects_a_malformed_rc,
)

FIXTURES = Path(__file__).parent / "fixtures" / "adapters"


class TestClaudeConformance(AdapterConformance):
    provider_id = "claude-code"
    fixture_dir = FIXTURES / "claude-code"

    def adapter(self):
        return get_adapter(self.provider_id)

    def effort_reject_case(self):
        return None


class TestGeminiConformance(AdapterConformance):
    provider_id = "gemini-cli"
    fixture_dir = FIXTURES / "gemini-cli"

    def adapter(self):
        return get_adapter(self.provider_id)

    def effort_reject_cases(self):
        return tuple(
            (Reviewer(name="f", provider=self.provider_id, model="gemini-3.8-flash",
                      effort=effort), "effort")
            for effort in sorted(EFFORTS - {"none"})
        )


@pytest.mark.parametrize(("provider", "binary", "model"), [
    ("claude-code", "claude", "claude-sonnet-5-5"),
    ("gemini-cli", "gemini", "gemini-3.8-flash"),
])
def test_direct_invocation_keeps_prompt_off_argv(
    tmp_path, monkeypatch, provider, binary, model,
):
    monkeypatch.setenv(f"SKODUN_{binary.upper()}_BIN", f"/bin/{binary}")
    prompt = tmp_path / "review.prompt.txt"
    prompt.write_text("large private diff", encoding="utf-8")
    adapter = get_adapter(provider)
    reviewer = Reviewer(name="f", provider=provider, model=model, effort="none")
    argv = adapter.build_cmd(prompt, reviewer, Defaults(), Path("/project"),
                             REFUTER_CONTRACT)
    assert argv[0] == f"/bin/{binary}"
    assert argv[argv.index("--model") + 1] == model
    assert adapter.stdin_from_prompt_file
    assert adapter.invocation_directory(prompt) == tmp_path
    assert all("large private diff" not in arg for arg in argv)
    assert any(REFUTER_CONTRACT.json_schema in arg for arg in argv)
    if binary == "claude":
        assert argv[argv.index("--tools") + 1] == ""
        assert "--safe-mode" in argv
        assert argv[argv.index("--effort") + 1] == "low"
    else:
        assert "--skip-trust" in argv
        assert argv[argv.index("--approval-mode") + 1] == "plan"
        policy = Path(argv[argv.index("--admin-policy") + 1])
        assert 'toolName = "*"' in policy.read_text()
        assert 'decision = "deny"' in policy.read_text()


@pytest.mark.parametrize("provider", ["claude-code", "gemini-cli"])
def test_direct_completion_is_recognized_in_batch_aggregation(provider):
    from tests.adapter_conformance import load_fixture

    fixture = load_fixture(FIXTURES / provider / "healthy.txt")
    parsed = get_adapter(provider).parse(fixture.stdout, fixture.stderr)
    assert parsed.stop_reason in NORMAL_STOP_REASONS


@pytest.mark.parametrize(("provider", "binary"), [
    ("claude-code", "claude"), ("gemini-cli", "gemini"),
])
@pytest.mark.parametrize("path_entry", ["tools", ""])
def test_relative_path_entries_resolve_before_scratch(
    tmp_path, monkeypatch, provider, binary, path_entry,
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join((path_entry, "/no-such-bin")))
    tools = tmp_path / path_entry
    tools.mkdir(exist_ok=True)
    cli = tools / binary
    cli.touch(mode=0o700)
    adapter = get_adapter(provider)
    assert adapter.resolve_binary() == str(cli)


@pytest.mark.parametrize(("provider", "envelope"), [
    ("claude-code", {"type": "result", "subtype": "success", "is_error": False,
                     "structured_output": {"findings": []}}),
    ("gemini-cli", {"response": '{"findings":[]}', "stats": {}}),
])
def test_incomplete_payload_is_retryable(provider, envelope):
    adapter = get_adapter(provider)
    body = json.dumps(envelope).encode()
    assert adapter.classify(0, body, b"").kind == "degraded"
    assert not adapter.parse(body, b"").parse_ok


def test_gemini_disables_hooks_without_changing_system_settings(tmp_path, monkeypatch):
    source = tmp_path / "settings.json"
    original = {"hooksConfig": {"enabled": True},
                "security": {"auth": {"enforcedType": "oauth-personal"}}}
    source.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setenv("GEMINI_CLI_SYSTEM_SETTINGS_PATH", str(source))
    monkeypatch.delenv("GEMINI_CLI_SYSTEM_DEFAULTS_PATH", raising=False)
    env = get_adapter("gemini-cli").invocation_environment(tmp_path / "prompt.txt")
    settings_path = Path(env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"])
    assert settings_path != source
    assert settings_path.stat().st_mode & 0o777 == 0o600
    assert json.loads(settings_path.read_text()) == {
        **original, "hooksConfig": {"enabled": False},
    }
    assert json.loads(source.read_text()) == original
    assert env["GEMINI_CLI_SYSTEM_DEFAULTS_PATH"] == str(tmp_path / "system-defaults.json")


@pytest.mark.parametrize(("provider", "body"), [
    ("claude-code", b'{"type":"result","subtype":"success","is_error":false,'
                    b'"structured_output":{"summary":"s","findings":[{}],"findings":[]}}'),
    ("gemini-cli", json.dumps({"stats": {}, "response":
                   '{"summary":"s","findings":[{}],"findings":[]}'}).encode()),
])
def test_duplicate_findings_field_does_not_certify(provider, body):
    adapter = get_adapter(provider)
    assert not adapter.parse(body, b"").parse_ok
    assert adapter.classify(0, body, b"").kind == "degraded"


def test_gemini_rejects_nonregular_settings(tmp_path, monkeypatch):
    fifo = tmp_path / "settings.json"
    os.mkfifo(fifo)
    monkeypatch.setenv("GEMINI_CLI_SYSTEM_SETTINGS_PATH", str(fifo))
    with pytest.raises(ValueError, match="Could not read"):
        get_adapter("gemini-cli").invocation_environment(tmp_path / "prompt.txt")


@pytest.mark.parametrize(("provider", "body"), [
    ("claude-code", b'{"type":"result","subtype":"success","is_error":false,'
                    b'"structured_output":{"summary":"s","findings":[]},"cost":NaN}'),
    ("gemini-cli", json.dumps({"stats": {"invalid": float("nan")},
                               "response": '{"summary":"s","findings":[]}'}).encode()),
])
def test_nonstandard_json_constants_do_not_certify(provider, body):
    adapter = get_adapter(provider)
    assert not adapter.parse(body, b"").parse_ok
    assert adapter.classify(0, body, b"").kind == "degraded"
