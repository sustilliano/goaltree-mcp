"""Run the Action client against a fork-specific manifest and real MCP stdio."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

client = Path(__file__).resolve().parents[1]/'scripts/observe.py'

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    manifest = root/'custom.toml'
    manifest.write_text("""[project]
name = "Fork"
version = "1.0.0"
[roles.audit]
goals = ["local"]
observe_workspace = true
artifacts = ["demo"]
[roles.reader]
goals = ["local"]
artifacts = ["demo"]
[artifacts.demo]
file = "demo.txt"
[goals.local]
description = "My own config"
observe_artifacts = ["demo"]
""")
    (root/'goaltree_mcp.py').write_text('raise RuntimeError("consumer code loaded")')
    source = root/'demo.txt'
    source.write_text('test data not for logs')
    def run(ok=True, **overrides):
        output = root/'output'
        summary = root/'summary'
        output.write_text('')
        summary.write_text('')
        env = dict(os.environ, GITHUB_WORKSPACE=temp, GITHUB_OUTPUT=str(output),
                   GITHUB_STEP_SUMMARY=str(summary), OBSERVER_MANIFEST='custom.toml',
                   OBSERVER_ROLE='audit', OBSERVER_GOAL='local', OBSERVER_EXPECTED='')
        env.update(overrides)
        proc = subprocess.run([sys.executable,'-I','-B',client],cwd=root,env=env,
                              text=True,capture_output=True,timeout=30)
        assert (proc.returncode == 0) == ok, proc.stderr
        public = proc.stdout+proc.stderr+output.read_text()+summary.read_text()
        assert 'demo.txt' not in public and 'test data' not in public
        return dict(line.split('=',1) for line in output.read_text().splitlines())

    first = run()
    expected = hashlib.sha256(json.dumps({'demo.txt':hashlib.sha256(source.read_bytes()).hexdigest()},
                                         separators=(',',':')).encode()).hexdigest()
    assert first['workspace-hash']==expected and first['files-scanned']=='1'
    assert run(OBSERVER_EXPECTED=expected)==first
    run(False,OBSERVER_ROLE='reader')
    run(False,OBSERVER_GOAL='unknown')
    run(False,OBSERVER_MANIFEST='../custom.toml')
    run(False,OBSERVER_MANIFEST=str(manifest))
    source.write_text('changed')
    assert run(False,OBSERVER_EXPECTED=expected)['workspace-hash']!=expected
    source.rename(root/'hidden.txt')
    source.symlink_to(root/'hidden.txt')
    run(False)
    print('Custom configuration, hash matching, source changes and scope checks passed.')
