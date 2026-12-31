"""Read-only GitHub Action client for the existing GoalTree stdio protocol."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


# The Action is a smaller deployment than the development MCP. Its callers
# cannot enable a provider, branch/release operations, or arbitrary tool sets.
CI_TOOLS = frozenset({'artifact_read', 'commitment_context', 'workspace_observe'})
UNGRANTED = ('branch_prepare', 'goal_release', 'goal_step', 'schema_ingest',
             'dependency_health_query')
# Invalid manifest identifiers, not names of real artifacts or goals.
PROBE_ID = '_ci-boundary-probe'


def serve_ci(argv):
    from goaltree_mcp.core import serve
    from goaltree_mcp.project import ProjectContext
    parser = argparse.ArgumentParser(description='Confined Action stdio server')
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--workspace-root', type=Path, required=True)
    parser.add_argument('--role', required=True)
    args = parser.parse_args(argv)
    ctx = ProjectContext(args.project, args.role, provider='goaltree',
                         workspace_root=args.workspace_root)
    if ctx.release_enabled or 'branch_prepare' in ctx.tools:
        raise ValueError('CI role cannot grant branch or release authority')
    if not CI_TOOLS <= ctx.read_only_tools:
        raise ValueError('CI role must grant read-only observation')
    ctx.tools = {name: ctx.tools[name] for name in sorted(CI_TOOLS)}
    for attr in ('read_only_tools', 'managed_tools', 'async_tools',
                 'dependency_tools', 'checkpoint_only'):
        getattr(ctx, attr).intersection_update(CI_TOOLS)
    serve(ctx)


def child_environment():
    # The stdio process needs the interpreter, Git and locale, not GitHub
    # credentials, provider API keys, deployment tokens or caller PYTHONPATH.
    keep = ('PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR',
            'LANG', 'LC_ALL', 'LC_CTYPE')
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0')
    return env


def verify_boundary(rows, role, receipt):
    tools = rows[4]['result']['tools']
    names = [row['name'] for row in tools]
    context = json.loads(rows[5]['result']['contents'][0]['text'])
    if (len(names) != len(CI_TOOLS) or set(names) != CI_TOOLS
            or context['role'] != role or set(context['tools']) != CI_TOOLS
            or context['goal_mode'] is not False
            or context['file_access']['filesystem_root_override'] is not False):
        raise ValueError('CI capability boundary differs')
    for i in range(6, 6+len(UNGRANTED)):
        error = rows[i].get('error', {})
        if error.get('code') != -32602 or error.get('message') != 'Unknown or ungranted tool':
            raise ValueError('CI ungranted capability not denied')
    first = 6 + len(UNGRANTED)
    artifact = rows[first].get('result', {})
    scope = rows[first+1].get('result', {})
    if (artifact.get('isError') is not True
            or artifact.get('content') != [{'type':'text','text':'Artifact outside role or unknown'}]
            or scope.get('isError') is not True):
        raise ValueError('CI out-of-scope operation not denied')
    evidence = dict(schema='goaltree-ci-boundary/1', role=role,
                    backend=context['file_access']['backend'], root_override=False,
                    tools=sorted(names), denied=list(UNGRANTED)+['unlisted_artifact','unlisted_goal'],
                    observation_sha256=receipt['observation_sha256'])
    return hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()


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
           '--role', role]
    requests = [
        dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18', capabilities={}, clientInfo=dict(name='goaltree-ci',version='1'))),
        dict(method='notifications/initialized'),
        dict(id=2, method='tools/call', params=dict(name='commitment_context',arguments=dict(commitment_id=goal))),
        dict(id=3, method='tools/call', params=dict(name='workspace_observe',arguments=dict(commitment_id=goal))),
        dict(id=4, method='tools/list', params={}),
        dict(id=5, method='resources/read', params=dict(uri='goaltree://context/role')),
    ]
    # A real direct call, not merely checking that tools/list omits the name.
    requests.extend(dict(id=i, method='tools/call', params=dict(name=name,arguments={}))
                    for i, name in enumerate(UNGRANTED, 6))
    first = 6 + len(UNGRANTED)
    requests.extend([
        dict(id=first, method='tools/call', params=dict(name='artifact_read',arguments=dict(artifact=PROBE_ID))),
        dict(id=first+1, method='tools/call', params=dict(name='workspace_observe',arguments=dict(commitment_id=PROBE_ID))),
    ])
    data = ''.join(json.dumps(dict(jsonrpc='2.0', **r))+'\n' for r in requests)
    result = subprocess.run(cmd, input=data, text=True, capture_output=True, timeout=90, check=True, env=child_environment())
    rows = list(map(json.loads,result.stdout.splitlines()))
    replies = {row['id']:row for row in rows}
    expected_ids = set(range(1, first+2))
    if set(replies) != expected_ids or len(replies) != len(rows):
        raise ValueError('Incomplete or unexpected CI protocol evidence')
    if replies[1]['result']['protocolVersion'] != '2025-06-18':
        raise ValueError('Unexpected CI protocol')
    context = replies[2]['result']['structuredContent']
    receipt = replies[3]['result']['structuredContent']
    if context['gates']['blockers']:
        raise ValueError('Incomplete goal prerequisites or local checks')
    if receipt['provider'] != 'goaltree' or not receipt['dry_run'] or receipt['environment'] != goal:
        raise ValueError('Unexpected observation')
    boundary = verify_boundary(replies, role, receipt)
    return receipt, boundary


def main():
    env = os.environ
    expected = env.get('OBSERVER_EXPECTED', '').strip().lower()
    if expected and not re.fullmatch('[0-9a-f]{64}',expected):
        sys.exit('Expected workspace hash must be 64 hexadecimal characters.')
    try:
        receipt, boundary = observe(Path(env['GITHUB_WORKSPACE']).resolve(),env['OBSERVER_MANIFEST'],
                          env['OBSERVER_ROLE'],env['OBSERVER_GOAL'])
        workspace = receipt['workspace_hash']
        observation = receipt['observation_sha256']
        count = receipt['files_scanned']
        if (type(count) is not int or not 1 <= count <= 48
                or not all(re.fullmatch('[0-9a-f]{64}',v) for v in (workspace,observation,boundary))):
            raise ValueError('Invalid receipt')
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError):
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
                       commit=observed, goal=env['OBSERVER_GOAL'], observation=observation, boundary=boundary)
        bound = hashlib.sha256(json.dumps(binding,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        print(f'Observed SHA {observed} receipt SHA-256 {bound}')
    with open(env['GITHUB_OUTPUT'],'a',encoding='utf-8') as out:
        if observed:
            print(f'observed-sha={observed}\nreceipt-sha256={bound}',file=out)
        print(f'workspace-hash={workspace}\nobservation-hash={observation}\nfiles-scanned={count}\ndeployment-boundary-sha256={boundary}',file=out)
    with open(env['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as summary:
        print(f'## Workspace observation\n\n{count} authorized files\n\n'
              f'Workspace SHA-256 `{workspace}`\n\nReceipt SHA-256 `{observation}`\n\n'
              f'Deployment boundary SHA-256 `{boundary}`\n\n'
              'PASS: seven forbidden operations denied in this stdio session; '
              'only three read-only Action tools registered. '
              'This does not attest an independent review or a remote service.',file=summary)
    if expected and expected != workspace:
        sys.exit('Workspace differs from the configured baseline.')
    print(f'Observed {count} authorized files. Workspace SHA-256 {workspace}')


if __name__ == '__main__':
    if sys.argv[1:] and sys.argv[1] == '--serve':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        try:
            sys.exit(serve_ci(sys.argv[2:]))
        except (OSError, ValueError, KeyError, TypeError):
            sys.exit('CI deployment refused.')
    main()
