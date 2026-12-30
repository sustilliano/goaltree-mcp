"""Read-only GitHub Action client for the existing GoalTree stdio protocol."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def observe(workspace, manifest, role, goal):
    if workspace == Path(workspace.anchor):
        raise ValueError('Filesystem-wide CI workspace refused')
    path = Path(manifest)
    if (path.is_absolute() or '..' in path.parts or '.git' in path.parts
            or path.suffix != '.toml' or not (workspace / path).resolve().is_relative_to(workspace)
            or any((workspace / Path(*path.parts[:i])).is_symlink() for i in range(1,len(path.parts)+1))):
        raise ValueError('Invalid manifest')
    # Import from the action itself, never the consumer's working directory.
    cmd = [sys.executable, '-I', '-B', __file__, '--serve',
           '--project', str(workspace / path), '--workspace-root', str(workspace),
           '--role', role, '--observer', 'goaltree']
    requests = [
        dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
        dict(method='notifications/initialized'),
        dict(id=2, method='tools/call', params=dict(name='commitment_context',arguments=dict(commitment_id=goal))),
        dict(id=3, method='tools/call', params=dict(name='workspace_observe',arguments=dict(commitment_id=goal))),
    ]
    data = ''.join(json.dumps(dict(jsonrpc='2.0', **r))+'\n' for r in requests)
    result = subprocess.run(cmd, input=data, text=True, capture_output=True, timeout=90, check=True)
    replies = {row['id']:row['result'] for row in map(json.loads,result.stdout.splitlines())}
    context = replies[2]['structuredContent']
    receipt = replies[3]['structuredContent']
    if context['gates']['blockers']:
        raise ValueError('Incomplete goal prerequisites or local checks')
    if receipt['provider'] != 'goaltree' or not receipt['dry_run'] or receipt['environment'] != goal:
        raise ValueError('Unexpected observation')
    return receipt


def main():
    env = os.environ
    expected = env.get('OBSERVER_EXPECTED', '').strip().lower()
    if expected and not re.fullmatch('[0-9a-f]{64}',expected):
        sys.exit('Expected workspace hash must be 64 hexadecimal characters.')
    try:
        receipt = observe(Path(env['GITHUB_WORKSPACE']).resolve(),env['OBSERVER_MANIFEST'],
                          env['OBSERVER_ROLE'],env['OBSERVER_GOAL'])
        workspace = receipt['workspace_hash']
        observation = receipt['observation_sha256']
        count = receipt['files_scanned']
        if (type(count) is not int or not 1 <= count <= 48
                or not all(re.fullmatch('[0-9a-f]{64}',v) for v in (workspace,observation))):
            raise ValueError('Invalid receipt')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # Keep paths, file data and errors originating from the project out of public logs.
        sys.exit('Observation failed. Check manifest, goal, role permissions, file scope and prerequisite gates.')
    observed = env.get('OBSERVER_SHA')
    if observed:
        repo = env['GITHUB_WORKSPACE']
        def git(*args):
            return subprocess.check_output(['git', *args],cwd=repo,text=True).strip()
        if (not re.fullmatch('[0-9a-f]{40}',observed) or git('rev-parse','HEAD') != observed
                or git('status','--porcelain','--untracked-files=all')):
            sys.exit('STALE_OR_UNVERIFIED: checkout does not match event.')
        binding = dict(repository=env['GITHUB_REPOSITORY'], ref=env['GITHUB_REF'],
                       commit=observed, goal=env['OBSERVER_GOAL'], observation=observation)
        bound = hashlib.sha256(json.dumps(binding,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        print(f'Observed SHA {observed} receipt SHA-256 {bound}')
    with open(env['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
        if observed:
            print(f'observed-sha={observed}\nreceipt-sha256={bound}',file=out)
        print(f'workspace-hash={workspace}\nobservation-hash={observation}\nfiles-scanned={count}',file=out)
    with open(env['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as summary:
        print(f'## Workspace observation\n\n{count} authorized files\n\n'
              f'Workspace SHA-256 `{workspace}`\n\nReceipt SHA-256 `{observation}`\n\n'
              'Read-only observation. Independent review is still required.',file=summary)
    if expected and expected != workspace:
        sys.exit('Workspace differs from the configured baseline.')
    print(f'Observed {count} authorized files. Workspace SHA-256 {workspace}')


if __name__ == '__main__':
    if sys.argv[1:] and sys.argv[1] == '--serve':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from goaltree_mcp.project import main as serve
        sys.exit(serve(sys.argv[2:]))
    main()
