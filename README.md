# GoalTree MCP — 0.1.0 development candidate

Original project by [sustilliano](https://github.com/sustilliano).

A project-independent Model Context Protocol service for navigating development goals. The goal is the destination; requirements are constraints; checkpoints, dependencies, hybrid routes and recovery destinations determine the path. The consumer project owns its roadmap, schemas, evidence, operations and release policy. The engine does not contain Planetary Almanac's roadmap or require its runtime.

## Run locally

Requires Python 3.11+ and `jsonschema>=4.18,<5`. From this extracted directory, either install into a local environment (`python -m pip install .`) or run `python -m goaltree_mcp --project project.toml --role maintainer` directly if jsonschema is already available. Register that command and its arguments as a **stdio** MCP server in your compatible agent host; set its working directory or use absolute project paths. MCP messages occupy stdout; diagnostics go to stderr. No web service or camera hardware is needed.

`project.toml` in this source distribution is a real example for the GoalTree project itself. Replace it with a manifest in your own project. It names version and changelog files, role-visible artifacts, self-contained Draft 2020-12 JSON Schemas, and roadmap goals with prerequisite edges. Only explicitly permitted files are readable. Example project schemas demonstrate the manifest format; they do not replace your application schemas. Ingest additional schemas in a session with `schema_ingest`, and validate documents with `schema_validate` or `project_schema_validate`. The bounded schema bridge currently requires dereferenced schemas and refuses regex and dynamic/external references.

Use `roadmap_start` first. It returns the actual version/changelog identity, role-visible roadmap, dependency order and the active goal (if one is bound). `goal_preview` accepts a proposed goal with requirements, exact tool bindings and alternative routes. The operator saves the approved JSON contract locally, then restarts with `--goal-file PATH`. In goal mode, use `goal_compare`, `goal_select`, `goal_step`, `goal_status`, `goal_customize`, `goal_subgoal`, `goal_event` and `goal_divert`. Dependencies from project-owned schemas and roadmap edges can expand the itinerary when the contract permits. Explicit contingencies and action/time limits govern recovery. Reading a roadmap entry is not satisfying its requirement; schema validation is not product verification.

## Integrating an application

`goaltree_mcp.core.BaseContext` is the adapter boundary. A trusted local Python adapter registers concrete tools with `add(name, description, input_schema, callable)`, sets `read_only_tools`, `managed_tools`, `async_tools`, and `dependency_tools`, and calls `bind_goal(approved_contract)`. It may override `dependencies_for`, `dependency_check`, `qualify_checks`, `job_result`, `job_status`, `project_resources`, `project_read` and `role_context`. Call `serve(context)` for stdio transport. The generic engine owns goal execution, dependency expansion, route comparison and recovery. Application-specific operations, credentials and permission enforcement remain in the consumer. No executable Python or shell commands are loaded from a project manifest.

Release version planning is optional: roles that opt into `release_versions = true` can use the existing four-component goal/subgoal mapping. The engine exports a reviewed milestone snapshot; the consumer's own release tooling handles publication and changelog writing. Other version policies can be integrated later; the default consumer does not require a four-part version.

## Boundaries

Goal/session state and ad-hoc schemas currently remain in memory. Restarting does not resume checkpoint state. This is a local MCP service, not an OS sandbox or automatic code editor, and tool-returned observations are not independent evidence of correctness. Clients still own tool registration; this service cannot force a host model to use it before other host tools. The provided transport is the extracted stdio implementation, not a claim of official SDK certification. This is publicly viewable development-candidate source, not a package-registry publication; distribution licensing has not been selected by the owner.

