"""P-1 regression: complete explicit source accounting, with optional limits."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from goaltree_mcp.access import source_limits
from goaltree_mcp.project import ProjectContext


class SourceLimits(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = self.root / 'project.toml'
        self.ids = [f'file{i:02d}' for i in range(60)]
        self.hashes = {}
        for i, key in enumerate(self.ids):
            raw = (f'x{i} = {i}\n' + '# ' + ('a' * 36000) + '\n').encode()
            name = f'{key}.py'
            (self.root / name).write_bytes(raw)
            self.hashes[name] = hashlib.sha256(raw).hexdigest()
        (self.root / 'notes.md').write_text('not compile input')
        self.hashes['notes.md'] = hashlib.sha256(b'not compile input').hexdigest()
        self.write_manifest()

    def write_manifest(self, limits='', include_hidden=False):
        refs = self.ids + ['notes']
        if include_hidden:
            refs += ['hidden']
        text = '[project]\nname="scope regression"\nversion="1.0.0"\n'
        if limits:
            text += '[source_limits]\n' + limits + '\n'
        text += '[roles.writer]\nobserve_workspace=true\ngoals=["all"]\nartifacts=' + json.dumps(self.ids+['notes']) + '\n'
        for k in self.ids:
            text += f'[artifacts.{k}]\nfile="{k}.py"\n'
        text += '[artifacts.notes]\nfile="notes.md"\n[artifacts.hidden]\nfile="hidden.py"\n'
        text += '[goals.all]\ndescription="All sources"\nartifacts='+json.dumps(refs)+'\nobserve_artifacts='+json.dumps(self.ids+['notes'])+'\n'
        self.manifest.write_text(text)

    def rpc(self, calls):
        req = [dict(id=1,method='initialize',params={'protocolVersion':'2025-06-18'}),dict(method='notifications/initialized')]
        req += [dict(id=i,method='tools/call',params={'name':name,'arguments':args}) for i,(name,args) in enumerate(calls,2)]
        proc = subprocess.run([sys.executable,'-m','goaltree_mcp','--project',str(self.manifest),'--role','writer','--observer','goaltree'],
                              input=''.join(json.dumps(dict(jsonrpc='2.0',**x))+'\n' for x in req),
                              capture_output=True,text=True,timeout=120)
        self.assertEqual(proc.returncode,0,proc.stderr)
        replies = [json.loads(x) for x in proc.stdout.splitlines()][1:]
        self.assertEqual(len(replies),len(calls))
        return replies

    def test_full_scope_over_both_old_limits(self):
        self.assertGreater(sum(p.stat().st_size for p in self.root.glob('*.py')),2*1024*1024)
        road, obs = self.rpc([('roadmap_start',{}),('workspace_observe',{'commitment_id':'all'})])
        for item in (road,obs):
            self.assertFalse(item['result'].get('isError'),item)
        roadmap=json.loads(road['result']['content'][0]['text'])
        observation=json.loads(obs['result']['content'][0]['text'])
        self.assertEqual(set(roadmap['terrain']['dependencies']),set(self.ids))
        self.assertIsNone(roadmap['project']['source_limits']['max_files'])
        self.assertIsNone(roadmap['project']['source_limits']['max_total_bytes'])
        self.assertEqual(roadmap['goals'][0]['declared_artifacts'],self.ids+['notes'])
        self.assertEqual(roadmap['goals'][0]['source_artifacts'],self.ids)
        self.assertEqual(roadmap['goals'][0]['context_artifacts'],['notes'])
        self.assertEqual(observation['source_hashes'],self.hashes)

    def test_explicit_count_limit(self):
        self.write_manifest('max_files=48')
        with self.assertRaisesRegex(ValueError,'operator-configured max_files'):
            ProjectContext(self.manifest,'writer')

    def test_explicit_total_limit(self):
        self.write_manifest('max_total_bytes=2097152')
        c=ProjectContext(self.manifest,'writer')
        with self.assertRaisesRegex(ValueError,'operator-configured max_total_bytes'):
            c.terrain.scan()

    def test_explicit_per_file_limit(self):
        self.write_manifest('max_file_bytes=32')
        c=ProjectContext(self.manifest,'writer')
        with self.assertRaisesRegex(ValueError,'File exceeds read budget'):
            c.terrain.scan()

    def test_never_expands_role(self):
        self.write_manifest(include_hidden=True)
        with self.assertRaisesRegex(ValueError,'Goal artifact outside role'):
            ProjectContext(self.manifest,'writer')

    def test_invalid_limits_fail(self):
        for config in ({'max_files':0},{'max_total_bytes':-1},{'max_files':True},
                       {'max_files':'unlimited'},{'invalid':10}):
            with self.subTest(config=config),self.assertRaises(ValueError):
                source_limits(config)


if __name__ == '__main__':
    unittest.main()
