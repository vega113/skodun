# Direct Claude Code and Gemini CLI reviewers

1. Register explicit provider IDs for the standalone binaries. Keep the
   Antigravity mapping for existing configs. Deliver the prompt over stdin and
   run both review CLIs outside the project directory with tools disabled.
2. Validate the final CLI envelope and the existing review or refuter contract.
   Classify recognized auth, quota, and model failures as unavailable; reject
   error, truncation, malformed output, and incomplete runs. Keep trust and gate
   logic unchanged.
3. Exercise both registries in the adapter conformance suite and run a
   repository review through the shipped CLI with hermetic fake binaries.
4. Probe model IDs with the operator's own CLI sign-ins. Enable verified
   subscription reviewers locally with explicit IDs and Codex fallback.
   Document the config and availability separately from the code tests.

Scope review: this requires no store migration, prompt format change, new
credential store, or automatic metered fallback. A provider login failure
blocks live qualification independently of hermetic adapter verification.
