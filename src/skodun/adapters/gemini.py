"""Standalone Gemini CLI headless JSON, independent of Antigravity."""

from pathlib import Path

from .base import REVIEW_CONTRACT, OutputContract
from .headless import StdinReviewCLI, classify_failure, json_object, resolve_cli_binary, result
from ..config import Defaults, Reviewer

GEMINI_COMPLETE = "gemini:response"
_DENY_TOOLS = '[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n'


class GeminiCLIAdapter(StdinReviewCLI):
    name = "gemini"
    provider = "gemini-cli"

    def resolve_binary(self) -> str:
        return resolve_cli_binary("SKODUN_GEMINI_BIN", "gemini")

    def effort_map(self) -> dict[str, str]:
        return {}

    def build_cmd(self, prompt_file: Path, r: Reviewer, d: Defaults, cwd: Path,
                  contract: OutputContract = REVIEW_CONTRACT) -> list[str]:
        if r.effort not in (None, "none"):
            raise ValueError("Gemini CLI does not support a reviewer effort flag")
        policy = prompt_file.with_suffix(".policy.toml")
        policy.write_text(_DENY_TOOLS, encoding="utf-8")
        return [
            # chain runs us in its private scratch directory, never the repo.
            self.resolve_binary(), "--skip-trust", "--model", r.model,
            "--output-format", "json",
            "--approval-mode", "plan", "--admin-policy", str(policy),
            "--extensions", "none",
            "--allowed-mcp-server-names", "skodun-no-mcp-servers",
            "--prompt", "Return only one JSON object matching this schema: "
            + contract.json_schema,
        ]

    def parse(self, stdout, stderr, contract=REVIEW_CONTRACT):
        envelope = json_object(stdout)
        complete = (
            envelope.get("error") is None
            and isinstance(envelope.get("response"), str)
            and isinstance(envelope.get("stats"), dict)
        )
        return result(
            envelope["response"] if complete else None, contract,
            GEMINI_COMPLETE if complete else None,
            "" if complete else "Gemini CLI did not finish successfully",
        )

    def classify(self, rc, stdout, stderr, contract=REVIEW_CONTRACT):
        error = json_object(stdout).get("error")
        diagnostic = ""
        if isinstance(error, dict):
            diagnostic = " ".join(
                value for key in ("type", "message", "status")
                if isinstance(value := error.get(key), str)
            )
        return classify_failure(rc, self.parse(stdout, stderr, contract),
                                stderr, diagnostic, cache_quota=False)
