"""Optional, operator-installed local observation. No path or command arguments."""
import hashlib
import re
from importlib.metadata import entry_points

from .core import IDENT, digest, obj


def load_provider(name):
    if not IDENT.fullmatch(name):
        raise ValueError('Invalid observer name')
    if name == 'github':
        from .dependency_health import GitHubDependencyObserver
        return GitHubDependencyObserver()
    matches = list(entry_points(group='goaltree.observers', name=name))
    if len(matches) != 1:
        raise ValueError('Install exactly one matching trusted observer provider')
    return matches[0].load()


def register(ctx, provider):
    ctx.observed = {}
    ctx.policy_plan = None
    policy_goals = set()
    for key in ctx.visible_goals:
        policy = ctx.goals[key].get('policy_evaluate',False)
        if type(policy) is not bool:
            raise ValueError('Invalid policy evaluator selection')
        if policy:
            policy_goals.add(key)
        items = ctx.goals[key].get('observe_artifacts')
        if items is None:
            if policy: raise ValueError('Policy evaluation requires declared observation artifacts')
            continue
        if (not isinstance(items, list) or not items or (ctx.source_limits['max_files'] is not None and len(items) > ctx.source_limits['max_files'])
                or any(not isinstance(k, str) for k in items) or len(set(items)) != len(items)):
            raise ValueError('Invalid observation scope')
        ctx.observed[key] = items
    allowed = sorted(k for k,v in ctx.observed.items() if set(v) <= ctx.visible_artifacts)
    implementation = None if not provider or provider == 'goaltree' else load_provider(provider)
    scan = implementation if callable(implementation) else getattr(implementation, 'scan', None)

    dependency_health = getattr(implementation, 'dependency_health', None)
    if callable(dependency_health):
        def query(since, goal_repository=None):
            ctx.health_plan = None
            ctx.project_state()
            if getattr(ctx, 'dependency_health_map_source', None):
                current = hashlib.sha256(ctx.file_bytes(ctx.dependency_health_map_source)).hexdigest()
                if current != ctx.dependency_health_map_sha256:
                    raise ValueError('Dependency-health goal map changed; reopen the session')
            warning_snapshot = ctx.warning_snapshot()
            local_goals = {k:dict(v, status=ctx.effective_status(k,warning_snapshot))
                           for k,v in ctx.local_dependency_goal_map.items()}
            result = dependency_health(
                since=since,
                goal_repository=goal_repository,
                goal_map=getattr(ctx, 'dependency_health_goal_map', None),
                local_goals=local_goals,
            )

            if goal_repository:
                from .dependency_health import planning_input
                ctx.health_plan = planning_input(result, goal_repository, local_goals,
                                                 ctx.config_sha256, ctx.config_sha256)
            return result

        ctx.add(
            'dependency_health_query',
            'Read owned-repository Dependabot, dependency graph, and linked PR check evidence. '
            'Graph refreshes are never treated as security or project-test passes.',
            obj({
                'since': {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'},
                'goal_repository': {'type': 'string', 'maxLength': 253},
            }, ('since',)),
            query,
        )

    if not provider or not allowed:
        return

    def observe(commitment_id, suggestion=None):
        ctx.project_state()
        if commitment_id not in allowed:
            raise ValueError('Observation outside role')
        if commitment_id in policy_goals:
            ctx.policy_plan = None
        files, hashes = {}, {}
        total = 0
        for artifact in ctx.observed[commitment_id]:
            path = ctx.artifacts[artifact]['file']
            raw = ctx.file_bytes(path, ctx.source_limits['max_file_bytes'])
            total += len(raw)
            if path in files:
                raise ValueError('Ambiguous observation')
            if ctx.source_limits['max_total_bytes'] is not None and total > ctx.source_limits['max_total_bytes']:
                raise ValueError('Observation exceeds operator-configured max_total_bytes')
            files[path] = raw
            hashes[path] = hashlib.sha256(raw).hexdigest()
        try:
            if scan is None:
                workspace = digest(hashes)
                result = dict(workspace_hash=workspace, source_hashes=hashes,
                              report_hash=digest([ctx.project,commitment_id,workspace]),
                              risk_level='unassessed', high_risk_files=None)
                if suggestion is not None:
                    result['suggestion_hash'] = digest([workspace,suggestion])
            else:
                result = scan(dict(files), ctx.project, commitment_id, suggestion)
            fields = ['workspace_hash', 'report_hash']
            if suggestion is not None:
                fields.append('suggestion_hash')
            if (result['source_hashes'] != hashes
                    or any(not re.fullmatch('[0-9a-f]{64}', result[k]) for k in fields)
                    or (scan is not None and (
                        result['risk_level'] not in ('low','medium','high','critical')
                        or type(result['high_risk_files']) is not int
                        or not 0 <= result['high_risk_files'] <= len(files)))):
                raise ValueError()
        except Exception:
            raise ValueError('Incomplete or invalid local observation') from None
        evidence = dict(provider=provider, project=ctx.project, environment=commitment_id,
                        role=ctx.role, manifest_sha256=ctx.config_sha256,
                        source_hashes=hashes, files_scanned=len(files),
                        risk_level=result['risk_level'], high_risk_files=result['high_risk_files'],
                        **{k:result[k] for k in fields})
        if commitment_id in policy_goals:
            paths = {aid:ctx.artifacts[aid]['file'] for aid in ctx.observed[commitment_id]}
            graph = {k:ctx.goal_graph[k] for k in ctx.visible_goals}
            linked = {k:set(ctx.goal_artifacts.get(k,())) | set(ctx.observed.get(k,())) for k in graph}
            warning_snapshot = ctx.warning_snapshot()
            evidence['policy_evaluation'] = ctx.terrain.policy_context(
                files, paths, linked, graph, {k:ctx.effective_status(k,warning_snapshot) for k in graph})
            ctx.policy_plan = dict(hashes=dict(hashes), manifest_sha256=ctx.config_sha256,
                                   result=evidence['policy_evaluation'])
        return dict(**evidence, observation_sha256=digest(evidence), dry_run=True,
                    basis='Local file identity and advisory risk only. Independent review required.')

    ctx.add('workspace_observe','Read scoped workspace evidence. Suggestions are dry-run only.',
            obj({'commitment_id':{'enum':allowed},'suggestion':{'type':'string','minLength':1,'maxLength':512}},
                ('commitment_id',)), observe)
    ctx.checkpoint_only.add('workspace_observe')


def check_route(ctx, key, steps, branch, first):
    if key not in ctx.observed:
        return
    scans = [s for s in steps.values() if s['tool']=='workspace_observe']
    if (len(scans)!=1 or scans[0]['arguments']['commitment_id']!=key
            or scans[0]['id'] not in branch['after'] or not set(scans[0]['checks']) <= set(first)):
        raise ValueError('Require one scoped observation immediately before branch preparation')


def recheck(ctx, key, steps, records):
    if key not in ctx.observed:
        return None
    scan, = [s for s in steps.values() if s['tool']=='workspace_observe']
    record = records[scan['id']]
    current = ctx.tools['workspace_observe'][1](**scan['arguments'])
    if record['status'] != 'PASS' or digest(current) != record.get('observation_sha256'):
        raise ValueError('Workspace evidence stale. Recheck sources.')
    return current
