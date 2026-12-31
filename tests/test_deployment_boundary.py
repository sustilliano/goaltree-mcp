"""Run the actual Action process; no live credentials or network."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1]/'scripts/observe.py'
spec = importlib.util.spec_from_file_location('action_observe', CLIENT)
action = importlib.util.module_from_spec(spec)
spec.loader.exec_module(action)
MANIFEST = '''[project]
name = "CI fixture"
version = "1.0.0"
[roles.audit]
goals = ["safe"]
observe_workspace = true
artifacts = ["public"]
[roles.branch]
goals = ["safe"]
observe_workspace = true
prepare_branches = true
artifacts = ["public"]
[roles.release]
goals = ["safe"]
observe_workspace = true
release_versions = true
artifacts = ["public"]
[artifacts.public]
file = "public.txt"
[artifacts.private]
file = "private.txt"
[goals.safe]
description = "Synthetic fixtures"
observe_artifacts = ["public"]
'''


class DeploymentBoundary(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        (self.root/'project.toml').write_text(MANIFEST)
        (self.root/'public.txt').write_text('synthetic allowed')
        (self.root/'private.txt').write_text('synthetic denied')
        self.srv = [sys.executable, '-I', '-B', str(CLIENT), '--serve',
                    '--project', str(self.root/'project.toml'),
                    '--workspace-root', str(self.root), '--role']

    def session(self, role='audit', queries=(), extra=()):
        requests = [dict(id=1,method='initialize',params=dict(protocolVersion='2025-06-18',
            capabilities={},clientInfo=dict(name='fixture',version='1'))),
            dict(method='notifications/initialized')]
        for i, (name, arguments) in enumerate(queries,2):
            requests.append(dict(id=i,method='tools/call',params=dict(name=name,arguments=arguments)))
        data = ''.join(json.dumps(dict(jsonrpc='2.0',**r))+'\n' for r in requests)
        return subprocess.run([*self.srv,role,*extra],input=data,text=True,
                              capture_output=True,timeout=30)

    def run_action(self, role='audit', **overrides):
        output, summary = self.root/'out', self.root/'summary'
        output.write_text('')
        summary.write_text('')
        env = dict(os.environ,GITHUB_WORKSPACE=str(self.root),GITHUB_OUTPUT=str(output),
                   GITHUB_STEP_SUMMARY=str(summary),OBSERVER_MANIFEST='project.toml',
                   OBSERVER_ROLE=role,OBSERVER_GOAL='safe',OBSERVER_SHA='',OBSERVER_EXPECTED='')
        env.update(overrides)
        proc = subprocess.run([sys.executable,'-I','-B',str(CLIENT)],env=env,
                       cwd=self.root,text=True,capture_output=True,timeout=30)
        self.assertNotIn('synthetic denied',proc.stdout+proc.stderr+output.read_text()+summary.read_text())
        return proc,dict(line.split('=',1) for line in output.read_text().splitlines()),summary.read_text()

    def test_real_action_emits_reproducible_boundary_and_observation(self):
        r,out,summary = self.run_action()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertRegex(out['deployment-boundary-sha256'],r'^[0-9a-f]{64}$')
        self.assertIn('seven forbidden operations denied',summary)
        self.assertEqual(out,self.run_action()[1])
        (self.root/'public.txt').write_text('new synthetic sample')
        changed = self.run_action()[1]
        self.assertNotEqual(out['observation-hash'],changed['observation-hash'])
        self.assertNotEqual(out['deployment-boundary-sha256'],changed['deployment-boundary-sha256'])

    def test_checkout_receipt_binds_deployment_evidence(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.root), *args],text=True).strip()
        git('init','-q')
        git('add','project.toml','public.txt','private.txt')
        git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
            'commit','-qm','Synthetic deployment fixture')
        head = git('rev-parse','HEAD')
        with tempfile.TemporaryDirectory() as out_dir:
            out, summary = Path(out_dir)/'out',Path(out_dir)/'summary'
            env = dict(os.environ,GITHUB_WORKSPACE=str(self.root),GITHUB_OUTPUT=str(out),
                       GITHUB_STEP_SUMMARY=str(summary),OBSERVER_MANIFEST='project.toml',
                       OBSERVER_ROLE='audit',OBSERVER_GOAL='safe',OBSERVER_SHA=head,OBSERVER_EXPECTED='',
                       GITHUB_REPOSITORY='fixture/fixture',GITHUB_REF='refs/heads/fixture')
            proc = subprocess.run([sys.executable,'-I','-B',str(CLIENT)],env=env,
                                  text=True,capture_output=True,timeout=30)
            self.assertEqual(proc.returncode,0,proc.stderr)
            values = dict(line.split('=',1) for line in out.read_text().splitlines())
            self.assertEqual(values['observed-sha'],head)
            binding = dict(repository='fixture/fixture',ref='refs/heads/fixture',
                           commit=head,goal='safe',observation=values['observation-hash'],
                           boundary=values['deployment-boundary-sha256'])
            self.assertEqual(values['receipt-sha256'],hashlib.sha256(
                json.dumps(binding,sort_keys=True,separators=(',',':')).encode()).hexdigest())
            self.assertEqual(git('status','--porcelain'),'')
            self.assertEqual(git('rev-parse','HEAD'),head)

    def test_privileged_roles_refused_no_receipt(self):
        for role in ('branch','release'):
            with self.subTest(role=role):
                proc, out, summary = self.run_action(role)
                self.assertNotEqual(proc.returncode,0)
                self.assertEqual(out,{})
                self.assertEqual(summary,'')
                self.assertNotEqual(self.session(role).returncode,0)

    def test_direct_private_artifact_and_ungranted_tools(self):
        probes = [('artifact_read',{'artifact':'private'}),
                  ('artifact_read',{'artifact':'public'})] + [(name,{}) for name in action.UNGRANTED]
        proc = self.session(queries=probes)
        self.assertEqual(proc.returncode,0,proc.stderr)
        rows = {x['id']:x for x in map(json.loads,proc.stdout.splitlines())}
        self.assertTrue(rows[2]['result']['isError'])
        self.assertNotIn('synthetic denied',proc.stdout)
        self.assertEqual(rows[3]['result']['structuredContent']['sha256'],
                         hashlib.sha256(b'synthetic allowed').hexdigest())
        for i in range(4,4+len(action.UNGRANTED)):
            self.assertEqual(rows[i]['error']['message'],'Unknown or ungranted tool')

    def test_operator_override_and_provider_not_ci_options(self):
        for args in (('--allow-filesystem-root',),('--observer','github'),
                     ('--goal-file','not-a-contract'),('--resume-from','fake')):
            with self.subTest(args=args):
                p = self.session(extra=args)
                self.assertNotEqual(p.returncode,0)
                self.assertFalse(p.stdout)

    def test_child_environment_does_not_inherit_service_tokens(self):
        with patch.dict(os.environ, {'GITHUB_TOKEN':'synthetic secret','OPENAI_API_KEY':'synthetic key',
                     'PYTHONPATH':'synthetic module','OBSERVER_ROLE':'branch','GH_TOKEN':'sentinel'}):
            env = action.child_environment()
            for key in ('GITHUB_TOKEN','OPENAI_API_KEY','PYTHONPATH','OBSERVER_ROLE','GH_TOKEN'):
                self.assertNotIn(key,env)
        self.assertEqual(env['GIT_TERMINAL_PROMPT'],'0')

    def test_boundary_verifier_fails_if_denial_missing_or_catalog_expands(self):
        tool_rows = [{'name':t} for t in action.CI_TOOLS]
        role = dict(role='audit',tools=list(action.CI_TOOLS),goal_mode=False,
                    file_access=dict(backend='posix-no-follow',filesystem_root_override=False))
        rows = {4:{'result':{'tools':tool_rows}},5:{'result':{'contents':[{'text':json.dumps(role)}]}}}
        for i in range(6,6+len(action.UNGRANTED)):
            rows[i] = {'error':{'code':-32602,'message':'Unknown or ungranted tool'}}
        first = 6+len(action.UNGRANTED)
        rows[first] = {'result':{'isError':True,'content':[{'type':'text','text':'Artifact outside role or unknown'}]}}
        rows[first+1] = {'result':{'isError':True}}
        receipt = {'observation_sha256':'0'*64}
        self.assertRegex(action.verify_boundary(rows,'audit',receipt),r'^[0-9a-f]{64}$')
        rows[6] = {'result':{'structuredContent':{'unexpected':'accepted'}}}
        with self.assertRaisesRegex(ValueError,'not denied'):
            action.verify_boundary(rows,'audit',receipt)
        rows[6] = {'error':{'code':-32602,'message':'Unknown or ungranted tool'}}
        tool_rows.append({'name':'unexpected'})
        with self.assertRaisesRegex(ValueError,'boundary differs'):
            action.verify_boundary(rows,'audit',receipt)


if __name__ == '__main__':
    unittest.main()
