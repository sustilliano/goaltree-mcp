# How to use GoalTree MCP

A practical guide for developers, agent operators and reviewers. This guide
describes the development branch family, not a published
package or an assertion that all roadmap goals have been accepted.

## 1. What the pieces do

GoalTree is a project-independent Model Context Protocol (MCP) server. An MCP
host (an agent or application) asks it for project context, goal routes and
evidence. The host conducts development with its own authorized tools. GoalTree
does not replace the editor, Git client, tests or the operator.

| Concept | Purpose |
| --- | --- |
| GoalTree | The destination, its prerequisites and recorded status. |
| Requirement | An explicit condition that must be met; a checkpoint supplies its evidence. |
| Subgoal | A bounded prerequisite or step toward the same destination, not a competing project. |
| Route | An ordered dependency graph of exact tool calls and checks. |
| Loom | Relational planning: map shared evidence, prerequisites and intersections to goals; identify the next useful, executable work. |
| RGANO | Structural source terrain: import context, similarities and reuse candidates; informs routes, never proves correctness. |
| Observer | A scoped measurement of the current workspace or dependency sources with provenance. |
| Gate | A predicate, prerequisite, evidence or review condition. A failure or unknown stays visible. |
| Version | A goal branch identity plus its first-parent development commit count; not proof of acceptance. |
| Review | Independent examination of actual candidate and evidence before local release metadata advancement. |

For opt-in authorization and configuration review on the exact observation bytes,
see [policy evaluation](policy-evaluation.md). It is not another provider or tool.

The main loop is **read roadmap → inspect evidence → compare routes → approve
contract → execute ready checkpoints → inspect results → review → recalculate
priority**. Do not keep rebuilding a roadmap instead of doing the selected work.
A held prerequisite is not permission to mark it complete.

Loom is not a second hierarchical roadmap. This implementation integrates
explicit package-to-goal links, downstream dependency priority, RGANO terrain
and declared Loom receipt checks. It does **not** provide a general live
cross-project Loom scheduler, interactive 3D visualization, automatic agent
dispatch or an arbitrary `loom_run` MCP tool. A consumer may supply more
relationships and views. Keep distinct facts distinct: repeated reports must not
inflate priority, and a graph refresh or context read is not a completed goal.

## 2. Install and connect

Use a trusted local checkout of this branch. Python 3.11 or later is required,
with `jsonschema>=4.18,<5` and `numpy>=1.24,<3`. Git is needed for branch/version
operations, not for the simplest read-only manifest.

```sh
git clone --branch goal/schema-neutrality https://github.com/sustilliano/goaltree-mcp.git
cd goaltree-mcp
python -m venv .venv
# Linux/macOS:
. .venv/bin/activate
python -m pip install .
python -m goaltree_mcp --project project.toml --role maintainer --observer goaltree
```

On Windows, use PowerShell from the cloned repository root. The example
assumes Python 3.11 is installed; use another verified Python 3.11+ interpreter
if needed.

```powershell
py -3.11 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
& .\.venv\Scripts\python.exe -m goaltree_mcp --project project.toml --role maintainer --observer goaltree
```

Running the environment's Python directly avoids changing activation policy.
See [Python's virtual environment documentation](https://docs.python.org/3/library/venv.html#how-venvs-work).
The Windows file-handle access path is implemented but still needs native
verification.

The last command starts a **stdio server**. Waiting without a banner is normal:
do not treat it as an interactive CLI or browser page. Stdout carries newline-
delimited JSON-RPC; stderr carries diagnostics. Stop the local process when done.

In a compatible MCP host, add a server named `goaltree` with the following
launch settings (the exact client configuration location and wrapper vary):

```json
{
  "command": "/absolute/path/to/goaltree-mcp/.venv/bin/python",
  "args": [
    "-m", "goaltree_mcp",
    "--project", "/absolute/path/to/goaltree-mcp/project.toml",
    "--role", "maintainer",
    "--observer", "goaltree"
  ]
}
```

Use the actual absolute paths to the interpreter and project. For an isolated
consumer workspace add `--workspace-root /absolute/path/to/consumer`.
The selected interpreter must have the package and its dependencies installed.
Restart the host/server after changing arguments. A GitHub Pages site can
display documentation or static reports, but cannot run this stdio process.
The included GitHub Action performs a finite read-only observation, not an
always-on MCP server.

Start with the least privileged role that can do the job. A host must
explicitly call these tools; registering the server alone cannot force an agent
to follow a workflow.

## 3. First session: inspect before acting

Try the repository's included [project.toml](../project.toml). Ask your agent:

> Use GoalTree MCP. Call roadmap_start first. Report the current build and
> recorded baseline, prerequisite order, available goals and their blockers.
> Inspect the exact files for the goal I choose. Preserve failed or unknown
> checks. Do not invent results, modify the roadmap, create branches or approve
> reviews merely because the tool is connected.

The actual calls (tool name followed by arguments):

| Tool | Example arguments |
| --- | --- |
| `roadmap_start` | `{}` |
| `project_state` | `{}` |
| `commitment_context` | `{"commitment_id":"access-boundary"}` |
| `artifact_read` | `{"artifact":"readme","start":1,"count":20}` |
| `workspace_observe` | `{"commitment_id":"access-boundary"}` (observer role/provider) |
| `rgano_analyze_file` | `{"artifact":"access","expand":false}` (maintainer) |

Use `tools/list` to discover exact argument schemas and available tools, and
`resources/list` for role-dependent resources. Useful URIs:
`goaltree://context/role`, `goaltree://project/state`,
`goaltree://project/roadmap`, `goaltree://goal/schema`,
`goaltree://project/terrain` (source-visible roles),
`goaltree://schema/<id>`, `goaltree://artifact/<id>`.
The `role_workflow` MCP prompt summarizes the role's workflow.

For a direct smoke test, launch the server and submit the first line. Wait
for the initialize response and confirm its protocol version is supported
before sending the initialized notification, then the tool request. Each
message occupies exactly one line; the notification has no response. See the
[MCP 2025-06-18 initialize schema](https://modelcontextprotocol.io/specification/2025-06-18/schema#initializerequest).

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"goaltree-smoke","version":"1.0.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"roadmap_start","arguments":{}}}
```

The result is JSON in the text content (and structured content when supported).
A JSON-RPC `error` or a tool result with `isError:true` is not a successful
observation.

## 4. Bring your own project

Create a directory with a `README.md` containing project text and this
`project.toml`. The project root is the manifest's canonical parent.

```toml
[project]
name = "Example project"
version = "1.0.0"

[roles.reader]
goals = ["inspect-docs"]
artifacts = ["docs"]

[roles.operator]
goals = ["inspect-docs"]
artifacts = ["docs"]
observe_workspace = true

[artifacts.docs]
file = "README.md"

[goals.inspect-docs]
description = "Inspect the current documentation"
status = "OPEN"
requires = []
observe_artifacts = ["docs"]
```

Launch the installed server with that manifest and role `operator`, provider
`goaltree`. Read the roadmap then call `artifact_read` and
`workspace_observe` with the example goal. This example deliberately has no
branch/release privileges.

Manifest reference:

- `[project]`: name; either a fixed version or `version_file`; optional
  `changelog_file` and `development_base` for development builds.
- `[roles.<id>]`: exact goal, artifact and schema IDs; optional
  `observe_workspace`, `prepare_branches`, `release_versions`.
  Branch preparation also needs release permission and an approved plan.
- `[artifacts.<id>]`: relative `file`, optional `kind="source"` or
  `kind="conversation"`. Source tools see recognized source types or explicit
  source artifacts. Do not mark arbitrary documents as executable code.
- `[schemas.<id>]`: relative schema file and `requires` prerequisite IDs.
  Supply self-contained Draft 2020-12 JSON Schemas.
- `[goals.<id>]`: description, status, `requires`, optional source
  `artifacts`, `observe_artifacts`, `loom_checks`, `branch_version`,
  `branch_base_commit`, `release_base_commit`, `release_major` and
  `release_predecessor`. A role seeing a goal must see all its prerequisites
  and source mappings. Cycles and unknown prerequisite IDs are rejected.
- `[dependency_health]`: optional role-visible external goal-map artifact;
  `[dependency_health.goal_packages]` maps local goal IDs to canonical
  versionless package URLs.

Role permissions are selected by the trusted operator at startup; they are
not authenticated remote identities. Keep credentials and sensitive evidence
outside public source. No manifest can register executable Python or shell
commands. Changing the manifest or version mid-session requires reopening.

## 5. From proposal to actual checkpoints

A goal contract fixes the goal, role, requirements, constraints, exact tool
arguments, route dependencies, action/time budgets and optional recovery or
release policy. Read `goaltree://goal/schema` for the exact current format. The portable [schema component](../schemas/README.md) is licensed under Apache-2.0; see the [scope](../LICENSES.md). This does not relicense the rest of the engine or grant permissions.

In the example project above, call `goal_preview` with the following
arguments. This single-checkpoint proposal tests only the presence of the
documentation digest; it does not certify the quality of the documentation.

```json
{
  "contract": {
    "goal": "inspect-docs",
    "role": "operator",
    "requirements": [
      {
        "id": "digest",
        "description": "Read the documentation digest",
        "mode": "check",
        "tool": "artifact_read",
        "predicate": {"path": "/sha256", "op": "exists"}
      }
    ],
    "constraints": ["Read only"],
    "max_actions": 2,
    "max_elapsed_s": 300,
    "no_alternative_reason": "Only one approved read-only artifact",
    "alternatives": [
      {
        "id": "read",
        "description": "Read the allowlisted documentation",
        "tradeoffs": "Verifies the read, not the documentation quality",
        "steps": [
          {
            "id": "read-docs",
            "purpose": "Read the documentation",
            "tool": "artifact_read",
            "arguments": {"artifact": "docs", "start": 1, "count": 20},
            "after": [],
            "checks": ["digest"]
          }
        ]
      }
    ]
  }
}
```

A successful preview returns `PROPOSAL_ONLY` and a contract digest. The
operator reviews the proposed bindings, saves only the inner `contract`
object to `approved.json` outside the project, and restarts with the same
project and role plus `--goal-file /absolute/path/to/approved.json`.
In the bound session:

1. `goal_context {}` and `goal_compare {}`: inspect requirements and routes.
2. `goal_select {"alternative":"read","reason":"Inspect the approved artifact"}`.
3. `goal_step {"step_id":"read-docs"}`: execute that exact binding.
4. `goal_status {}`: inspect the disposition and remaining budget.

Instead of passing new arguments to a checkpoint, propose a new contract
and have the operator approve it. For a real application, make acceptance
predicates test actual measurable outputs, not the presence of a report.
Predicates use JSON pointers and support `exists`, `eq`, `lte`, `gte`,
and `any_all` (all nested predicates must hold on one candidate). Missing,
null, or incompatible data gives UNKNOWN where appropriate. Schema conformance
and hashes are not substitutes for behavioral tests.

Allow bounded canonical prerequisite discovery with `allow_subgoals:true`
only when the operator intends that behavior. Visible schema/goal dependencies
and RGANO imports can expand into context child goals. Arbitrary new tools
are not authorized by this setting. `goal_subgoal` reports an unresolved
dependency tied to an actual retained observation; it holds for review.
`goal_customize` previews combinations of exact original bindings; only an
approved `allow_hybrid` policy allows registering a hybrid in-session.
Custom bindings require a fresh externally approved contract.

Failures, unknown results, time/action budget exhaustion and operational
disruptions can hold a route. Report a disruption with `goal_event`, then
select a matching preapproved contingency with `goal_divert` if present.
The engine stales affected descendants and preserves independent evidence.
Use `goal_hold` to pause, `goal_poll` and `goal_cancel` only for actual
adapter-managed async jobs. This standalone manifest does not introduce a
background job runner. Session state and ingested schemas are in memory;
a restart does not silently resume approvals.

## 6. Choose what to work on

Start with `roadmap_start` and `commitment_context`. Read prerequisites in
dependency order; distinguish recorded CLOSED status from independently
verified product behavior. With RGANO enabled, inspect relevant artifacts
before writing another implementation. `goal_compare` overlays mapped
source context on approved alternatives.

For dependency-health work use the read-only GitHub provider instead of
inventing a separate scan or counting graph refreshes as fixes. See
[dependency health setup and offline replay](../README.md#read-only-github-dependency-health).
Use a least-privilege token through the environment, never a goal argument.
Run the query with a `goal_repository` matching the local manifest, then
`roadmap_start` to view the resulting priority input. Explicitly linked open
advisories and failed exact-head project checks can affect that ranking.
Disabled alerts or unavailable endpoints remain unknown, not healthy.
Deduplicated signals propagate through real dependency edges; the highest
score per goal is used, not repeated mentions. Other repository maps are
context only. No automatic PR merge, package updates or alert changes occur.

For declared local Loom checks, map a check ID to an allowlisted receipt
artifact with `loom_checks = { replay = "receipt_artifact" }`. Verify exact
file SHA-256 inputs and log digest; see the
[revision test](../tests/test_revision.py) for the receipt structure and
stale-input regression. Receipt consistency is not independent test acceptance.

## 7. Branches, version gates, review and recovery

One goal, one branch (`goal/<ID>`), its own distinct four-part branch version.
The approved fork commit anchors `.dev0`; each first-parent commit increments
`.devN`, including a merge or an empty commit. Uncommitted edits do not bump
the counter; missing history means an unverified count. A development bump
does not close a prerequisite, approve a release or move the default branch.

The branch workflow is intentionally separate from the simple read-only example:

1. Use a clean trusted Git checkout, manifest at the repository root, and a
   role with `prepare_branches=true` **and** `release_versions=true`.
2. Discover the exact `commitment_context.git` binding and verify base,
   dependency tips and release predecessor. The contract must include ordered
   acceptance-mode checkpoints for transitive prerequisites (predicate
   `/status == CLOSED`), an exact `branch_prepare` checkpoint and its release
   plan. If an observation is required, put `workspace_observe` directly
   before the branch step and bind its digest.
3. Preview and approve the contract. After relaunch, select the route and
   execute ready steps. Check the returned ref and commit. The server can
   create the **local** goal ref; the developer explicitly switches to it,
   implements and tests, and commits with the project's version policy.
4. Reopen against the actual clean candidate, run bound checks, call
   `goal_release` and retain the snapshot privately. If gates remain held,
   address the actual blocker, not the reported status.
5. Independent reviewer compares source, candidate diff, tests, Loom receipt
   inputs and scope. Provide one reason for every changed path and use the
   local review command without approval first. Only after genuine acceptance,
   run it with the exact snapshot digest. Git publication and roadmap closure
   are separate operator actions.

For model or other release artifacts, see [optional release retention](release-retention.md). The normal review stays unchanged; the optional receipt binds exact artifact bytes to its snapshot and candidate. No publication authority is introduced.

Use the full [branch preparation example](../README.md#prepare-a-local-goal-branch-unreleased)
and [review procedure](../README.md#review-one-milestone-locally).
The runnable [revision test](../tests/test_revision.py) is a complete disposable
Git fixture, including the exact contract, held prerequisite, dirty tree,
version gate and reviewer checks.

For restart/fresh clone recovery use
[`--resume-from`](../README.md#inspect-a-checkpoint-after-a-restart) with the
private evidence repo, evidence commit, relative snapshot path and canonical
snapshot digest. It reads the pinned Git object and rechecks candidate and
dependencies. `PREVIEW_ONLY` means matching historical evidence, not restored
permission; `HELD` means evidence is missing or changed.
`CURRENT_AT_FETCH` is not a guarantee about a later remote tip.
Start a new worktree-bound contract after review.

## 8. Tool reference

The live `tools/list` is authoritative. The following is the inventory across
roles and modes; not every operation appears in every session.

| Tool | Use and principal arguments |
| --- | --- |
| `project_state` | Current version, role, manifest and changelog identity; optional Git build/gate |
| `roadmap_start` | Role-visible roadmap, dependency order, active goal and planning evidence |
| `commitment_context` | `commitment_id`, optional `mode:context/acceptance` |
| `artifact_read` | Artifact ID, optional start/count (max 150 lines per call) |
| `schema_context` | Canonical role-visible schema by `profile` |
| `project_schema_validate` | `profile`, `instance` against project schema |
| `schema_ingest` | `name`, `source`, `schema`: validated session-only schema |
| `schema_validate` | `name`, `instance` against ingested schema |
| `rgano_introspect` | Bounded source inventory and structural similarity |
| `rgano_analyze_file` | `artifact`, optional `expand`: metadata and import context |
| `rgano_find_similar` | `artifact`, optional `limit`: reuse candidates |
| `rgano_suggest_connection` | Same inputs; potential source connections |
| `rgano_find_boundaries` | Import graph, cycles, unresolved edges |
| `rgano_build_rgir_features` | `artifact`: token/operation feature vector |
| `rgano_cluster_code_with_features` | Optional `k`, `clusters`: structural neighbor clusters |
| `rgano_process_conversation` | Explicitly allowed historical conversation artifact |
| `workspace_observe` | `commitment_id`, optional `suggestion`; scoped workspace digest |
| `dependency_health_query` | `since`, optional `goal_repository` (GitHub provider) |
| `goal_preview` | `contract`: validate and compare, no authority |
| `goal_context` | Bound contract and constraints |
| `goal_compare` | Route tradeoffs, dependencies, tool/budget needs |
| `goal_select` | `alternative`, `reason`: select approved route |
| `goal_status` | Checkpoints, requirements and ready steps |
| `goal_step` | `step_id`: execute one ready step |
| `goal_customize` | `mode`, `route_id`, `description`, `tradeoffs`, optional picks/steps/register |
| `goal_subgoal` | `parent_id`, `source_step`, `path`, `description`: report unresolved dependency |
| `goal_event` | `kind`, `description`, `affected`, optional source step/path |
| `goal_divert` | `event_id`, `recovery_id`: approved recovery |
| `goal_hold` | `reason`: hold further actions |
| `goal_poll` | `step_id`: obtain actual async result |
| `goal_cancel` | `step_id`: request cancellation and hold |
| `branch_prepare` | Checkpoint-only: goal ID, worktree, base branch/commit, dependency tips |
| `goal_release` | Read version tree and candidate snapshot; does not publish |
| `goal_resume_preview` | Read-only historical checkpoint inspection in resume mode |

Schemas are bounded and dereferenced; no external/dynamic references or regex
validation. Source similarity is heuristic and bounded. See [the RGANO
reference](../README.md#rgano-as-planning-terrain-020) for limits.

## 9. GitHub Actions and custom adapters

The Action verifies the deployment boundary, not merely the source version.
See [the runtime refusal checks and incident record](deployment-boundary.md).
Use the [included Action](../action.yml) from a trusted pinned revision after
checking out your own consumer repository, or run the supplied workflow in
a fork. See [the Action setup](../README.md#run-in-a-fork). It runs the same
stdio observer against approved files, returning observed commit, file count
and hashes. A successful observation is not passing CI, a security assessment
or goal approval. Runner usage may incur GitHub charges. Do not enable the
workflow without understanding the account's usage limits.

For an application like a local test harness, implement the
`goaltree_mcp.core.BaseContext` adapter boundary. Register typed functions
with `add(name, description, input_schema, callable)`. Specify read-only,
managed, asynchronous and dependency tools; implement dependency, qualification,
job and project-resource hooks as needed. Bind the approved contract, then
use `serve(context)`. The application remains responsible for actual
operations, authentication, execution isolation and evidence quality.
See [the adapter reference](../README.md#integrating-an-application).

## 10. Troubleshoot and operate safely

| Symptom | What to check |
| --- | --- |
| Import error `numpy` or `jsonschema` | Install the project in the same Python environment used by the host. |
| Server waiting with no text | Normal for stdio; initialize it through the host or send the three JSON-RPC smoke-test lines. |
| Unknown/ungranted tool | Check the role, observer provider, mode and live tools/list. |
| Goal or source not visible | Role allowlists must include prerequisite IDs and mapped source artifacts. |
| File or root refused | Use a project-specific directory, relative allowlisted files, and an enclosing workspace. Symlinks, device names, non-regular files and escapes are refused. |
| Manifest drift or stale receipt | Reopen the session with the current inputs; re-observe rather than re-label old evidence. |
| No next checkpoint | Inspect ready steps, failed predicates, dependencies, time/action budget and route state. |
| Missing branch or version gate | Use a full trusted Git checkout and bind the exact base, dependency tips and release plan. |
| Disabled alerts or incomplete SBOM | Record coverage gap; do not interpret empty results as verified health. |
| Review required | Check actual candidate and evidence independently; do not generate your own acceptance. |
| Resume held | Re-fetch source and evidence; verify all startup pins and branch identity. |

The operator's explicit `--workspace-root` bounds the selected manifest.
A filesystem-wide root is denied by default. The separate
`--allow-filesystem-root` startup flag is available only for a deliberate
operator decision; it does not expand the artifact allowlist. GitHub Actions
cannot enable it. Project files are bounded and opened with verified
directory/handle identity. This is **not** a full OS sandbox: trusted Git,
hard links, mounts, concurrent content changes, installed providers and host
OS permissions remain separate considerations. Never run untrusted
manifests/providers with sensitive host permissions.

Run the local regression entry points documented in
[README](../README.md#local-validation). Tests use disposable fixtures;
no live GitHub credentials or physical hardware are needed for these local
checks. Independent/native platform verification and live service observations
remain distinct from fixture tests.

### Operator-defined source budgets

RGANO and workspace observation have no default maximum artifact count or aggregate byte ceiling. Omit `[source_limits]` or its `max_files` and `max_total_bytes` settings to leave them unset, and set positive integers only when explicitly desired. `max_file_bytes` is configurable, with a 256 KiB default for each guarded file read. `project_state` reports the effective settings. Role allowlists, root confinement, no-follow reads, receipt and action authorization checks remain in force.
