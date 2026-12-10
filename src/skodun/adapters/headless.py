"""Shared final-envelope validation for the standalone review CLIs."""

import json
from pathlib import Path

from .base import (
    REVIEW_CONTRACT, UNAVAILABLE_RC, ClassifyResult, OutputContract, ParseResult, _ask,
)


def json_value(raw: bytes | str) -> object:
    try:
        return json.loads(raw)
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
    if not parsed.parse_ok:
        errors = (stderr.decode("utf-8", "replace") + "\n" + diagnostic).lower()
        for category, signals in (
            ("quota", ("resource_exhausted", "rate_limit_error",
                       "you've hit your limit", "terminalquotaerror")),
            ("auth", ("failed to authenticate", "invalidnumericprojectiderror",
                      "not logged in", "authentication required", "error authenticating:",
                      "you do not have a valid license of this product",
                      "no longer supported for gemini code assist for individuals")),
            ("model", ("modelnotfounderror", "model not found",
                       "you may not have access to it")),
        ):
            if any(signal in errors for signal in signals):
                return ClassifyResult("unavailable", category,
                                      f"CLI reported {category} failure")
    if rc != 0:
        return ClassifyResult("degraded", detail=f"CLI exited with status {rc}")
    if parsed.degraded:
        return ClassifyResult("degraded", detail=parsed.degraded_reason)
    return ClassifyResult("ok")


class StdinReviewCLI:
    """Use the existing prompt file and isolate the CLI from project settings."""

    stdin_from_prompt_file = True

    def prompt_limit(self) -> int | None:
        return None

    def invocation_directory(self, prompt_file: Path) -> Path:
        return prompt_file.parent
