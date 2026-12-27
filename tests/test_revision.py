"""Run from the source root with python tests/test_revision.py."""
import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def server(role='writer', approved=False):
    cmd = [sys.executable, '-m', 'goaltree_mcp', '--project', str(manifest), '--role', role]
    if approved:
        cmd.extend(['--goal-file', str(contract)])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def rpc(method, **params):
            print(json.dumps(dict(jsonrpc='2.0', id=1, method=method, params=params)),
                  file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def call(name, denied=False, **arguments):
            reply = rpc('tools/call', name=name, arguments=arguments)
            if denied:
                assert 'error' in reply or reply['result'].get('isError'), reply
                return
            assert 'result' in reply and not reply['result'].get('isError'), reply
            return json.loads(reply['result']['content'][0]['text'])

        assert 'result' in rpc('initialize', protocolVersion='2025-06-18')
        print('{"jsonrpc":"2.0","method":"notifications/initialized"}', file=proc.stdin, flush=True)
        yield call


def git(*args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()


def execute(denied=False):
    with server(approved=True) as call:
        call('branch_prepare', denied=True, **args)
        call('goal_select', alternative='local', reason='Use approved local ref')
        result = call('goal_step', step_id='prepare', denied=denied)
        if not denied:
            return result['observation']


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory) / 'consumer'
    root.mkdir()
    manifest = root / 'project.toml'
    contract = root.parent / 'approved.json'
    manifest.write_text("""[project]
name = "Example"
version = "1.0.0"
[roles.writer]
prepare_branches = true
goals = ["base", "Ship"]
[roles.reader]
goals = ["base", "Ship"]
[goals.base]
description = "Foundation"
[goals.Ship]
description = "Deliver"
requires = ["base"]
""")
    with server('reader') as call:
        assert call('roadmap_start')['goals'][0]['git'] is None
    git('init', '-q', '-b', 'main')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'base')
    base = git('rev-parse', 'HEAD')
    git('branch', 'goal/base')
    with server() as call:
        state = call('commitment_context', commitment_id='Ship')['git']
        args = dict(commitment_id='Ship', worktree=state['worktree'], base_branch='main',
                    base_commit=base, dependencies={'base': base})
        call('branch_prepare', denied=True, **args)
    with server('reader') as call:
        call('branch_prepare', denied=True, **args)
    step = dict(id='prepare', tool='branch_prepare', arguments=args, after=[],
                checks=['ref'], purpose='Prepare branch')
    plan = dict(id='local', description='Local branch', tradeoffs='No checkout', steps=[step])
    check = dict(id='ref', description='Exact branch', mode='check', tool='branch_prepare',
                 predicate=dict(path='/goal_branch', op='eq', value='goal/Ship'))
    review = dict(id='review', description='Review work', mode='operator_review')
    contract.write_text(json.dumps(dict(goal='Ship', role='writer', max_actions=1,
        max_elapsed_s=60, constraints=['Local only'], alternatives=[plan],
        requirements=[check, review], no_alternative_reason='Only approved base')))
    git('switch', '-qc', 'wrong')
    execute(denied=True)
    git('switch', '-q', 'main')
    dirty = root / 'unsaved'
    dirty.write_text('keep')
    execute(denied=True)
    assert dirty.read_text() == 'keep' and not git('branch', '--list', 'goal/Ship')
    dirty.unlink()
    receipt = execute()
    assert receipt['created'] and receipt['goal_commit'] == git('rev-parse', 'goal/Ship') == base
    assert git('branch', '--show-current') == 'main'
    git('switch', '-q', 'goal/Ship')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '--allow-empty', '-qm', 'work')
    resumed = execute()
    assert not resumed['created'] and resumed['goal_commit'] == git('rev-parse', 'HEAD') != base
    print(receipt, resumed)
