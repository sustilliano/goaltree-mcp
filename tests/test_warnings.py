"""Source-bound warning prerequisites exercise live MCP rather than a report."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from goaltree_mcp.warnings import SCHEMA, normalize_cargo, warning_snapshot
from goaltree_mcp.project import ProjectContext
from test_terrain import session, proposal


class WarningGateTests(unittest.TestCase):
    def test_scoped_warning_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {'a.rs':b'fn a() {}\n','b.rs':b'fn b() {}\n','Cargo.toml':b'[package]\n'}
            for path, raw in files.items():
                (root/path).write_bytes(raw)
            sums = {p:hashlib.sha256(raw).hexdigest() for p,raw in files.items()}
            evidence = root/'warning-evidence.json'
            manifest = root/'project.toml'
            manifest.write_text("""[project]
name = "Warning fixture"
version = "1.0.0"
[roles.maintainer]
goals = ["first", "second", "downstream", "legacy"]
artifacts = ["a", "b", "cargo", "receipt"]
[roles.reader]
goals = ["first"]
artifacts = ["a", "cargo"]
[artifacts.a]
file = "a.rs"
[artifacts.b]
file = "b.rs"
[artifacts.cargo]
file = "Cargo.toml"
kind = "source"
[artifacts.receipt]
file = "warning-evidence.json"
[goals.first]
description = "Prior completed goal"
status = "CLOSED"
artifacts = ["a", "cargo"]
warning_evidence = "receipt"
warning_runs = ["drm", "wayland"]
[goals.second]
description = "Unrelated source"
status = "CLOSED"
artifacts = ["b"]
warning_evidence = "receipt"
warning_runs = ["clean"]
[goals.downstream]
description = "Depends on prior completed goal"
status = "CLOSED"
requires = ["first"]
[goals.legacy]
description = "Legacy goal"
status = "CLOSED"
""")
            a = {'path':'a.rs','code':'dead_code','message':'function a is unused','symbol':'a','line':1}
            b = {'path':'b.rs','code':'dead_code','message':'function b is unused'}
            cargo = {'path':'Cargo.toml','code':'cargo-manifest-warning','message':'unused manifest key','line':1}
            def write(diags, *, sources=sums, success=True):
                evidence.write_text(json.dumps({'schema':SCHEMA,'runs':[
                    {'id':'drm','sources':sources,'diagnostics':diags,'success':success},
                    {'id':'wayland','sources':sources,'diagnostics':[dict(a,line=9)] if diags else [],'success':success},
                    {'id':'clean','sources':sums,'diagnostics':[],'success':True}]}))
            write([a,a,b,cargo])
            before = {p.name:p.read_bytes() for p in root.iterdir()}
            roadmap, = session(str(manifest),'maintainer',[('roadmap_start',{})])
            rows = {r['commitment_id']:r for r in roadmap['goals']}
            first = rows['first']
            self.assertEqual(first['recorded_status'],'CLOSED')
            self.assertEqual(first['status'],'PARTIAL')
            self.assertEqual(rows['downstream']['status'],'PARTIAL')
            self.assertEqual(rows['second']['status'],'CLOSED')
            self.assertEqual(rows['legacy']['warning_gate']['state'],'NOT_ENROLLED')
            self.assertEqual(len(first['requires']),2)
            todo_ids = first['requires']
            for tid in todo_ids:
                self.assertEqual(rows[tid]['requires'],[])
                self.assertTrue(rows[tid]['actionable'])
                self.assertEqual(rows[tid]['gates']['blockers'],[])
                self.assertLess(roadmap['dependency_order'].index(tid),roadmap['dependency_order'].index('first'))
            self.assertEqual(before,{p.name:p.read_bytes() for p in root.iterdir()})
            ctx = ProjectContext(manifest,'maintainer')
            self.assertEqual(ctx.commitment('first','acceptance')['status'],'PARTIAL')
            self.assertEqual(len(ctx.commitment('first')['gates']['blockers']),2)
            reader, = session(str(manifest),'reader',[('commitment_context',{'commitment_id':'first'})])
            self.assertEqual(reader['warning_gate']['state'],'UNKNOWN')
            self.assertNotIn('b.rs',json.dumps(reader))
            # A moved line does not generate a new todo, neither does duplicate log.
            write([dict(a,line=99),b,cargo])
            self.assertEqual(ctx.commitment('first')['requires'],todo_ids)
            (root/'a.rs').write_bytes(b'changed')
            stale = ctx.commitment('first')
            self.assertEqual(stale['warning_gate']['state'],'UNKNOWN')
            self.assertTrue(set(todo_ids)<=set(stale['requires']))
            write([])
            self.assertEqual(ctx.commitment('first')['status'],'PARTIAL')
            newhash = dict(sums,**{'a.rs':hashlib.sha256(b'changed').hexdigest()})
            write([],sources=newhash)
            self.assertEqual(ctx.commitment('first')['status'],'CLOSED')
            self.assertEqual(ctx.commitment('first')['warning_gate']['state'],'CLEAN')
            self.assertEqual(ctx.commitment('downstream')['status'],'CLOSED')
            evidence.write_text('malformed')
            self.assertEqual(ctx.commitment('first')['status'],'PARTIAL')
            self.assertEqual(ctx.commitment('first')['warning_gate']['state'],'UNKNOWN')
            evidence.unlink()
            self.assertEqual(ctx.commitment('first')['status'],'PARTIAL')
            write([dict(a,path='../private.rs')])
            self.assertEqual(ctx.commitment('first')['warning_gate']['state'],'UNKNOWN')
            write([a],sources=newhash)
            contract = root/'contract.json'
            contract.write_text(json.dumps(proposal('first','maintainer')))
            overview, selected, executed, status = session(str(manifest),'maintainer',[
                ('goal_compare',{}),('goal_select',{'alternative':'inspect','reason':'operator check'}),
                ('goal_step',{'step_id':'check'}),('goal_status',{})],str(contract))
            self.assertEqual(status['state'],'HELD')
            self.assertTrue(status['warning_prerequisites'])
            self.assertEqual(status['steps']['check']['status'],'PASS')

    def test_normalize_cargo(self):
        sources = {'a.rs':'a'*64,'Cargo.toml':'b'*64}
        raw = b'\n'.join(json.dumps(x).encode() for x in [
            {'reason':'compiler-message','message':{'level':'warning','code':{'code':'dead_code'},
                'message':'function a is never used','spans':[{'is_primary':True,'file_name':'a.rs','line_start':1}]}},
            {'reason':'build-finished','success':True}])
        stderr = b'warning: unused manifest key\n --> Cargo.toml:2:3\n'
        run = normalize_cargo('drm',sources,raw,stderr)
        self.assertTrue(run['success'])
        self.assertEqual({d['path'] for d in run['diagnostics']},set(sources))
        self.assertFalse(normalize_cargo('drm',sources,b'')['success'])


    def test_distinct_cargo_occurrences_and_grouped_primary_spans(self):
        sources = {'layout.rs':'a'*64,'Cargo.toml':'b'*64}
        def diagnostic(fn, identifier, line, other_span=False):
            text = '    fn '+fn+'(&self, width: u32, height: u32) {}'
            start = text.index(identifier)+1
            first = {'is_primary':True,'file_name':'layout.rs','line_start':line,
                     'column_start':start,'column_end':start+len(identifier),
                     'text':[{'text':text,'highlight_start':start,
                              'highlight_end':start+len(identifier)}]}
            spans = [first]
            if other_span:
                spans.append(dict(first,line_start=line+1,column_start=start+1))
            return {'reason':'compiler-message','message':{'level':'warning',
                'code':{'code':'unused_variables'},'message':'unused variable: `'+identifier+'`',
                'spans':spans}}
        raw = [diagnostic(fn,name,line) for fn,line in
               [('auto_placement',67),('cascade_placement',95)]
               for name in ['width','height']]
        # Duplicate raw record and multi-primary warning on the same source.
        grouped = diagnostic('grouped','width',101,other_span=True)
        raw += [raw[0], grouped, grouped]
        # No semantic excerpt: exact span position distinguishes occurrences.
        for line in (150,170):
            raw.append({'reason':'compiler-message','message':{'level':'warning',
                'code':{'code':'dead_code'}, 'message':'same warning message',
                'spans':[{'is_primary':True,'file_name':'layout.rs','line_start':line,
                          'column_start':4,'column_end':9}]}})
        raw.append({'reason':'build-finished','success':True})
        jsonl = b'\n'.join(json.dumps(row).encode() for row in raw)
        stderr = b'warning: unused manifest key\n --> Cargo.toml:2:3\n'*2
        runs = [normalize_cargo(name,sources,jsonl,stderr) for name in ('drm','wayland')]
        self.assertTrue(all(r['success'] for r in runs))
        self.assertEqual(len(runs[0]['diagnostics']),8)
        self.assertEqual(len({(d['path'],d['code'],d['symbol']) for d in runs[0]['diagnostics']}),8)
        self.assertEqual(runs[0]['diagnostics'],runs[1]['diagnostics'])
        semantic = {d['symbol'].rsplit(':',1)[0] for d in runs[0]['diagnostics']}
        self.assertTrue({'auto_placement::width','auto_placement::height',
                         'cascade_placement::width','cascade_placement::height'} <= semantic)
        data = json.dumps({'schema':SCHEMA,'runs':runs}).encode()
        config = {'layout':{'artifact':'receipt','path':'receipt.json','readable':True,
                            'runs':['drm','wayland'],'sources':['layout.rs','Cargo.toml']}}
        # Hash binding intentionally stale here; warning TODOs are still retained.
        report,todos = warning_snapshot(config,lambda path,_:data if path=='receipt.json' else b'file')
        self.assertEqual(report['layout']['state'],'UNKNOWN')
        self.assertEqual(len([t for t in todos.values() if t['kind']=='compiler-warning']),8)
        self.assertEqual(len([t for t in todos.values() if t['kind']=='warning-evidence']),1)

if __name__ == '__main__':
    unittest.main()
