# Verify the deployment, not just the version

**Recorded 30 December 2026.** Separate evidence, common design rule:
a capability is unavailable until explicitly enabled by the operator, and
a public demo or observer cannot inherit the authority of a development or
production deployment.

## Incident and contribution record

| Date | Evidence | What it establishes |
|---|---|---|
| 27 Oct 2026 | [Google MCP Toolbox PR #4345](https://github.com/googleapis/mcp-toolbox/pull/4345) | Joseph Sustello proposed fail-closed local file access when permitted roots are absent. |
| 8 Dec 2026 (discovered), 21 Dec (notice) | [Apache Software Foundation security notice](https://infra.apache.org/blog/security-notice-2026.html) | A public Syncope demo offered administrator credentials, and a default-installed component allowed command execution. Access reached internal systems, backups and stored credentials. ASF rotated potentially exposed credentials and took the demo offline; ASF does not believe project sources or releases were affected. The issue is CVE-2026-149407. |
| 30 Dec 2026 | [Google maintainer review](https://github.com/googleapis/mcp-toolbox/pull/4345#pullrequestreview-6565222449) and [follow-up](https://github.com/sustilliano/mcp-toolbox/commit/f121e6b7ac4441200813cf98a272e9720ffe92e9) | Maintainer agreed with fail-closed behavior, requested explicit prebuilt root configuration and integration fixtures. The follow-up is pushed; upstream integration and merge remain pending. |

These are **different vulnerabilities**, not a claim of shared code, causal
connection or prior discovery of the Apache incident. Apache-2.0 is a license,
not access authority; the portable schema's license is unchanged.

## Apply the rule to our Action

The Action launches the existing GoalTree ProjectContext via a restricted
stdio entry point. It does not launch the full developer MCP. It:

- Binds the project to the checked-out workspace with no filesystem-wide
  override and the standard existing file/role scopes.
- Rejects any selected role that enables branch preparation or release
  authority, rather than silently converting a maintainer role.
- Registers exactly `artifact_read`, `commitment_context` and
  `workspace_observe`, all read-only. The built-in `goaltree` provider is
  fixed; manifests and caller arguments cannot select a new provider.
- Passes an explicit small environment to the child, excluding GitHub
  tokens, provider secrets and Python import overrides. Checkout credentials
  are not persisted in the included workflow. The separate live-tip check
  receives only its job-level read credential and runs after the observer.
- Checks the effective catalog and root/role context through MCP. Five
  ungranted tools must reject direct invocations with the unknown/ungranted
  RPC error: `branch_prepare`, `goal_release`, `goal_step`, `schema_ingest`
  and `dependency_health_query`. Two more calls must fail: reading an
  impossible manifest artifact ID and observing an impossible goal ID.
  These IDs cannot be valid project identifiers. The probes do not open
  real private files, run commands, create refs or submit network requests.
- Fails the Action before emitting an observation receipt if those boundary
  checks fail. The `deployment-boundary-sha256` output binds the actual
  registered names, role, backend, root override state, denied operation
  names and observation digest. The existing checkout-bound
  `receipt-sha256` additionally binds this digest.

This is evidence for that local process at that checkout and configuration.
It is **not** an OS sandbox, a claim that every project file is safe to
publish, an independent security audit, a formal attestation, or a live
remote Bridge/demonstration test. Trusted installation and OS isolation
still matter. A role may intentionally allow sensitive files; use synthetic
demo artifacts and a separate narrowly scoped role. No public demo should
share production storage, administrative credentials or a trusted signing
identity. A hosted demo or new adapter must demonstrate its own actual denied
operations before being treated as deployed safely.

## Run without spending Actions minutes

From a trusted checkout with the existing Python dependencies installed:

```sh
python tests/test_deployment_boundary.py
python tests/test_action.py
python -m unittest discover -s tests
```

The first two exercise the real Action entry point/stdio over disposable
synthetic fixtures. The third checks the included unit suites; other
historical script-style tests are invoked separately as documented. A green
local test does not claim a hosted GitHub run. Publish or dispatch workflows
only with the operator's authorization and resource budget.

GoalTree tracks this as `deployment-boundary`. The existing general-purpose
developer MCP and its review/release controls remain intact; the Action is a
deliberately smaller runtime. No license or production service status changes
are implied.
