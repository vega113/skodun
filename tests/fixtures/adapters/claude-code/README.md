# Standalone CLI fixtures

Healthy envelopes are assembled from the documented headless output format. Degraded envelopes are synthetic. The auth wording was observed during a local CLI probe. The quota and rate-limit fixtures use assembled stderr envelopes.
The rate-limit fixture uses Anthropic’s documented `rate_limit_error` at
https://platform.claude.com/docs/en/api/errors. The account-quota fixture uses
the API credit balance string from the installed Claude Code 2.1.339 binary,
also visible in [Claude Code issue #66314](https://github.com/anthropics/claude-code/issues/66314).
