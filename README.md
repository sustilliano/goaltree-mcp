# GoalTree MCP

**A project-independent development navigation and evidence service.** GoalTree
connects goals, prerequisites, role-scoped context, approved checkpoints,
branch versions and independent review through MCP. It helps a developer or
agent decide what to work on and verify the work without inventing success.

- [Start here: complete how-to guide](docs/how-to-use.md) — installation,
  MCP connection, your first goal, consumer manifests, Loom and RGANO,
  tool reference, version gates, review and troubleshooting.
- [Project manifest](project.toml) — a real example of roles, goals and artifacts.
- [Apache-licensed portable schema and compatibility policy](schemas/README.md) — [component license scope](LICENSES.md); the rest of GoalTree is not relicensed.
- [Optional model/other artifact retention](docs/release-retention.md) — bind selected files to the existing reviewed release; no automatic upload.
- [Deployment-boundary checks and incident record](docs/deployment-boundary.md) — runtime refusal evidence for CI.
- [Policy evaluation inside the existing observer](docs/policy-evaluation.md) — scope, rule coverage, evidence and Loom links.
- [Change history](CHANGELOG.md) — development versions and evidence limits.
- [Local validation](#local-validation) — runnable regression fixtures.

This is a development branch, not a merged release.
The server normally runs locally over stdio; the GitHub Action is a separate,
finite read-only observer. No paid service or remote server is required for
local use. The consumer owns the project and its acceptance criteria.

## Quick start

With Python 3.11+ and the package dependencies installed:

```sh
python -m pip install .
python -m goaltree_mcp --project project.toml --role maintainer --observer goaltree
```

Register that command in an MCP-compatible host and call `roadmap_start` with
`{}`. See the [walkthrough](docs/how-to-use.md#5-from-proposal-to-actual-checkpoints)
for an actual read-only goal contract and checkpoint sequence.

The sections below are the detailed implementation reference, including examples
from earlier branches. For new installations use this branch's current version
and actual tool schemas rather than treating historical example versions as
current release approvals.

## GitHub Actions workspace observer

Run a read-only observation in your own fork. The public Action needs no
PlaneKey account, private repository, server, deployment or secrets. It uses
GitHub runner time and installs Python dependencies from PyPI. Check your
fork's Actions settings and usage limits before enabling it.

## Run in a fork

1. Include `goal/policy-evaluation` when forking (or select the matching revision of your choice). If GitHub offers to copy
   only the default branch, clear that checkbox. Choose this branch as the
   fork's default or bring the files into your fork's default branch for
   the **Run workflow** button.
2. Enable Actions in the fork. Under **Actions → Observe workspace → Run
   workflow** leave inputs blank to try the included example. The job
   summary shows the file count, workspace SHA-256 and observation receipt.
3. Edit your own manifest to choose the files. In **Settings → Secrets and
   variables → Actions → Variables** you can set `GOALTREE_MANIFEST`,
   `GOALTREE_ROLE`, `GOALTREE_GOAL` and `GOALTREE_EXPECTED_HASH`. Run inputs
   override these variables. Defaults are `project.toml`, `observer-ci`,
   `resume` and no expected hash. Do not put secrets in inputs.
4. To detect a change, review the first run and set the expected hash to its
   workspace hash. Subsequent mismatches fail the job. The sample workflow
   runs on every branch push containing this workflow. It compares the
   observed checkout SHA with the live branch tip and fails on a stale or
   unavailable tip. A green run applies only to its recorded commit at the
   time of that check. Manual dispatch requires the workflow on the default
   branch. This project's main branch does not yet include it.

For a small custom scope save this example as `my-observer.toml` at the root
and set the manifest input to that name. Paths are relative to the manifest.

```toml
[project]
name = "My fork"
version = "1.0.0"

[roles.observer-ci]
observe_workspace = true
goals = ["resume"]
artifacts = ["docs"]

[artifacts.docs]
file = "README.md"

[goals.resume]
description = "Check the documentation"
observe_artifacts = ["docs"]
```

## Reuse in another workflow

After a trusted checkout, use `uses: ./` in this fork or reference
`OWNER/REPOSITORY@FULL_COMMIT_SHA` from another repository. The Linux
composite action in `action.yml` accepts `manifest`, `role`, `goal` and
`expected-workspace-hash`. It returns `workspace-hash`, `observation-hash`
`files-scanned`, `observed-sha`, `deployment-boundary-sha256` and `receipt-sha256`. The composite Action
defaults to the original `observer-action` goal. Set `goal: resume` for this
branch's sample scope. Give the job only `contents: read` and disable persisted
checkout credentials. Run only trusted workflow and Action revisions.

The Action starts a restricted stdio deployment of the same engine. It
registers only `commitment_context`, `workspace_observe` and `artifact_read`.
It refuses roles with branch or release authority. The client verifies the
live tool catalog and root mode and directly probes seven denied operations
before emitting an observation or deployment-boundary receipt. The child
receives an allowlisted process environment, not inherited service credentials.
See [deployment boundaries](docs/deployment-boundary.md). The regular local
developer MCP is unchanged.
Incomplete declared prerequisites or local checks fail the job. The built-in
`goaltree` provider uses GoalTree's canonical digest of relative paths and
content hashes. Its risk score is unassessed. Its receipts differ from the
optional private PlaneKey scanner's receipts. Compare baselines from the same
provider. The client outputs digests, commit identity and a count. It cannot approve
goals, sign reports, deploy, submit to Bridge or commit changes.

## Inspect a checkpoint after a restart

Keep the full `goal_release` JSON in a separate private Git repository.
Obtain its exact Git commit and canonical `snapshot_sha256` from a trusted
reviewer. Use fresh full clones with the candidate goal branch checked out.
Start this version of the server from a trusted installation or checkout.

```sh
python -m goaltree_mcp --project "$CANDIDATE/project.toml" \
  --role maintainer --observer goaltree \
  --resume-from "$EVIDENCE_REPO" "$EVIDENCE_COMMIT" "$SNAPSHOT_PATH" "$SNAPSHOT_SHA256"
```

Call `goal_resume_preview` with `{}`. The operator supplies all four pins at
startup. The path is relative to the evidence repository. The server reads
the committed Git object even if the working file changes. Keep private
snapshots and paths out of public workflow inputs and logs.

The preview supports completed, versioned observation routes ending in one
existing-branch checkpoint pending review. It verifies the route and contract,
rechecks scoped files, Loom inputs, prerequisites, base, dependency refs and
candidate diff, and compares the recorded tip to HEAD and the fetched origin.
`CURRENT_AT_FETCH` describes the local clone's last fetch. Refresh the clone
before relying on it. Missing or changed evidence returns `HELD`. A matching
record returns `PREVIEW_ONLY` with the historical checkpoint and no authority.
Review the current inputs and start a new worktree-bound contract separately.
The digest cannot authenticate a reviewer or restore approvals.

Original project by [sustilliano](https://github.com/sustilliano).

A project-independent Model Context Protocol service for navigating development goals. The goal is the destination; requirements are constraints; checkpoints, dependencies, hybrid routes and recovery destinations determine the path. The consumer project owns its roadmap, schemas, evidence, operations and release policy. The engine does not contain Planetary Almanac's roadmap or require its runtime.

## Branch versions

Each goal branch owns a distinct four-part `branch_version` in its goal table.
Pin `branch_base_commit` to the full Git commit at the fork, or reuse
`release_base_commit` when the two origins coincide. The branch starts at
`.dev0`. Each first-parent commit increments the suffix once. A merge counts
once, empty commits count, and uncommitted edits do not count. The same commit
can anchor two distinct branch versions. No history or tags are rewritten.

For a full checkout, `project_state.build` and the goal's `git.build` expose
the verified origin, tip, commit count and development version. Source imports
and wheel builds use that history. `VERSION` stores a fallback stamp for
archives without Git history. A missing or unverifiable origin supplies no
verified count. Development bumps never satisfy acceptance or publish releases.

## Run locally

Requires Python 3.11+, `jsonschema>=4.18,<5`, and `numpy>=1.24,<3`. From this extracted directory, either install into a local environment (`python -m pip install .`) or run `python -m goaltree_mcp --project project.toml --role maintainer` directly if jsonschema and NumPy are already available. Register that command and its arguments as a **stdio** MCP server in your compatible agent host; set its working directory or use absolute project paths. MCP messages occupy stdout; diagnostics go to stderr. No web service or camera hardware is needed.

`project.toml` in this source distribution is a real example for the GoalTree project itself. Replace it with a manifest in your own project. It names version and changelog files, role-visible artifacts, self-contained Draft 2020-12 JSON Schemas, and roadmap goals with prerequisite edges. Only explicitly permitted files are readable. Example project schemas demonstrate the manifest format; they do not replace your application schemas. Ingest additional schemas in a session with `schema_ingest`, and validate documents with `schema_validate` or `project_schema_validate`. The bounded schema bridge currently requires dereferenced schemas and refuses regex and dynamic/external references.

Use `roadmap_start` first. It returns the actual version/changelog identity, role-visible roadmap, dependency order and the active goal (if one is bound). `goal_preview` accepts a proposed goal with requirements, exact tool bindings and alternative routes. The operator saves the approved JSON contract locally, then restarts with `--goal-file PATH`. In goal mode, use `goal_compare`, `goal_select`, `goal_step`, `goal_status`, `goal_customize`, `goal_subgoal`, `goal_event` and `goal_divert`. Dependencies from project-owned schemas and roadmap edges can expand the itinerary when the contract permits. Explicit contingencies and action/time limits govern recovery. Reading a roadmap entry is not satisfying its requirement; schema validation is not product verification.

## Integrating an application

`goaltree_mcp.core.BaseContext` is the adapter boundary. A trusted local Python adapter registers concrete tools with `add(name, description, input_schema, callable)`, sets `read_only_tools`, `managed_tools`, `async_tools`, and `dependency_tools`, and calls `bind_goal(approved_contract)`. It may override `dependencies_for`, `dependency_check`, `qualify_checks`, `job_result`, `job_status`, `project_resources`, `project_read` and `role_context`. Call `serve(context)` for stdio transport. The generic engine owns goal execution, dependency expansion, route comparison and recovery. Application-specific operations, credentials and permission enforcement remain in the consumer. No executable Python or shell commands are loaded from a project manifest.

Read-only consumers may omit release planning. Branch preparation requires
`prepare_branches = true` and `release_versions = true` in the operator role.
The engine exports a snapshot for independent review. Publication stays outside MCP.

## Boundaries

The standalone server takes its initial project access only from the trusted
operator's `--project PATH` and selected role. The manifest's canonical parent
is the project directory; an optional `--workspace-root PATH` places it under a
separate enclosing workspace ceiling. A manifest at a filesystem or volume
root is rejected unless the operator deliberately supplies
`--allow-filesystem-root` at launch. That flag never enlarges the artifact
allowlist, roles, branching privileges, or approved checkpoint arguments. It
cannot be set by a manifest or MCP caller. GitHub Actions deliberately do not
expose that override and bind the child process to the runner workspace.

Project reads use the directory identity established at startup, reject
symlinks/unsafe components and non-regular files, and read at most the declared
byte budget. POSIX opens each directory and file relative to verified directory
descriptors with no-follow flags; Windows checks the opened handle's final
path before reading, additionally rejecting reparse points and device aliases.
Platforms without either mechanism refuse access. The Windows implementation
requires independent native Windows verification; Linux descriptor-relative
and stdio tests are the current evidence. Contract, historical dependency
snapshot and review inputs explicitly chosen at startup can reside separately
and are bounded as individual reads, not grants to browse their directories.
The role context identifies the file-access backend and root-override state.

This does not grant a role authority over arbitrary files. It is also not
production filesystem isolation: hard links, mounts, mutable file contents,
trusted Git metadata, operator-installed providers, and the host process's OS
permissions remain separate concerns. Review remains an operator-only action;
no write or external command tool is added by this goal.


Goal/session state and ad-hoc schemas currently remain in memory. Restarting does not resume checkpoint state. This is a local MCP service, not an OS sandbox or automatic code editor, and tool-returned observations are not independent evidence of correctness. Clients still own tool registration; this service cannot force a host model to use it before other host tools. The provided transport is the extracted stdio implementation, not a claim of official SDK certification. This is publicly viewable development-candidate source, not a package-registry publication; only the portable schema component has a new Apache-2.0 grant. Other distribution rights are not granted by this change; see [the scope index](LICENSES.md).

## RGANO as planning terrain

On `goal/terrain` the branch build starts at `0.2.3.0.dev0`. The release
baseline remains independent. With an exact visible roadmap ID as the
contract goal, `goal_preview` and `goal_compare` include its declared sources
even for routes that only read project state. Each route also reports sources
named by checkpoints, import dependencies and syntax errors. Clusters and
route mappings use one read of each source. None of these observations
dispatch checkpoints or grant acceptance. Run `python tests/test_terrain.py`
to check the stdio behavior.

The standalone manifest automatically enables source analysis for explicitly role-visible source artifacts (recognized suffix or `kind = "source"`). Add `artifacts = ["artifact-id"]` to a roadmap goal to map it to implementation files. The same artifact IDs must be permitted for each role that can read that goal. Use `roadmap_start` to get dependency terrain; `goal_preview` and `goal_compare` include mapped source IDs, import context, ranked structural reuse candidates and recovered RGANO neighbor relaxation. Unmapped goals stay explicitly unmapped. This is a discovery and planning input, not an approval engine.

- `rgano_introspect`: bounded role-wide source inventory, pair similarity and SHA-256.
- `rgano_analyze_file`: source metadata and transitive import context. In a goal checkpoint, default `expand=true` generates bounded context child goals when allowed by the immutable contract. Each child reads its own source (`expand=false`) so cyclic imports do not produce infinite recursion. These subgoals acquire context, not complete implementation or acceptance work.
- `rgano_find_similar`, `rgano_suggest_connection`: structural reuse candidates from actual source.
- `rgano_find_boundaries`: Python AST import graph, cycles, unresolved imports. No claim that an unresolved import is missing or that a static edge is runtime-reachable.
- `rgano_build_rgir_features`: original RGIR token/operation feature vector.
- `rgano_cluster_code_with_features`: original KSNE-style neighbor selection and consensus-label relaxation; first unchanged iteration is a heuristic, not proof of convergence.
- `rgano_process_conversation`: optional, for an explicitly role-allowed artifact declared with `kind = "conversation"` and a supported local JSON export. Recovers fenced code hashes and similarity candidates in memory; no automatic interpretation of history as instructions, and no writes.

Scope is the complete explicit role allowlist. There is no default source-count or aggregate byte ceiling. Operators may opt in to resource budgets in the project TOML (positive integers; omit either aggregate key to leave it unset):
```toml
[source_limits]
# max_files = 1000
# max_total_bytes = 16777216
# max_file_bytes = 262144
```
The per-file handle read budget remains 256 KiB by default and may be configured; root, role, path and regular-file access checks are unchanged. The same budgets apply to RGANO and local workspace observation. `project_state` reports effective values (null for unset counts/aggregate bytes). Declared non-source artifacts remain role-bound context and are returned separately from RGANO source artifacts; they are not compiler-source warning prerequisites. Conversation input remains 512 KiB, at most 32 reported fenced blocks. Relative Python imports are resolved against manifest-root module paths only; dynamic imports, other languages' dependency resolution, and package aliasing are not fully mapped. The original regex normalization and RGIR extraction are heuristic. Source fingerprints and current file hashes supplement, rather than replace, real application execution. No auto-generated alternatives or automatic edits: operators approve the exact route; recovered unrestricted RGANO file modification is deliberately not exposed. State is still session-local. Existing consumer adapters can use `Terrain` and its `register` method, and implement the new `planning_context(plans)` hook; the previous Almanac patch is not updated or revalidated in this release.

## Prepare a local goal branch (unreleased)

Use a trusted local Git worktree with the manifest at its root. Git must be installed
and the repository configuration and filters must be trusted. Run the stdio command
above with the consumer manifest. Set both permissions above only in the
authorized role table. Other roles can inspect their visible goals. Missing Git,
invalid refs or a manifest outside a worktree root yield `git: null` on discovery.

1. On the clean base branch call `commitment_context` with the exact roadmap
   `commitment_id`. Inspect `git` and independently confirm the base and dependency
   tips. For each branch, the local ref takes precedence. When absent, the
   server reads the cached `refs/remotes/origin/` ref and reports the exact
   ref name. This is a local observation only. A null tip requires explicit
   approval as null. Present tips must
   be ancestors of the base. Neither observation establishes goal acceptance.
2. In the approved goal JSON set `goal` to that ID. Use a `branch_prepare`
   step after an ordered `commitment_context` acceptance step for each transitive
   prerequisite. Use `mode = "acceptance"` and check `/status` for `CLOSED`.
   Context reads and `allow_subgoals` cannot substitute for these steps.
   The branch step takes arguments `commitment_id`, `worktree`, `base_branch`, `base_commit`,
   and `dependencies`, copying the last four from `git.worktree`, `git.current_branch`,
   `git.commit`, and `git.dependencies`. Check `/goal_branch` for equality with
   `goal/<ID>`. Supply the `release` tree with the normalized base and consecutive
   milestones. Assign each requirement once and include both the branch check
   and an `operator_review` requirement in the first milestone. See
   [the runnable contract](tests/test_revision.py) for a complete example.
3. Save the contract outside the checkout. Relaunch with `--goal-file PATH`,
   call `goal_select` then `goal_step` for that checkpoint. Inspect
   `observation.goal_branch` and `observation.goal_commit`. Only the local ref
   is created. Existing tips must descend from the pinned base. For this project
   Codex can then run `git switch goal/revision` in a clean, available checkout
   and compare `git rev-parse HEAD` to the receipt before editing.

The saved contract and local ref preserve goal ID, base and current work tip
while those files survive. Reopen the same contract and inspect `roadmap_start`
before explicitly selecting again. Selection, action history and review state
are session-local. A moved base or changed dependency requires fresh approval.
No remote operations, checkout, merge or roadmap edits are performed by this tool.

## Version and local gates

For this branch the recorded parent is `0.2.0`. A three-part baseline maps to
subgoal zero (`0.2.0.0`) for calculation only. The revision goal declares
`release_major = 1`, so the next goal starts at minor zero, `0.2.1.0`.
The development build uses the PEP 440 suffix `.devN` and reads its recorded
parent from `project.development_base`. A four-part release retains its actual
minor. Continuing the same goal advances that minor by one.

Inspect `roadmap_start` for working and recorded versions, Git identity, ordered
blockers and planned version. When `release_base_commit` is declared, the plan
also shows committed changes against that ancestor. Dirty files are excluded
and block review. Only role-visible artifact paths are listed.

To bind an existing Loom receipt, a goal can declare
`loom_checks = { replay = "receipt_artifact" }`. This maps the check ID to a
role-visible JSON artifact containing an array of records with `id`, `goals`,
`inputs` (exact artifact filenames to SHA-256), `verification_log` and
`log_sha256`. Missing, ambiguous, stale or inaccessible records hold the gate.
A hash match establishes consistency only. The operator still reviews the test
and candidate independently. See [the stdio example](tests/test_revision.py).

## Review one milestone locally

Reopen the approved contract on the clean goal branch and run its checkpoints
against the actual candidate. Inspect `goal_release`. A new ref alone has no
candidate changes. The next milestone must reach `REVIEW_REQUIRED`. Save the
snapshot outside the checkout. Compare its commit and diff with Git, inspect
the tests, then supply a JSON object mapping every changed path to a single-line
reason. A derived route must be recorded in the approved contract and rerun
before local advancement.

For projects using root `VERSION` and `CHANGELOG.md` files, preview with

```sh
python -m goaltree_mcp.review project.toml ../contract.json ../snapshot.json ../reasons.json
```

For GoalTree itself include `--goaltree-package` to synchronize the package
metadata too. Only the reviewing operator should repeat the command with
`--approve-review <snapshot_sha256>` after independent acceptance. The digest
binds the reviewed snapshot and provides no authentication. This updates local
metadata only. Inspect the diff before committing. Each file is replaced
separately. No Git merge, release upload or automatic goal closure occurs.

### Resume from a fresh clone

Check out the existing goal branch, inspect `commitment_context.git` and
compare the goal, base and dependency commits with the reviewed source.
If only an origin tracking ref exists for the goal, preparation refuses to
create a competing local branch. Git fetch and checkout remain external.
A new checkout has a new worktree identity. Review and bind its exact
arguments to a new local contract before selecting a route. Old approvals
and checkpoint results never transfer automatically.

## Local workspace observer

The optional observer runs inside the trusted stdio process. Install a reviewed
local provider in the same Python environment. Only the operator's command line
selects an installed `goaltree.observers` entry point. The manifest cannot load
Python or commands. An installed provider is trusted code, not sandboxed.

```sh
python -m goaltree_mcp --project project.toml --role maintainer --observer planekey
```

Set `observe_workspace = true` in the role. A goal's `observe_artifacts`
must name one or more role-visible artifact IDs. Optional `source_limits` settings above apply; by default no count or aggregate byte ceiling is set. Call `workspace_observe` with
`{"commitment_id":"planekey-observer"}` and optionally a short `suggestion`.
No caller chooses a path or service endpoint. The provider receives only
`(files, project_name, goal_id, suggestion)` where files maps relative names to
bytes. Return lowercase SHA-256 strings for `workspace_hash`, `report_hash`,
and each file in `source_hashes`, plus `risk_level`, `high_risk_files` and
a `suggestion_hash` when requested. GoalTree verifies exact source coverage.
Aggregate hashes and risk estimates are local provider observations only.

Bind the observed digest to an explicit `workspace_observe` checkpoint using
`/observation_sha256` after every prerequisite acceptance and directly before
`branch_prepare`. Include both checks and operator review in the first milestone.
Relaunch with the same provider and the approved `--goal-file`. Changes to
observed bytes hold the active route. Branch preparation, `goal_release` and
the external review command recheck evidence. Use the same `--observer` for
review. A missing provider cannot satisfy an observed release.

On this branch, the pinned CLOSED revision commit provides the accepted
`0.2.1.0` predecessor for planning `0.2.2.0`. The older recorded `0.2.0`
changelog remains the publication history. The original observer fork
determines the development counter independently. The previous revision
section describes the parent branch.

Run `python tests/test_observer.py planekey` with the provider installed to
exercise the local stdio gate in a disposable repository. No Bridge access,
credentials or publication are needed.

## Read-only GitHub dependency health

The built-in `github` observer adds a `dependency_health_query` MCP tool while
reusing the existing observer registration and role-scoped GoalTree context.
It reads repositories owned by the authenticated account with recent pushes,
Dependabot alerts, update PRs, dependency SBOMs, and Actions evidence. It has
no GitHub write methods.

```sh
GH_TOKEN=... python -m goaltree_mcp \
  --project project.toml --role maintainer --observer github
```

Use a read-only credential with the endpoint-appropriate repository access;
pass it through the environment, never the manifest or query arguments. Call
`dependency_health_query` with `{"since":"2026-11-01"}`. To apply the current
manifest's local package-to-goal links to one owned repository, also provide
`"goal_repository":"OWNER/REPOSITORY"`. The inventory query still reports all
owned repositories in scope. Local package links are declared under
`[dependency_health.goal_packages]` with canonical, versionless package URLs,
for example `terrain = ["pkg:pypi/numpy"]`. Goal prerequisites then propagate
to downstream goals; package-to-goal links are never guessed.

For other repositories, a role-visible JSON artifact can provide the explicit
goal map using `{"schema_version":1,"repositories":{"OWNER/REPOSITORY":{
"source_url":"https://github.com/OWNER/REPOSITORY/project.toml",
"source_sha256":"<64 lowercase hex characters>","goals":{"goal-id":{
"requires":[],"dependency_packages":["pkg:pypi/package"],
"artifacts":["src/file.py"],"status":"OPEN","description":"..."}}}}}`.
Reference it using `[dependency_health] goal_map_artifact = "artifact-id"`.
Include every prerequisite goal in that repository's mapping and allowlist the
artifact for the querying role. Keep account-specific maps and findings in a
private consumer project, not this public manifest.

Each source reports its own state: `no_findings` means a successful empty
endpoint response, while disabled alerts, inaccessible endpoints, and
unavailable graph exports remain explicit. A successful but incomplete SBOM
is `partial` and records packages without usable identifiers instead of
silently dropping them. `dependency_health_state` is
`verified_healthy` only when alerts are enabled and empty and an SBOM export is
available; its basis explicitly does not claim project CI success.
`project_ci` is assessed separately from check runs on the exact Dependabot PR
head SHA. Dependabot checks and graph-refresh runs are excluded. A successful
graph refresh is reported as inventory evidence only, never as a vulnerability
scan or project test pass. The test `python tests/test_dependency_health.py`
exercises these distinctions and verifies MCP registration.

### Use dependency evidence in planning

Run the query with `goal_repository` set to the repository described by
this project's manifest. Then call `roadmap_start` in the same session.
Its `dependency_health` section shows source coverage, graph refresh count,
finding URLs and ranked goals. Each linked `commitment_context` has a
`priority_input` in context mode. Route comparisons include priority inputs
for explicitly referenced goals. A new query replaces this session input.

Only open advisories and failing project checks tied to an open dependency
PR's exact head can contribute. GoalTree rebuilds package links using visible
local goals, follows prerequisites downstream and uses the highest score per
goal. Duplicate IDs count once. Historical external maps supply context only.
Coverage gaps and graph refreshes contribute zero. An empty ranking makes no
health claim. Priorities leave Loom checks, acceptance and execution unchanged.

For offline inspection, keep the query response in a private JSON file under
`result`, alongside `captured_at` and `local_goal_manifest_sha256` from the
original observation. Supply the reviewed file's SHA-256 at startup.

```sh
python -m goaltree_mcp --project project.toml --role maintainer --observer goaltree \
  --health-snapshot OWNER/REPOSITORY "$PRIVATE_QUERY" "$FILE_SHA256"
```

Call `roadmap_start` with `{}`. This reads role-scoped project inputs with no GitHub calls.
The operator chooses the repository and authorizes the file for this role.
A matching manifest produces a historical view. A changed manifest yields
`STALE_GOAL_SOURCE` and no ranking. A file digest checks identity only.

## Local validation

From the source root, with dependencies installed, run:

```sh
python tests/test_revision.py
python tests/test_observer.py goaltree
python tests/test_resume.py
python tests/test_dependency_health.py
python tests/test_action.py
python -m unittest discover -s tests -p test_access_boundary.py
python -m unittest discover -s tests -p test_retention.py
python -m unittest discover -s tests -p test_contract_schema.py
```

These exercise disposable local fixtures and stdio. The optional PlaneKey
provider needs its own trusted installation; live GitHub dependency evidence
and Windows native file-handle verification are separate from these tests.

### Source-scoped warning prerequisites

Enroll source goals in a warning evidence policy so active compiler warnings become actionable prerequisite goals and stale or missing evidence cannot permit closure. See [warning prerequisites](docs/warning-prerequisites.md) for receipt format and Cargo normalization.
