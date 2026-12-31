"""Run with python tests/test_resume.py from the repository root."""
import json
import subprocess
import tempfile
from pathlib import Path

from test_observer import run, server


def git(root, *args):
    return subprocess.check_output(['git','-c','user.name=Test','-c','user.email=test@example.org',
                                    *args],cwd=root,text=True).strip()


def verify(tmp):
    source = tmp/'source'
    source.mkdir()
    snap = run(source, 'goaltree')
    private = tmp/'private'
    private.mkdir()
    git(private,'init','-q','-b','main')
    evidence = private/'snapshot.json'
    evidence.write_text(json.dumps(snap))
    git(private,'add',evidence.name)
    git(private,'commit','-qm','Pin checkpoint')
    pin = [private, git(private,'rev-parse','HEAD'), evidence.name, snap['snapshot_sha256']]
    evidence.write_text('{}')  # A mutable file cannot replace the reviewed Git object.
    for name in ('one','two'):
        git(tmp,'clone','--quiet','--no-local',str(source),name)
        root = tmp/name
        refs = git(root,'show-ref')
        with server(root,'goaltree',resume=pin) as call:
            result = call('goal_resume_preview')
            assert result['state']=='PREVIEW_ONLY' and result['authorization']=='NONE', result
            assert result['last_evidenced']['id']=='bind'
            call('goal_step',denied=True,step_id='bind')
            call('goal_resume_preview',denied=True,path='untrusted.json')
            path = root/'package.json'
            original = path.read_bytes()
            path.write_text('{}')
            held = call('goal_resume_preview')
            assert held['state']=='HELD' and held['local_checks']['check']['local']=='RECHECK_REQUIRED'
            path.write_bytes(original)
        assert git(root,'show-ref')==refs and not git(root,'status','--porcelain')
    with server(root,'goaltree',resume=pin[:-1]+['0'*64]) as call:
        held = call('goal_resume_preview')
        assert held['state']=='HELD' and 'goal' not in held
    git(source,'commit','--allow-empty','-qm','New source tip')
    git(root,'fetch','-q','origin')
    with server(root,'goaltree',resume=pin) as call:
        held = call('goal_resume_preview')
        assert held['state']=='HELD' and held['freshness']['state']=='STALE'
    print('Two previews, stale tip, changed Loom inputs and wrong evidence pin verified.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder))
