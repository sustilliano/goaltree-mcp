"""Operator-only local milestone advancement. Never registered as an MCP tool."""
import argparse
import json
import tomllib
import tempfile
from pathlib import Path

from . import observer, retention
from .access import read_operator_file
from .core import digest, encode
from .project import ProjectContext, read_contract
from .revision import Repository
from .versioning import goal_release_snapshot


def review(project, contract, snapshot, reasons, package=False, provider=None, *, allow_filesystem_root=False):
    ctx = ProjectContext(project, contract['role'], contract, provider, allow_filesystem_root=allow_filesystem_root)
    status = snapshot['status']
    if ('branch_prepare' not in ctx.tools or not ctx.goal.release_tree
            or status['contract_sha256'] != ctx.goal.sha
            or goal_release_snapshot(ctx.goal.release_base, contract, status) != snapshot):
        raise ValueError('Contract or snapshot mismatch')
    milestone = snapshot['tree']['milestones'][0]
    if milestone['disposition'] != 'REVIEW_REQUIRED':
        raise ValueError('Next milestone is pending or held')
    evidence = status['release_evidence']
    if evidence['blockers'] or evidence['manifest_sha256'] != ctx.config_sha256:
        raise ValueError('Unresolved gates or changed project')
    plan = ctx.goal.plans.get(status['selected'])
    if not plan or digest(plan) != status['selected_route_sha256']:
        raise ValueError('Review requires the exact route in the approved contract')
    step, = [s for s in plan['steps'] if s['tool'] == 'branch_prepare']
    receipt = evidence['branch']
    key = contract['goal']
    repo = Repository(ctx.root)
    args = dict(step['arguments'])
    args.pop('commitment_id')
    ctx.verify_base(repo, args['base_commit'], key)
    actual = observer.recheck(ctx,key,{s['id']:s for s in plan['steps']},status['steps'])
    if actual != evidence.get('workspace') or ctx.predecessor(key) != receipt.get('predecessor'):
        raise ValueError('Workspace or predecessor changed')
    state = repo.verify(key, ctx.goal_graph[key], **args)
    origin = ctx.goals[key].get('branch_base_commit', args['base_commit'])
    build = repo.build(milestone['version'], origin, state['commit'])
    if (receipt.get('build') != build or state['current_branch'] != state['goal_branch'] or state['commit'] != receipt['goal_commit']
            or receipt['base_commit'] != args['base_commit'] or receipt['contract_sha256'] != ctx.goal.sha
            or receipt['next_milestone'] != milestone['version']
            or digest(receipt) != status['steps'][step['id']]['observation_sha256']
            or ctx.gates(key) != evidence['gates'] or evidence['gates']['blockers']):
        raise ValueError('Candidate or gate evidence changed')
    changes = ctx.changes(repo, args['base_commit'], state['commit'])
    if (not changes['changed_count'] or changes['changed_count'] != len(changes['changed_paths'])
            or any(evidence[k] != v for k,v in changes.items())
            or not isinstance(reasons, dict) or set(reasons) != set(changes['changed_paths'])
            or any(not isinstance(v,str) or not v.strip() or len(v.splitlines()) != 1 for v in reasons.values())):
        raise ValueError('Require exact candidate changes and a reason per path')
    if ctx.version_file != 'VERSION' or ctx.changelog_file != 'CHANGELOG.md':
        raise ValueError('Use the consumer publisher for other metadata layouts')
    old = ctx.file_bytes('CHANGELOG.md')
    new = milestone['version']
    if (repo.blob(args['base_commit'], 'CHANGELOG.md') != old.decode().rstrip('\n')
            or not old.startswith(f'# [{ctx.base_version}]'.encode())
            or f'# [{new}]'.encode() in old):
        raise ValueError('Retain the original baseline changelog')
    title = ' '.join(milestone['title'].split())
    record = dict(goal=key, snapshot_sha256=snapshot['snapshot_sha256'], changes=changes,
                  reasons=reasons, tree=snapshot['tree'])
    entry = f'# [{new}] — {title}\n\nLocal operator review recorded.\n\n    {encode(record)}\n\n'
    updates = {'VERSION': (new+'\n').encode(), 'CHANGELOG.md':entry.encode()+old}
    if package:
        # The package reads VERSION on promotion. Never rewrite Python sources.
        config = tomllib.loads(ctx.file_bytes('pyproject.toml').decode())
        if (config['project']['name'] != 'goaltree-mcp'
                or config['tool']['setuptools']['dynamic']['version']['attr'] != 'goaltree_mcp.__version__'
                or evidence['branch']['build']['branch_version'] != new):
            raise ValueError('Package version mismatch')
    return ctx.root, record, updates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project','contract','snapshot','reasons'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--approve-review', metavar='SNAPSHOT_SHA256')
    parser.add_argument('--goaltree-package', action='store_true')
    parser.add_argument('--observer')
    parser.add_argument('--allow-filesystem-root', action='store_true')
    parser.add_argument('--retention-plan', type=Path, help='Optional operator-selected artifact retention plan')
    parser.add_argument('--artifact-root', type=Path, help='Explicit artifact staging directory')
    args = parser.parse_args()
    if (args.retention_plan is None) != (args.artifact_root is None):
        parser.error('--retention-plan and --artifact-root must be supplied together')
    snapshot = json.loads(read_operator_file(args.snapshot, 4*1024*1024))
    root, record, updates = review(args.project, read_contract(args.contract),
                                   snapshot,
                                   json.loads(read_operator_file(args.reasons, 4*1024*1024)), args.goaltree_package, args.observer,
                                   allow_filesystem_root=args.allow_filesystem_root)
    result = dict(record=record, metadata=list(updates))
    if args.retention_plan is not None:
        plan = json.loads(read_operator_file(args.retention_plan, retention.MAX_PLAN))
        result['retention'] = retention.prepare(plan, args.artifact_root, snapshot, record)
        result['local_review'] = 'PREVIEW_ONLY'
    if args.approve_review is None:
        print(encode(result))
        return
    if args.approve_review != record['snapshot_sha256']:
        raise ValueError('Approval must identify this exact reviewed snapshot')
    # Stage on the same filesystem. Only replace fixed, validated local files.
    with tempfile.TemporaryDirectory(dir=root) as staging:
        for name, data in updates.items():
            (Path(staging)/Path(name).name).write_bytes(data)
        for name in updates:
            (Path(staging)/Path(name).name).replace(root/name)
    if 'retention' in result:
        result['local_review'] = 'LOCAL_REVIEW_RECORDED'
    print(encode(result))


if __name__ == '__main__':
    main()
