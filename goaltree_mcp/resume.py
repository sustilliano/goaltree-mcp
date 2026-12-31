"""Inspect an operator-pinned Git snapshot. Never replay or install its route."""
import json
import re
from pathlib import Path

from . import observer
from .access import checked_root
from .core import Goal, digest, obj
from .revision import Repository
from .versioning import goal_release_snapshot, release_base


def register(ctx, directory, commit, path, checksum):
    if (ctx.goal or not ctx.release_enabled or 'branch_prepare' not in ctx.tools
            or 'workspace_observe' not in ctx.tools):
        raise ValueError('Preview requires an unbound observer and versioned branch role')
    if (not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', commit)
            or not re.fullmatch('[a-f0-9]{64}', checksum)
            or not re.fullmatch(r'[A-Za-z0-9_./-]+\.json', path)
            or Path(path).is_absolute() or '..' in Path(path).parts):
        raise ValueError('Require a Git commit, relative JSON path and snapshot SHA-256')

    def preview():
        out = dict(state='HELD', authorization='NONE', evidence_commit=commit,
                   snapshot_sha256=checksum, blockers=[])
        try:
            repo = Repository(checked_root(directory, allow_filesystem_root=ctx.files.root_override))
            snapshot = json.loads(repo.blob(commit, path))
            inspect(ctx, snapshot, out)
        except Exception:
            # Validation exceptions can include private contract text and local paths.
            out['blockers'].append('Invalid, unavailable or incompatible evidence or checkout')
        if not out['blockers']:
            out['state'] = 'PREVIEW_ONLY'
        return out

    ctx.add('goal_resume_preview', 'Compare pinned historical checkpoints with current inputs. '
            'No approvals, route, actions or budget are restored.', obj(), preview)


def inspect(ctx, snapshot, out):
    contract, status = snapshot['contract'], snapshot['status']
    key = contract['goal']
    evidence = status['release_evidence']
    branch = evidence['branch']
    plan, = [p for p in contract['alternatives'] if p['id'] == status['selected']]
    steps = {s['id']:s for s in plan['steps']}
    bind, = [s for s in steps.values() if s['tool'] == 'branch_prepare']
    record = status['steps'][bind['id']]
    args = bind['arguments']
    base, tip = branch['base_commit'], branch['goal_commit']
    name = 'goal/' + key
    sha = digest(contract)
    # Only a completed route with one final branch checkpoint has a unique cursor.
    graph = status['effective_dependencies']
    terminals = set(graph).difference(*(set(v) for v in graph.values()))
    if (snapshot['snapshot_sha256'] != out['snapshot_sha256']
            or snapshot != goal_release_snapshot(contract['release']['base_version'], contract, status)
            or contract['role'] != ctx.role or key not in ctx.observed
            or key != status['goal'] or key != branch['commitment_id']
            or evidence['workspace']['project'] != ctx.project
            or sha != status['contract_sha256'] or sha != branch['contract_sha256']
            or digest(plan) != status['selected_route_sha256']
            or terminals != {bind['id']} or set(graph) != steps.keys()
            or any(set(graph[k]) != set(s['after']) for k,s in steps.items())
            or any(status['steps'][k]['status'] != 'PASS' for k in steps)
            or record['observation_sha256'] != digest(branch)
            or any(branch[k] != value for k,value in args.items())
            or name != branch['goal_branch'] or name != branch['current_branch']
            or branch['goal_ref'] != 'refs/heads/'+name or tip != branch['commit']
            or branch['dirty'] or branch['created']
            or status['state'] != 'REVIEW_REQUIRED' or evidence['blockers']
            or snapshot['tree']['milestones'][0]['disposition'] != 'REVIEW_REQUIRED'):
        raise ValueError('Unsupported or mismatched checkpoint')

    repo = Repository(ctx.root)
    fresh = repo.freshness(name, tip)
    gates = ctx.gates(key)
    out.update(goal=key, freshness=fresh, version=branch['build']['development_version'],
               base_commit=base, base_branch=branch['base_branch'], base_version=branch['base_version'],
               prerequisites=gates['prerequisites'], local_checks=gates['local_checks'],
               contract_sha256=sha, route_sha256=digest(plan),
               last_evidenced=dict(id=bind['id'], observation_sha256=digest(branch)))
    holds = out['blockers']
    if fresh['state'] != 'CURRENT_AT_FETCH':
        holds.append(fresh['state'])
    if ctx.config_sha256 != evidence['manifest_sha256']:
        holds.append('Manifest changed')
    if gates['blockers'] or gates != evidence['gates'] or gates != branch['gates']:
        holds.append('Prerequisite or Loom checks changed')
    project = ctx.project_state()
    if project['version'] != out['version'] or project.get('build') != dict(branch['build'], goal=key):
        holds.append('Development identity changed')
    if holds:
        return

    # Validate the original route without selecting it. Use this checkout's identity
    # only for read-only verification. Never substitute it into the old contract.
    goal = Goal(ctx, contract)
    if (branch['base_version'] != release_base(goal.release_base)
            or branch['recorded_version'] != ctx.base_version
            or branch['next_milestone'] != goal.release_tree['milestones'][0]['version']
            or branch['predecessor'] != ctx.predecessor(key)):
        holds.append('Version or predecessor changed')
    ctx.verify_base(repo, base, key)
    pins = [('goal/'+k, v) for k,v in branch['dependencies'].items()]
    pins.append((branch['base_branch'], base))
    for ref, pin in pins:
        if not pin or repo.ref_tip('refs/remotes/origin/'+ref) != pin:
            holds.append('Base or dependency missing or changed at fetch')
    changes = ctx.changes(repo, base, tip)
    if (not changes['changed_count'] or len(changes['changed_paths']) != changes['changed_count']
            or any(evidence[k] != v for k,v in changes.items())):
        holds.append('Candidate scope changed')
    try:
        if observer.recheck(ctx, key, steps, status['steps']) != evidence['workspace']:
            holds.append('Workspace evidence changed')
    except (ValueError, OSError):
        holds.append('Workspace observation stale or unavailable')
    try:
        state = repo.verify(key, ctx.goal_graph[key], repo.identity, branch['base_branch'],
                            base, branch['dependencies'])
    except ValueError:
        holds.append('Dirty worktree or stale base or dependency refs')
        return
    if state['commit'] != tip or repo.freshness(name, tip) != fresh:
        holds.append('Checkout changed during preview')
