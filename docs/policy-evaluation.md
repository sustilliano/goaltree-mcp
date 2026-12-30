# One observer, multiple evaluators

GoalTree already has an operator-scoped observer, RGANO terrain, explicit
dependency graph and independent acceptance. This development branch adds
policy evaluation as a **built-in evaluator of the existing observation**.
It is not another MCP server, a new observer provider, an arbitrary scanner
command or an automatic vulnerability verdict.

Almanac's existing development-gate design informs the integration:
RGANO identifies review candidates, Hutch measures named coverage checks,
Flight uses the existing dependency graph, TMrFS binds exact source and
observation identities, and SafetyNet retains the distinction between
observation and independent acceptance. The engine's shared graph primitives
are reused; no private Almanac implementation, report or product data is
packaged here.

## Enable for an existing goal

Use a trusted project manifest and an existing role with
`observe_workspace = true` and visibility of the declared goal and artifacts.
Pick only source files you are authorized to review.

```toml
[artifacts.source]
file = "src/service.go"

[goals.authorization-review]
description = "Review explicit authorization"
artifacts = ["source"]
observe_artifacts = ["source"]
policy_evaluate = true
```

Call `workspace_observe` with `{"commitment_id":"authorization-review"}`
on the existing server launched using `--observer goaltree`. A selected
trusted provider can retain its normal observation behavior; the policy
evaluation is an independent component in the same receipt, not a provider
replacement. Absent opt-in, existing observation contents are unchanged.
No source files outside the manifest scope are opened. The CI-only Action
still restricts its catalog to the same three tools and performs its refusal
checks; a goal may opt into evaluation through the existing observation.

## Rules and boundaries

| Rule | Scope |
| --- | --- |
| AUTH-EMPTY-LOCAL-ROOTS | Go lexical recognition of a direct success return when a recognized local-root/path allowlist is empty. |
| AUTH-EMPTY-OTHER-SCOPE | Same pattern for other allowlists, reported separately. An intentionally permissive policy may be a valid design decision. |
| AUTH-FILE-SINK-REVIEW | Direct Go named-parameter filesystem calls without a preceding recognized checked-error confinement helper. |
| CONFIG-CREDENTIAL-FALLBACK | Python AST detects literal nonempty fallback in named credential environment lookups. |
| CONFIG-ENDPOINT-LITERAL | Python AST detects literal endpoint assignment; may be intentional. |

All matches are **review candidates**. Go uses a limited token/block recognizer,
not full language parsing, data-flow, dominance, middleware or call-graph
analysis. Missing a pattern does not show a control is correct. Python rules
are narrow syntactic indicators too. Other languages or incomplete parses
are explicitly unassessed. No secrets, source snippets or credential values
appear in the finding. A finding contains an artifact ID, rule, line, exact
source hash, and deterministic ID. Output is bounded to 128 distinct matches;
an omitted count prevents calling a truncated result complete.

The existing observation digest includes the evaluator receipt, exact scoped
file hashes, coverage and candidate IDs. Named coverage checks are not a
security pass; the candidate never authorizes acceptance. Distinct findings
map once into visible goal/source bindings and flow through existing
prerequisite edges. Loom keeps direct and inherited touches separate;
`goal_preview`/comparison surfaces relevant `policy_inputs`, without
overwriting dependency-health priority inputs or changing goal status. A
changed byte invalidates the previous policy priorities until re-observed.
The existing backward-compatible goal-planning hook adapts the public terrain
branch's goal-identity design (commit 56e4626a7e3f7cfcd27be7ecfe30d29e5ada1b57);
the rest of that branch is not merged by this change.

## Validate locally

```sh
python -m unittest discover -s tests -p test_policy.py
```

The regression includes positive and negative synthetic examples, comments
and strings, exact observation and goal-preview replay, role restriction,
stale observation, deduplicated dependencies and incomplete coverage.

The local historical review used immutable public Google MCP Toolbox source
pins before the original patch, after #3454, and at the current #4345
follow-up. This is a regression against previously disclosed behavior;
it is not a claim of automated discovery of the original CVE. The local-root
rule must distinguish the corrected behavior from the two historical cases.
The independent bucket-configuration default is deliberately outside the
local-root patch. Keep actual evidence in the private companion; do not
publish customer findings or source content. The current PR remains pending
Google's integration and review.

Separate a static signal, an actual denied-operation test in a controlled
fixture, source review and independently verified closure. Only the
authorized development and review path can move the existing goal's state.
