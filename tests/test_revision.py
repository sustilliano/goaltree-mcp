"""Run from the source root with python tests/test_revision.py."""
import hashlib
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


def execute(denied=False, held=False):
    with server(approved=True) as call:
        call('branch_prepare', denied=True, **args)
        call('goal_select', alternative='local', reason='Use approved local ref')
        for key in ['foundation','base']:
            result = call('goal_step', step_id=key)
            if held:
                assert result['mission']['state'] == 'HELD'
                call('goal_step', step_id='prepare', denied=True)
                return
            assert result['mission']['steps'][key]['status'] == 'PASS'
        result = call('goal_step', step_id='prepare', denied=denied)
        if not denied:
            snapshot = call('goal_release')
            evidence = snapshot['status']['release_evidence']
            disposition = snapshot['tree']['milestones'][0]['disposition']
            build = result['observation']['build']
            assert build['commit'] == result['observation']['goal_commit']
            if result['observation']['created']:
                assert build['development_version'] == '1.0.0.1.dev0'
                assert evidence['blockers'] and disposition == 'PENDING_OR_HELD'
            else:
                assert build['development_version'] == '1.0.0.1.dev2'
                assert disposition == 'REVIEW_REQUIRED' and evidence['changed_paths'] == ['VERSION', 'work']
                assert snapshot['status']['requirements']['review']['state'] == 'REVIEW_REQUIRED'
                assert evidence['branch']['goal_commit'] == git('rev-parse', 'HEAD')
                (root.parent/'snapshot.json').write_text(json.dumps(snapshot))
                source.write_text('stale')
                stale = call('goal_release')
                assert stale['tree']['milestones'][0]['disposition'] == 'PENDING_OR_HELD'
                assert 'foundation/replay' in stale['status']['release_evidence']['blockers']
                source.write_text('original')
            return result['observation']


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory) / 'consumer'
    root.mkdir()
    manifest = root / 'project.toml'
    contract = root.parent / 'approved.json'
    manifest.write_text("""[project]
name = "Example"
version_file = "VERSION"
changelog_file = "CHANGELOG.md"
development_base = "1.0.0"
[roles.writer]
prepare_branches = true
release_versions = true
artifacts = ["source", "receipts", "work", "version"]
goals = ["foundation", "base", "Ship"]
[roles.reader]
goals = ["foundation", "base", "Ship"]
[artifacts.version]
file = "VERSION"
[artifacts.work]
file = "work"
[artifacts.source]
file = "source.txt"
[artifacts.receipts]
file = "receipts.json"
[goals.foundation]
description = "Prerequisite"
status = "CLOSED"
loom_checks = {replay = "receipts"}
[goals.base]
requires = ["foundation"]
status = "CLOSED"
description = "Foundation"
[goals.Ship]
branch_version = "1.0.0.1"
description = "Deliver"
requires = ["base"]
""")
    (root/'VERSION').write_text('1.0.0\n')
    old_log = '# [1.0.0] — Parent\n'
    (root/'CHANGELOG.md').write_text(old_log)
    source = root / 'source.txt'
    source.write_text('original')
    sha = lambda data: hashlib.sha256(data).hexdigest()
    (root / 'receipts.json').write_text(json.dumps([dict(id='replay', goals=['foundation'],
        inputs={'source.txt': sha(source.read_bytes())}, verification_log='fixture',
        log_sha256=sha(b'fixture'))]))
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
    step = dict(id='prepare', tool='branch_prepare', arguments=args, after=['base'],
                checks=['ref'], purpose='Prepare branch')
    gates = [dict(id=k, tool='commitment_context', arguments=dict(commitment_id=k,mode='acceptance'),
                  after=deps, checks=[k], purpose='Check prerequisite')
             for k,deps in [('foundation',[]),('base',['foundation'])]]
    checks = [dict(id=s['id'], description='Recorded closure', mode='check', tool=s['tool'],
                   predicate=dict(path='/status', op='eq', value='CLOSED')) for s in gates]
    plan = dict(id='local', description='Local branch', tradeoffs='No checkout', steps=gates+[step])
    check = dict(id='ref', description='Exact branch', mode='check', tool='branch_prepare',
                 predicate=dict(path='/goal_branch', op='eq', value='goal/Ship'))
    review = dict(id='review', description='Review work', mode='operator_review')
    proposal = dict(goal='Ship', role='writer', max_actions=3,
        max_elapsed_s=60, constraints=['Local only'], alternatives=[plan],
        requirements=checks+[check, review], no_alternative_reason='Only approved base')
    with server() as call:
        call('goal_preview', denied=True, contract=proposal)
        milestone = dict(minor=1, title='First', requirements=['foundation','base','ref','review'])
        proposal['release'] = dict(base_version='1.0.0.0', major=0, goal='Ship', milestones=[milestone])
        gates[0]['arguments']['mode'] = 'context'
        call('goal_preview', denied=True, contract=proposal)
        gates[0]['arguments']['mode'] = 'acceptance'
        milestone['minor'] = 2
        call('goal_preview', denied=True, contract=proposal)
        milestone['minor'] = 1
        assert call('goal_preview', contract=proposal)['comparison']['release_tree']['milestones'][0]['version']=='1.0.0.1'
    contract.write_text(json.dumps(proposal))
    source.write_text('stale')
    execute(held=True)
    source.write_text('original')
    original = manifest.read_text()
    manifest.write_text(original.replace('CLOSED','PARTIAL',1))
    execute(held=True)
    manifest.write_text(original)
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
    (root / 'work').write_text('candidate')
    (root/'VERSION').write_text('1.0.0.1.dev0\n')
    git('add','work','VERSION')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'work')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '--allow-empty', '-qm', 'second')
    resumed = execute()
    assert not resumed['created'] and resumed['goal_commit'] == git('rev-parse', 'HEAD') != base
    snapshot_file = root.parent/'snapshot.json'
    snapshot = json.loads(snapshot_file.read_text())
    reasons = root.parent/'reasons.json'
    review_cmd = [sys.executable, '-m', 'goaltree_mcp.review', manifest, contract, snapshot_file, reasons]
    reasons.write_text('{"work":"Candidate change"}')
    assert subprocess.run(review_cmd, capture_output=True).returncode != 0
    reasons.write_text('{"work":"Candidate change","VERSION":"Development identity"}')
    subprocess.check_output(review_cmd)
    assert subprocess.run(review_cmd+['--approve-review','incorrect'],capture_output=True).returncode != 0
    assert (root/'VERSION').read_text().strip() == '1.0.0.1.dev0'
    # Optional retention uses the existing reviewed snapshot; no provider call,
    # no project mutation during preview, and no acceptance of mismatched bytes.
    staging = root.parent / 'staging'
    staging.mkdir()
    artifact = staging / 'model.onnx'
    artifact.write_bytes(b'candidate artifact')
    retention_plan = root.parent / 'retention-plan.json'
    retention_plan.write_text(json.dumps(dict(
        schema='goaltree-retention-plan/1',
        destination=dict(kind='huggingface-model', repository='example/model', tag='v1.0.0.1'),
        source_model=dict(repository='example/base', revision='1'*40),
        artifacts=[dict(path='model.onnx', size_bytes=artifact.stat().st_size,
                        sha256=sha(artifact.read_bytes()))])))
    retained_cmd = review_cmd + ['--retention-plan', str(retention_plan), '--artifact-root', str(staging)]
    preview = json.loads(subprocess.check_output(retained_cmd))
    assert preview['local_review'] == 'PREVIEW_ONLY'
    assert preview['retention']['candidate_commit'] == resumed['goal_commit']
    assert preview['retention']['snapshot_sha256'] == snapshot['snapshot_sha256']
    artifact.write_bytes(b'tampered artifact!')
    assert subprocess.run(retained_cmd+['--approve-review',snapshot['snapshot_sha256']],capture_output=True).returncode != 0
    assert (root/'VERSION').read_text().strip() == '1.0.0.1.dev0'
    artifact.write_bytes(b'candidate artifact')
    approved = json.loads(subprocess.check_output(retained_cmd+['--approve-review',snapshot['snapshot_sha256']]))
    assert approved['local_review'] == 'LOCAL_REVIEW_RECORDED'
    assert approved['retention'] == preview['retention']
    assert approved['retention']['status'] == 'PREPARED_ONLY'
    saved = root.parent/'retention-receipt.json'
    saved.write_text(json.dumps(approved))
    downloaded = root.parent/'downloaded'
    downloaded.mkdir()
    (downloaded/'model.onnx').write_bytes(artifact.read_bytes())
    checked = json.loads(subprocess.check_output([sys.executable, '-m', 'goaltree_mcp.retention',
        str(saved), str(downloaded), '--receipt-sha256', approved['retention']['receipt_sha256'],
        '--revision', '4'*40]))
    assert checked['status'] == 'MATCHED_LOCAL_COPY' and not checked['remote_verified']
    assert (root/'VERSION').read_text().strip() == '1.0.0.1'
    log = (root/'CHANGELOG.md').read_text()
    assert log.startswith('# [1.0.0.1]') and log.endswith(old_log)
    print(receipt['base_commit'], resumed['goal_commit'], snapshot['tree']['milestones'][0], log.splitlines()[0])

    # A phone or new host may have only origin tracking refs for dependencies.
    for selected in ['main','goal/Ship']:
        clone = Path(directory)/selected.replace('/','-')
        subprocess.check_call(['git','clone','-q','--no-hardlinks','-b',selected,str(root),str(clone)])
        manifest = clone/'project.toml'
        with server() as call:
            state = call('commitment_context', commitment_id='Ship')['git']
            assert state['dependency_refs'] == {'base':'refs/remotes/origin/goal/base'}
            assert state['dependencies'] == {'base':base}
            assert state['goal_commit'] == resumed['goal_commit']
            assert state['worktree'] != args['worktree']
        args['worktree'] = state['worktree']
        contract.write_text(json.dumps(proposal))
        with server(approved=True) as call:
            call('goal_select', alternative='local', reason='Check fetched goal')
            for node in ['foundation','base']:
                call('goal_step', step_id=node)
            result = call('goal_step', step_id='prepare', denied=selected=='main')
            if selected=='main':
                assert not subprocess.check_output(['git','branch','--list','goal/Ship'],cwd=clone)
            else:
                assert not result['observation']['created']
                assert result['observation']['base_ref']=='refs/remotes/origin/main'
                assert call('goal_release')['tree']['milestones'][0]['disposition']=='REVIEW_REQUIRED'

# A fresh consumer can pin a fork in its manifest and share the same base
# across two branches. The MCP reads current tips even within one session.
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    manifest = root / 'project.toml'
    git('init', '-q', '-b', 'main')
    def commit(message):
        git('-c','user.name=Test','-c','user.email=test@example.org','commit','--allow-empty','-qm',message)
    commit('origin')
    origin = git('rev-parse','HEAD')
    manifest.write_text(f"""[project]
name = "Fork"
version = "1.0.0"
[roles.writer]
goals = ["one", "two"]
[goals.one]
description = "First"
branch_version = "1.0.1.0"
branch_base_commit = "{origin}"
[goals.two]
description = "Second"
branch_version = "1.0.2.0"
branch_base_commit = "{origin}"
""")
    git('branch','goal/two')
    git('switch','-qc','goal/one')
    with server() as call:
        assert call('project_state')['version'] == '1.0.1.0.dev0'
        for n in (1,2):
            commit('change')
            state = call('project_state')
            assert state['version'] == f'1.0.1.0.dev{n}'
            assert state['build']['commit'] == git('rev-parse','HEAD')
        git('switch','-q','goal/two')
        assert call('project_state')['version'] == '1.0.2.0.dev0'
        commit('other')
        assert call('project_state')['version'] == '1.0.2.0.dev1'
        assert call('commitment_context',commitment_id='one')['git']['build']['commit_count'] == 2
