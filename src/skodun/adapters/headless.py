"""Shared final-envelope validation for the standalone review CLIs."""

import json
import os
import shutil
from pathlib import Path

from .base import (
    REVIEW_CONTRACT, UNAVAILABLE_RC, ClassifyResult, OutputContract, ParseResult, _ask,
)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def json_value(raw: bytes | str) -> object:
    try:
        return json.loads(raw, object_pairs_hook=_unique_keys,
                          parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None


def json_object(raw: bytes) -> dict:
    value = json_value(raw)
    return value if isinstance(value, dict) else {}


def result(candidate: object, contract: OutputContract,
           stop: str | None, failure: str = "") -> ParseResult:
    if isinstance(candidate, str):
        candidate = json_value(candidate)
    valid = isinstance(candidate, dict) and _ask(contract.validate, candidate)
    review = valid and contract is REVIEW_CONTRACT
    if not valid and not failure:
        failure = f"CLI response did not satisfy the {contract.name} contract"
    return ParseResult(
        valid, candidate["findings"] if review else [],
        candidate["summary"] if review else "", stop,
        bool(failure), failure, candidate if valid else None,
    )


def classify_failure(rc: int, parsed: ParseResult, stderr: bytes,
                     diagnostic: str = "") -> ClassifyResult:
    if rc == UNAVAILABLE_RC:
        return ClassifyResult("unavailable", "binary", "CLI binary is unavailable")
    # Never let errors in the diff or model response influence fallback.
    # Report the category without copying potentially sensitive CLI output.
    if not parsed.parse_ok and parsed.stop_reason is None:
        errors = (stderr.decode("utf-8", "replace") + "\n" + diagnostic).lower()
        if "credit balance is too low" in errors:
            return ClassifyResult("unavailable", "quota",
                                  "CLI reported exhausted account credits")
        for category, signals in (
            ("other", ("resource_exhausted", "resource has been exhausted", "rate_limit_error",
                       "insufficient_g1_credits_balance",
                       "you've hit your limit", "terminalquotaerror")),
            ("auth", ("failed to authenticate", "invalidnumericprojectiderror",
                      "not logged in", "authentication required", "error authenticating:",
                      "authentication_error", "invalid api key", "invalid x-api-key",
                      "please set an auth method in your", "no authentication is configured",
                      "you do not have a valid license of this product",
                      "no longer supported for gemini code assist for individuals")),
            ("harness", ("claude code cannot be launched inside another claude code session",)),
            ("model", ("modelnotfounderror", "model not found",
                       "you may not have access to it")),
        ):
            if any(signal in errors for signal in signals):
                detail = "quota" if category == "other" else category
                return ClassifyResult("unavailable", category,
                                      f"CLI reported {detail} failure")
    if not parsed.parse_ok and rc != 0:
        for line in stderr.decode("utf-8", "replace").lower().splitlines():
            if line.startswith(("unknown arguments:", "error: unknown option")):
                return ClassifyResult("unavailable", "harness",
                                      "Installed CLI rejected a command-line option")
    if rc != 0:
        return ClassifyResult("degraded", detail=f"CLI exited with status {rc}")
    if parsed.degraded:
        return ClassifyResult("degraded", detail=parsed.degraded_reason)
    return ClassifyResult("ok")


def resolve_cli_binary(env_name: str, default: str) -> str:
    binary = os.environ.get(env_name) or default
    # The preflight and spawn must agree even though spawn uses scratch as cwd.
    resolved = binary if "/" in binary else shutil.which(binary)
    if resolved is None:
        return binary
    # Keep symlink-sensitive path components such as link/../binary intact.
    return resolved if os.path.isabs(resolved) else os.path.join(os.getcwd(), resolved)


class StdinReviewCLI:
    """Use the existing prompt file and isolate the CLI from project settings."""

    stdin_from_prompt_file = True

    def prompt_limit(self) -> int | None:
        return None

    def invocation_directory(self, prompt_file: Path) -> Path:
        return prompt_file.parent
