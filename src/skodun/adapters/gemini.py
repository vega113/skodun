"""Standalone Gemini CLI headless JSON, independent of Antigravity."""

import json
import os
from pathlib import Path
import stat
import sys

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

    def invocation_environment(self, prompt_file: Path) -> dict[str, str]:
        env = dict(os.environ)
        if sys.platform == "darwin":
            system_path = "/Library/Application Support/GeminiCli/settings.json"
        elif sys.platform == "win32":
            system_path = r"C:\ProgramData\gemini-cli\settings.json"
        else:
            system_path = "/etc/gemini-cli/settings.json"
        source = Path(env.get("GEMINI_CLI_SYSTEM_SETTINGS_PATH") or system_path)
        try:
            fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, encoding="utf-8") as config:
                if not stat.S_ISREG(os.fstat(config.fileno()).st_mode):
                    raise ValueError("Gemini CLI system settings must be a regular file")
                settings = json.load(config)
        except FileNotFoundError:
            settings = {}
        except (OSError, ValueError, RecursionError):
            raise ValueError("Could not read Gemini CLI system settings") from None
        if not isinstance(settings, dict):
            raise ValueError("Gemini CLI system settings must be a JSON object")
        hooks = settings.get("hooksConfig", {})
        if not isinstance(hooks, dict):
            raise ValueError("Gemini CLI hooksConfig must be a JSON object")
        settings["hooksConfig"] = {**hooks, "enabled": False}

        # Preserve site policy and authentication; disable hooks at the highest
        # settings precedence. The scratch directory and this file are private.
        destination = prompt_file.with_suffix(".gemini.settings.json")
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as config:
            json.dump(settings, config)
        defaults = env.get("GEMINI_CLI_SYSTEM_DEFAULTS_PATH")
        defaults_path = Path(defaults) if defaults else source.with_name("system-defaults.json")
        env["GEMINI_CLI_SYSTEM_DEFAULTS_PATH"] = str(defaults_path.absolute())
        env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] = str(destination)
        return env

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
                                stderr, diagnostic)
