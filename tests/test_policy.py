"""Policy evaluator through RGANO's actual scoped observer and Loom."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from goaltree_mcp.core import digest
from goaltree_mcp.policy import evaluate, features

BEFORE = b'''package demo
func copyFile(source string) error {
    f, err := os.Open(source)
    if err != nil { return err }
    defer f.Close()
    return nil
}
'''
PERMISSIVE = b'''package demo
func (s *Service) validateLocalPath(path string) error {
    if len(s.AllowedLocalRoots) == 0 { return nil }
    return fmt.Errorf("fixture")
}
func (s *Service) copyFile(source string) error {
    if err := s.validateLocalPath(source); err != nil { return err }
    f, err := os.Open(source)
    if err != nil { return err }
    defer f.Close()
    return nil
}
'''
PATCHED = PERMISSIVE.replace(b'== 0 { return nil }',b'== 0 { return fmt.Errorf("unconfigured") }')
MANIFEST = '''[project]
name = "Policy fixture"
version = "1.0.0"
[roles.audit]
observe_workspace = true
goals = ["scope","dependent","plain"]
artifacts = ["code","note"]
[roles.reader]
goals = ["plain"]
artifacts = ["note"]
[artifacts.code]
file = "code.go"
[artifacts.note]
file = "note.txt"
[goals.scope]
description = "Observe code"
artifacts = ["code"]
observe_artifacts = ["code"]
policy_evaluate = true
[goals.dependent]
description = "Review dependent"
requires = ["scope"]
[goals.plain]
description = "Ordinary observation"
observe_artifacts = ["note"]
'''


def proposal(goal='scope'):
    return dict(goal=goal,role='audit',
                requirements=[dict(id='baseline',description='Version exists',mode='check',
                    tool='project_state',predicate=dict(path='/version',op='exists'))],
                constraints=['Read only'],max_actions=1,max_elapsed_s=60,
                alternatives=[dict(id='inspect',description='Inspect baseline',tradeoffs='Read only',
                    steps=[dict(id='check',tool='project_state',arguments={},after=[],
                                checks=['baseline'],purpose='Inspect project')])],
                no_alternative_reason='One read')


class Policy(unittest.TestCase):
    def test_original_permissive_and_fixed_patterns(self):
        self.assertEqual([x[0] for x in features('fixture.go',BEFORE)[1]],['AUTH-FILE-SINK-REVIEW'])
        self.assertEqual([x[0] for x in features('fixture.go',PERMISSIVE)[1]],['AUTH-EMPTY-LOCAL-ROOTS'])
        self.assertEqual(features('fixture.go',PATCHED),('RULES_EVALUATED',[]))
        other=PATCHED+b'\nfunc (s *Service) checkBucket(b string) bool { if len(s.AllowedBuckets)==0 {return true}; return false }\n'
        self.assertIn('AUTH-EMPTY-OTHER-SCOPE',[x[0] for x in features('fixture.go',other)[1]])

    def test_comment_string_and_partial_parse(self):
        source=b'''package test
// if len(s.AllowedLocalRoots) == 0 {return nil}
func f() {
    _ = "if len(s.AllowedLocalRoots)==0 { return nil }"
    _ = `os.Open(source)`
}
'''
        self.assertEqual(features('a.go',source),('RULES_EVALUATED',[]))
        self.assertEqual(features('broken.py',b'def x('),('PARSE_INCOMPLETE',[]))
        self.assertEqual(features('x.rs',b'fn foo() {}'),('UNSUPPORTED',[]))

    def test_python_existing_gate_policy_class_without_secret_values(self):
        raw=b'import os\nkey=os.getenv("API_KEY","synthetic-private-value")\nURL="https://example.invalid/private"\n'
        result=evaluate({'code.py':raw},{'code':'code.py'},{'goal':{'code'}},{'goal':[]},{'goal':'OPEN'})
        self.assertEqual({f['rule'] for f in result['findings']},{'CONFIG-CREDENTIAL-FALLBACK','CONFIG-ENDPOINT-LITERAL'})
        self.assertNotIn('synthetic-private-value',json.dumps(result))
        self.assertNotIn('example.invalid',json.dumps(result))
        self.assertEqual(result['acceptance'],'NOT_AUTHORIZED')
        self.assertEqual(result['ranked'][0]['touches'],2)

    def test_coverage_and_deduplication(self):
        result=evaluate({'code.go':BEFORE,'unrecognized.txt':b'not code'},
                        {'code':'code.go','note':'unrecognized.txt'},
                        {'g':{'code'},'h':{'code'},'j':set()},
                        {'g':[],'h':['g'],'j':['g','h']},
                        {'g':'OPEN','h':'PARTIAL','j':'OPEN'})
        self.assertEqual(result['disposition'],'INCOMPLETE_REVIEW_REQUIRED')
        self.assertFalse(result['checks']['scope_covered'])
        self.assertTrue(all(x['touches']==1 for x in result['ranked']))
        self.assertEqual(next(x['direct'] for x in result['ranked'] if x['goal']=='j'),0)
        self.assertEqual(result['policy_sha256'],digest({k:v for k,v in result.items() if k!='policy_sha256'}))

    def test_real_stdio_observation_loom_and_staleness(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)
            (r/'project.toml').write_text(MANIFEST)
            (r/'code.go').write_bytes(PERMISSIVE)
            (r/'note.txt').write_bytes(b'synthetic public note')
            p=subprocess.Popen([sys.executable,'-m','goaltree_mcp','--project',str(r/'project.toml'),
                                '--role','audit','--observer','goaltree'],
                               stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                def rpc(method,params=None,ident=1):
                    p.stdin.write(json.dumps(dict(jsonrpc='2.0',id=ident,method=method,params=params or {}))+'\n');p.stdin.flush()
                    reply=json.loads(p.stdout.readline())
                    self.assertEqual(reply['id'],ident)
                    return reply
                rpc('initialize',dict(protocolVersion='2025-06-18',capabilities={},clientInfo=dict(name='fixture',version='1')))
                p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n');p.stdin.flush()
                def call(name,args={}):
                    row=rpc('tools/call',dict(name=name,arguments=args))
                    self.assertIn('result',row,row)
                    self.assertFalse(row['result'].get('isError'),row)
                    return row['result']['structuredContent']
                receipt=call('workspace_observe',dict(commitment_id='scope'))
                policy=receipt['policy_evaluation']
                self.assertEqual(len(policy['findings']),1)
                self.assertEqual(policy['findings'][0]['rule'],'AUTH-EMPTY-LOCAL-ROOTS')
                self.assertEqual(policy['coverage']['code']['source_sha256'],hashlib.sha256(PERMISSIVE).hexdigest())
                self.assertEqual(policy['acceptance'],'NOT_AUTHORIZED')
                self.assertEqual(call('workspace_observe',dict(commitment_id='scope')),receipt)
                # No extra provider tool, and no plan can be accepted automatically.
                names={t['name'] for t in rpc('tools/list')['result']['tools']}
                self.assertNotIn('policy_scan',names)
                for goal in ('scope','dependent'):
                    preview=call('goal_preview',dict(contract=proposal(goal)))
                    self.assertEqual(preview['authorization'],'PROPOSAL_ONLY')
                    self.assertEqual(preview['comparison']['terrain']['policy_inputs'][0]['goal'],goal)
                    self.assertEqual(preview['comparison']['terrain']['policy_inputs'][0]['touches'],1)
                self.assertNotIn('policy_evaluation',call('workspace_observe',dict(commitment_id='plain')))
                (r/'code.go').write_bytes(PATCHED)
                stale=call('goal_preview',dict(contract=proposal()))['comparison']['terrain']
                self.assertEqual(stale['policy_state'],'STALE_OBSERVATION')
                self.assertEqual(stale['policy_inputs'],[])
                fixed=call('workspace_observe',dict(commitment_id='scope'))['policy_evaluation']
                self.assertEqual(fixed['disposition'],'NO_MATCH_IN_SUPPORTED_RULES')
                self.assertEqual(fixed['acceptance'],'NOT_AUTHORIZED')
                self.assertFalse(fixed['findings'])
            finally:
                p.stdin.close()
                p.wait(timeout=15)
                p.stdout.close()
                p.stderr.close()
            self.assertEqual(p.returncode,0)
            denied=subprocess.run([sys.executable,'-m','goaltree_mcp','--project',str(r/'project.toml'),
                                   '--role','reader','--observer','goaltree'],
                                  input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n'
                                        '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                                        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n',
                                  text=True,capture_output=True,timeout=30)
            self.assertEqual(denied.returncode,0)
            self.assertNotIn('workspace_observe',denied.stdout)

    def test_finding_limit_is_incomplete_not_clean(self):
        raw=b'import os\n'+b'x=os.getenv("TOKEN","sample")\n'*140
        result=evaluate({'file.py':raw},{'a':'file.py'},{'g':{'a'}},{'g':[]},{'g':'OPEN'})
        self.assertEqual(len(result['findings']),128)
        self.assertEqual(result['omitted_findings'],12)
        self.assertEqual(result['disposition'],'INCOMPLETE_REVIEW_REQUIRED')


if __name__=='__main__':
    unittest.main()
