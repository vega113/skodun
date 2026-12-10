"""Claude Code print mode with an explicit model and structured output."""

from pathlib import Path

from .base import REVIEW_CONTRACT, OutputContract
from .headless import StdinReviewCLI, classify_failure, json_object, resolve_cli_binary, result
from ..config import Defaults, Reviewer

CLAUDE_COMPLETE = "claude:success"


class ClaudeCodeAdapter(StdinReviewCLI):
    name = "claude"
    provider = "claude-code"

    def resolve_binary(self) -> str:
        return resolve_cli_binary("SKODUN_CLAUDE_BIN", "claude")

    def effort_map(self) -> dict[str, str]:
        return {"none": "low", "low": "low", "medium": "medium", "high": "high", "max": "max"}

    def build_cmd(self, prompt_file: Path, r: Reviewer, d: Defaults, cwd: Path,
                  contract: OutputContract = REVIEW_CONTRACT) -> list[str]:
        cmd = [
            self.resolve_binary(), "--print", "--output-format", "json",
            "--safe-mode", "--setting-sources", "", "--strict-mcp-config",
            "--tools", "", "--no-session-persistence", "--model", r.model,
            "--json-schema", contract.json_schema,
        ]
        if r.effort is not None:
            effort = self.effort_map().get(r.effort)
            if effort is None:
                raise ValueError(f"Claude Code does not support effort {r.effort!r}")
            cmd.extend(("--effort", effort))
        return cmd

    def parse(self, stdout, stderr, contract=REVIEW_CONTRACT):
        envelope = json_object(stdout)
        complete = (
            envelope.get("type") == "result"
            and envelope.get("subtype") == "success"
            and envelope.get("is_error") is False
            and not envelope.get("errors")
            and envelope.get("stop_reason") in ("end_turn", None)
        )
        return result(
            envelope.get("structured_output") if complete else None,
            contract, CLAUDE_COMPLETE if complete else None,
            "" if complete else "Claude Code did not finish successfully",
        )

    def classify(self, rc, stdout, stderr, contract=REVIEW_CONTRACT):
        envelope = json_object(stdout)
        diagnostics = []
        errors = envelope.get("errors")
        if isinstance(errors, list):
            diagnostics.extend(message for message in errors if isinstance(message, str))
        message = envelope.get("result")
        if envelope.get("is_error") is True and isinstance(message, str):
            diagnostics.append(message)
        return classify_failure(rc, self.parse(stdout, stderr, contract),
                                stderr, "\n".join(diagnostics))
