"""Exercise goal-scoped RGANO on the real stdio transport."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def session(manifest, role, queries, contract=None):
    cmd = [sys.executable, '-m', 'goaltree_mcp', '--project', manifest, '--role', role]
    if contract:
        cmd.extend(['--goal-file', contract])
    messages = [dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                dict(method='notifications/initialized')]
    for i, (tool, arguments) in enumerate(queries, 2):
        messages.append(dict(id=i, method='tools/call', params=dict(name=tool, arguments=arguments)))
    data = ''.join(json.dumps(dict(jsonrpc='2.0', **m))+'\n' for m in messages)
    output = subprocess.check_output(cmd, input=data, text=True)
    answers = []
    for line in output.splitlines()[1:]:
        reply = json.loads(line)
        assert 'result' in reply and not reply['result'].get('isError'), reply
        answers.append(json.loads(reply['result']['content'][0]['text']))
    assert len(answers) == len(queries)
    return answers


def proposal(goal, role):
    step = dict(id='check', tool='project_state', arguments={}, after=[], checks=['baseline'],
                purpose='Inspect the baseline without reading source explicitly')
    route = dict(id='inspect', description='Inspect state', tradeoffs='Read only', steps=[step])
    check = dict(id='baseline', description='Version present', mode='check', tool='project_state',
                 predicate=dict(path='/version', op='exists'))
    return dict(goal=goal, role=role, requirements=[check], constraints=['Read only'],
                max_actions=1, max_elapsed_s=60, alternatives=[route], no_alternative_reason='One read')


if __name__ == '__main__':
    preview, = session('project.toml', 'maintainer',
                       [('goal_preview', dict(contract=proposal('terrain','maintainer')))])
    context = preview['comparison']['terrain']
    route = context['routes'][0]
    assert {'core','rgano','graph','project'} <= set(route['mapped_sources']), route
    assert 'versioning' in route['dependency_context']
    assert preview['authorization'] == 'PROPOSAL_ONLY'
    assert preview['comparison']['alternatives'][0]['actions'] == 1
    print('terrain',route['mapped_sources'],route['dependency_context'])
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        manifest = root/'project.toml'
        manifest.write_text("""[project]
name = "Consumer"
version = "1.0.0"
[roles.writer]
goals = ["build"]
artifacts = ["entry", "lib"]
[roles.reader]
artifacts = ["lib"]
[artifacts.entry]
file = "entry.py"
[artifacts.lib]
file = "lib.py"
[goals.build]
description = "Build the project"
artifacts = ["entry"]
""")
        (root/'entry.py').write_text('import lib\n')
        (root/'lib.py').write_text('import entry\n')
        contract = root/'contract.json'
        contract.write_text(json.dumps(proposal('build','writer')))
        before,status = session(manifest,'writer',[('goal_compare',{}),('goal_status',{})],contract)
        assert status['state'] == 'UNSELECTED' and status['remaining_actions'] == 1
        assert before['terrain']['routes'][0]['dependency_context'] == ['lib']
        (root/'lib.py').write_text('def broken(\n')
        after, = session(manifest,'writer',[('goal_compare',{})],contract)
        assert before['terrain']['terrain_sha256'] != after['terrain']['terrain_sha256']
        assert after['terrain']['terrain_sha256'] == after['terrain']['clusters']['terrain_sha256']
        assert after['terrain']['routes'][0]['syntax_errors'] == ['lib']
        hidden, = session(manifest,'reader',[('goal_preview',dict(contract=proposal('build','reader')))])
        assert not hidden['comparison']['terrain']['routes'][0]['mapped_sources']
