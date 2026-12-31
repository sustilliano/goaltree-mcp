# GoalTree shared schema contract

The portable contract is Apache-2.0 ([license](LICENSE)). Original GoalTree
project by sustilliano. The engine, runtime execution, authorization, consumers
and services are not relicensed by this schema decision. See the
[license scope](../LICENSES.md).

## One contract, multiple implementations

`context.json` and `goal.json` are small **example consumer schemas**; they
are not the full goal contract. The actual goal proposal and checkpoint
schema is implemented once in the separately licensed
[`goaltree_mcp/contract_schema`](../goaltree_mcp/contract_schema/) component.
The GoalTree MCP engine imports these exact definitions. An external host
may reuse them without depending on execution code or a commercial Bridge.

Generate the consumer's schema locally (requires Python, no model, service,
token or remote download):

```sh
python -m goaltree_mcp.contract_schema --role reader
python -m goaltree_mcp.contract_schema --role maintainer --release-enabled
```

For a running GoalTree MCP session, read its `goaltree://goal/schema`
resource, which binds the role and optional release structure to that
actual installation. The same definition is exposed by the
`goal_preview` input schema outside goal mode. The export role parameter is
a schema label; it grants no permission. Schema conformance does not prove a
software result, grant authorizations, or accept releases.

## Vendor-neutral compatibility policy

- The canonical contract is governed by GoalTree's versioned source and
  existing review cycle, not the requirements of a particular client,
  model provider, marketplace or hosting company.
- Consumer-specific values belong in manifests, operator-approved contracts
  and adapters, not hardcoded provider-specific schema rules.
- Preserve the meaning of goals, constraints, role-scoped prerequisites,
  evidence states, ordered checkpoints and the existing acceptance gates.
  An adapter may add its own tool schemas without changing what the common
  fields mean.
- Propose compatibility changes against the canonical source, name the
  affected version, explain differences and run conformance tests. An
  incompatible contract must be identified as such instead of silently
  replacing the schema or claiming existing acceptance.
- Keep earlier published versions and exact schema digests available
  through the normal release history. The reference tests pin the prior
  role-specific output and assert the live MCP resource is identical.
- Anyone can implement or fork the Apache-licensed definitions; a separate
  fork does not automatically become the canonical GoalTree specification.
  No client's popularity grants it control of the project. These are
  compatibility practices, not restrictions added to the Apache license.

This branch changes **no schema output or execution gate**, only the location,
explicit component licensing and export entry point. Independent review and
all existing project-specific release policies still apply.
