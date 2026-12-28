"""Stdio integration test. Supply a trusted installed local observer name."""
import hashlib
import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def server(root, provider, contract=None, role='writer', resume=None):
    cmd = [sys.executable,'-m','goaltree_mcp','--project',root/'project.toml','--role',role]
    if provider:
        cmd += ['--observer', provider]
    if resume:
        cmd += ['--resume-from', *resume]
    if contract:
        cmd += ['--goal-file', contract]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
        def rpc(method, **params):
            print(json.dumps(dict(jsonrpc='2.0',id=1,method=method,params=params)),
                  file=proc.stdin,flush=True)
            return json.loads(proc.stdout.readline())

        def call(name, denied=False, **arguments):
            reply = rpc('tools/call',name=name,arguments=arguments)
            if denied:
                assert 'error' in reply or reply['result'].get('isError'), reply
                return
            assert 'result' in reply and not reply['result'].get('isError'), reply
            return json.loads(reply['result']['content'][0]['text'])

        assert 'result' in rpc('initialize',protocolVersion='2025-06-18')
        print('{"jsonrpc":"2.0","method":"notifications/initialized"}',file=proc.stdin,flush=True)
        yield call


def proposal(row, role, base_branch, observation):
    key = row['commitment_id']
    git, gates = row['git'], row['gates']
    requirements, steps = [], []

    def step(name, tool, args, path, expected):
        requirements.append(dict(id=name,description=name,mode='check',tool=tool,
                                 predicate=dict(path=path,op='eq',value=expected)))
        steps.append(dict(id=name,purpose=name,tool=tool,arguments=args,
                          after=[steps[-1]['id']] if steps else [],checks=[name]))

    for parent in gates['order']:
        step(parent,'commitment_context',dict(commitment_id=parent,mode='acceptance'),'/status','CLOSED')
    step('scan','workspace_observe',dict(commitment_id=key),'/observation_sha256',observation['observation_sha256'])
    step('bind','branch_prepare',dict(commitment_id=key,worktree=git['worktree'],
         base_branch=base_branch,base_commit=gates['candidate']['base_commit'],
         dependencies=git['dependencies']),'/goal_commit',git['goal_commit'])
    requirements.append(dict(id='review',description='Inspect actual changes independently',mode='operator_review'))
    major, minor = map(int,gates['planned']['next_milestone'].split('.')[-2:])
    release = dict(base_version=gates['release_base'],major=major,goal=key,
                   milestones=[dict(minor=minor,title='Local evidence',requirements=[r['id'] for r in requirements])])
    plan = dict(id='local',description='Inspect existing branch',tradeoffs='No remote calls',steps=steps)
    return dict(goal=key,role=role,release=release,max_actions=len(steps),max_elapsed_s=180,
                requirements=requirements,constraints=['Local integration test only. No approval.'],
                alternatives=[plan],no_alternative_reason='One pinned branch')


def run(root, provider):
    def git(*args):
        return subprocess.check_output(['git','-c','user.name=Test','-c','user.email=test@example.org',
                                        *args],cwd=root,text=True).strip()
    def commit(message):
        git('add','.')
        git('commit','-qm',message)
        return git('rev-parse','HEAD')

    git('init','-q','-b','main')
    manifest = root/'project.toml'
    version = root/'VERSION'
    source = root/'package.json'
    (root/'CHANGELOG.md').write_text('# [1.0.0] — Parent\n')
    version.write_text('1.0.0\n')
    origin = commit('published parent')
    git('switch','-qc','goal/base')
    manifest.write_text(f"""[project]
name = "Fixture"
version_file = "VERSION"
changelog_file = "CHANGELOG.md"
development_base = "1.0.0"
[goals.base]
description = "Prior work"
branch_version = "1.0.1.0"
branch_base_commit = "{origin}"
status = "CLOSED"
""")
    version.write_text('1.0.1.0.dev1\n')
    parent = commit('accepted predecessor')
    git('switch','-qc','goal/check')
    version.write_text('1.0.2.0.dev1\n')
    source.write_text('{"sample":true}')
    sha = lambda data: hashlib.sha256(data).hexdigest()
    loom = root/'loom.json'
    loom.write_text(json.dumps([dict(id='local',goals=['check'],inputs={'package.json':sha(source.read_bytes())},
                                     verification_log='fixture',log_sha256=sha(b'fixture'))]))
    manifest.write_text(manifest.read_text()+f"""[roles.writer]
observe_workspace = true
release_versions = true
prepare_branches = true
goals = ["base","check"]
artifacts = ["src","loom","manifest","version"]
[roles.reader]
goals = ["base"]
[artifacts.src]
file = "package.json"
[artifacts.loom]
file = "loom.json"
[artifacts.manifest]
file = "project.toml"
[artifacts.version]
file = "VERSION"
[goals.check]
description = "Observe"
requires = ["base"]
release_predecessor = "base"
release_base_commit = "{parent}"
branch_base_commit = "{parent}"
branch_version = "1.0.2.0"
release_major = 2
loom_checks = {{local = "loom"}}
observe_artifacts = ["src"]
""")
    tip = commit('candidate')
    args = dict(commitment_id='check')
    for name,role in [(None,'writer'),(provider,'reader')]:
        with server(root,name,role=role) as call:
            call('workspace_observe',denied=True,**args)
    with server(root,provider) as call:
        call('workspace_observe',denied=True,root='..',**args)
        row = call('commitment_context',**args)
        assert row['gates']['local_checks']['check']['local']=='HASHES_MATCH'
        obs = call('workspace_observe',**args)
        assert obs['dry_run'] and obs['source_hashes']=={'package.json':sha(source.read_bytes())}
        assert call('workspace_observe',suggestion='Check metadata',**args)['suggestion_hash']
        plan = proposal(row,'writer','goal/base',obs)
        plan['release']['base_version']='1.0.0.0'
        call('goal_preview',denied=True,contract=plan)
        plan['release']['base_version']='1.0.1.0'
        call('goal_preview',contract=plan)
    contract = root.parent/'test.json'
    contract.write_text(json.dumps(plan))
    with server(root,provider,contract) as call:
        call('goal_select',alternative='local',reason='Check offline gate')
        for key in ['base','scan','bind']:
            call('goal_step',step_id=key)
        snap = call('goal_release')
        assert snap['tree']['milestones'][0]['disposition']=='REVIEW_REQUIRED'
        evidence = snap['status']['release_evidence']
        assert evidence['workspace']==obs and evidence['branch']['goal_commit']==tip
        assert evidence['branch']['predecessor']['commit']==parent
        original = source.read_bytes()
        source.write_text('{}')
        assert call('workspace_observe',**args)['workspace_hash']!=obs['workspace_hash']
        assert call('goal_status')['state']=='HELD'
        stale = call('goal_release')['status']
        assert stale['state']=='HELD'
        assert 'check/local' in stale['release_evidence']['blockers']
        assert any('Workspace evidence stale' in b for b in stale['release_evidence']['blockers'])
        source.write_bytes(original)
        assert call('goal_status')['state']=='HELD'
    assert not git('status','--porcelain')
    print('Verified',tip,obs['workspace_hash'],'REVIEW_REQUIRED -> HELD')
    return snap


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        workspace = Path(folder)/'workspace'
        workspace.mkdir()
        run(workspace,sys.argv[1])
