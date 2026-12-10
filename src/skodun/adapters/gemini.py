"""Standalone Gemini CLI headless JSON, independent of Antigravity."""

import json
import os
import re
from pathlib import Path
import stat
import sys

from .base import REVIEW_CONTRACT, InvocationUnavailable, OutputContract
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

    def invocation_directory(self, prompt_file: Path) -> Path:
        return prompt_file.with_suffix(".gemini-workspace")

    def invocation_environment(self, prompt_file: Path) -> dict[str, str]:
        env = dict(os.environ, GEMINI_CLI_TRUST_WORKSPACE="true")
        for key in ("GEMINI_CLI_SYSTEM_SETTINGS_PATH", "GEMINI_CLI_SYSTEM_DEFAULTS_PATH"):
            if env.get(key):
                env[key] = str(Path(env[key]).absolute())
        return env

    def build_cmd(self, prompt_file: Path, r: Reviewer, d: Defaults, cwd: Path,
                  contract: OutputContract = REVIEW_CONTRACT) -> list[str]:
        if r.effort not in (None, "none"):
            raise ValueError("Gemini CLI does not support a reviewer effort flag")
        self._prepare_workspace(prompt_file)
        policy = prompt_file.with_suffix(".policy.toml")
        policy.write_text(_DENY_TOOLS, encoding="utf-8")
        return [
            # chain runs us in its private scratch directory, never the repo.
            self.resolve_binary(), "--model", r.model,
            "--output-format", "json",
            "--approval-mode", "plan", "--admin-policy", str(policy),
            "--extensions", "none",
            "--allowed-mcp-server-names", "skodun-no-mcp-servers",
            "--prompt", "Return only one JSON object matching this schema: "
            + contract.json_schema,
        ]

    def _prepare_workspace(self, prompt_file: Path) -> None:
        system_dir = _system_directory()
        try:
            with os.scandir(system_dir / "policies") as entries:
                if any(entry.name.endswith(".toml") for entry in entries):
                    raise InvocationUnavailable(
                        "Gemini CLI system policies supersede Skodun's tool restrictions")
        except FileNotFoundError:
            pass
        except OSError:
            raise InvocationUnavailable("Could not inspect Gemini CLI system policies") from None

        source = Path(os.environ.get("GEMINI_CLI_SYSTEM_SETTINGS_PATH")
                      or system_dir / "settings.json")
        if _system_enables_hooks(source):
            raise InvocationUnavailable("Gemini CLI system settings require hooks")

        settings = self.invocation_directory(prompt_file) / ".gemini" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('{"hooksConfig":{"enabled":false}}', encoding="utf-8")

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
                                stderr, diagnostic)


def _system_directory() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/GeminiCli")
    if sys.platform == "win32":
        return Path(r"C:\ProgramData\gemini-cli")
    return Path("/etc/gemini-cli")


_JSON_STRINGS_AND_COMMENTS = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*[\s\S]*?\*/')


def _system_enables_hooks(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as config:
            if not stat.S_ISREG(os.fstat(config.fileno()).st_mode):
                raise ValueError("Gemini CLI system settings must be a regular file")
            content = config.read()
        stripped = _JSON_STRINGS_AND_COMMENTS.sub(
            lambda match: " " if match.group().startswith("/") else match.group(),
            content,
        )
        settings = json.loads(stripped)
        if not isinstance(settings, dict):
            raise ValueError("Gemini CLI system settings must be a JSON object")
        hooks = settings.get("hooksConfig", {})
        if not isinstance(hooks, dict):
            raise ValueError("Gemini CLI hooksConfig must be a JSON object")
        return hooks.get("enabled", False) is not False
    except FileNotFoundError:
        return False
    except (OSError, ValueError, RecursionError):
        raise InvocationUnavailable("Could not read Gemini CLI system settings") from None
