"""Conformance and invocation tests for the two standalone review CLIs."""

import json
import os
from pathlib import Path

import pytest

from skodun.adapters import NORMAL_STOP_REASONS, REFUTER_CONTRACT, get_adapter
from skodun.adapters import gemini as gemini_module
from skodun.adapters.base import InvocationUnavailable
from skodun.config import EFFORTS, Defaults, Reviewer
from tests.adapter_conformance import (  # noqa: F401
    AdapterConformance,
    test_coverage_gate_fails_without_a_conformance_subclass,
    test_every_registered_adapter_has_conformance_coverage,
    test_load_fixture_rejects_a_malformed_rc,
)

FIXTURES = Path(__file__).parent / "fixtures" / "adapters"


@pytest.fixture(autouse=True)
def _isolate_gemini_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(gemini_module, "_system_directory", lambda: tmp_path)
    monkeypatch.delenv("GEMINI_CLI_SYSTEM_SETTINGS_PATH", raising=False)
    monkeypatch.delenv("GEMINI_CLI_SYSTEM_DEFAULTS_PATH", raising=False)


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
    directory = adapter.invocation_directory(prompt)
    assert directory == tmp_path or directory.parent == tmp_path
    assert all("large private diff" not in arg for arg in argv)
    assert any(REFUTER_CONTRACT.json_schema in arg for arg in argv)
    if binary == "claude":
        assert argv[argv.index("--tools") + 1] == ""
        assert "--safe-mode" in argv
        assert argv[argv.index("--effort") + 1] == "low"
    else:
        assert adapter.invocation_environment(prompt)["GEMINI_CLI_TRUST_WORKSPACE"] == "true"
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
    assert adapter.classify(0, body, b"Warning: authentication_error").kind == "degraded"
    assert not adapter.parse(body, b"").parse_ok


def test_gemini_disables_hooks_without_changing_system_settings(tmp_path, monkeypatch):
    source = tmp_path / "settings.json"
    original = (
        '{/* Team settings */ "security": {"auth": {"enforcedType": "oauth-personal"}},'
        '"url": "https://example.test/*string*/"}'
    )
    source.write_text(original, encoding="utf-8")
    monkeypatch.setenv("GEMINI_CLI_SYSTEM_SETTINGS_PATH", str(source))
    adapter = get_adapter("gemini-cli")
    prompt = tmp_path / "prompt.txt"
    reviewer = Reviewer(name="f", provider="gemini-cli", model="gemini-4-neon")
    adapter.build_cmd(prompt, reviewer, Defaults(), tmp_path)
    env = adapter.invocation_environment(prompt)
    assert env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] == str(source)
    settings = adapter.invocation_directory(prompt) / ".gemini" / "settings.json"
    assert json.loads(settings.read_text()) == {"hooksConfig": {"enabled": False}}
    assert source.read_text() == original


@pytest.mark.parametrize(("settings_path", "text", "message"), [
    ("settings.json", '{// enforced\n"hooksConfig": {"enabled": true}}', "require hooks"),
    ("policies/site.toml", "", "system policies supersede"),
    ("settings.json", '{"hooksConfig": {},}', "Could not read"),
])
def test_gemini_refuses_conflicting_or_invalid_system_settings(
    tmp_path, settings_path, text, message,
):
    source = tmp_path / settings_path
    source.parent.mkdir(exist_ok=True)
    source.write_text(text, encoding="utf-8")
    adapter = get_adapter("gemini-cli")
    reviewer = Reviewer(name="f", provider="gemini-cli", model="gemini-4-neon")
    with pytest.raises(InvocationUnavailable, match=message):
        adapter.build_cmd(tmp_path / "prompt.txt", reviewer, Defaults(), tmp_path)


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
    adapter = get_adapter("gemini-cli")
    reviewer = Reviewer(name="f", provider="gemini-cli", model="gemini-4-neon")
    with pytest.raises(InvocationUnavailable, match="Could not read"):
        adapter.build_cmd(tmp_path / "prompt.txt", reviewer, Defaults(), tmp_path)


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
