"""Pin the pre-extraction contract bytes and actual stdio resource."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from jsonschema import Draft202012Validator
from goaltree_mcp import contract_schema
from goaltree_mcp import core


PARENT = '16ce0fa4fbaf4fc27d1ac9cda4d710cb0df69fc4'
PINS = {
    ('reader', False): '84e768dc890949590dfaa04886b72aadb8a570d173e6521eeecb28290715ddc4',
    ('reader', True): '7fc344435163a1b4e8d1cb3ce2cd2e78112fdfda467e64702efac1a79fe46a0d',
    ('maintainer', False): '0c3d9af909da1d9d615ffc62d900dbeda82e53578e9ef554729bf3bf21084757',
    ('maintainer', True): '5fdb5e9d8d72d517dcb0ace74d5f70184aef8eebcc01a33e1dd03bd54dd2941a',
    ('observer-ci', False): '33968bea3b524f15220dec63da2b3b2f14b5cbfd7586721dc7e770e30232f83c',
    ('observer-ci', True): 'd5267b6a0898b9b8adb1a03e6de548d6149e9f0424ff62b3a06ee780d9e3dc04',
    ('custom-role', False): '155b199736dfc5affdab6b7f4ed4b05ccf6d6f4e7f2772821cb9ab6834612178',
    ('custom-role', True): '018b30714826acd67c7d2cf288675cf94c4c4ed3fa157dce53101206ab1ab106',
}
STEP = '42c46d5ac18fc655822c8fa7de5bafdcccbc8b168eab61da81cf7ddc052ea1ed'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(',', ':')).encode()


class ContractSchema(unittest.TestCase):
    def test_parent_schema_pins(self):
        for (role, enabled), pin in PINS.items():
            with self.subTest(role=role, release=enabled):
                schema = contract_schema.goal_schema(role, enabled)
                self.assertEqual(hashlib.sha256(canonical(schema)).hexdigest(), pin)
                Draft202012Validator.check_schema(schema)
                self.assertEqual(schema['properties']['role'], {'const': role})
                self.assertEqual('release' in schema['properties'], enabled)
        self.assertEqual(hashlib.sha256(canonical(contract_schema.goal_step_schema())).hexdigest(), STEP)

    def test_legacy_imports(self):
        for name in ('goal_schema', 'goal_step_schema', 'obj', 'STR'):
            self.assertIs(getattr(core, name), getattr(contract_schema, name))

    def test_cli_export(self):
        for role, enabled in (('custom-role', False), ('maintainer', True)):
            cmd = [sys.executable, '-m', 'goaltree_mcp.contract_schema', '--role', role]
            if enabled:
                cmd.append('--release-enabled')
            raw = subprocess.check_output(cmd).strip()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), PINS[role, enabled])

    def test_actual_goal_schema_resource(self):
        for role, enabled in (('reader', False), ('observer-ci', False), ('maintainer', True)):
            with self.subTest(role=role):
                cmd = [sys.executable, '-m', 'goaltree_mcp', '--project', 'project.toml', '--role', role]
                with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
                    def rpc(method, params=None, ident=1):
                        message = dict(jsonrpc='2.0', method=method, params=params or {})
                        if ident is not None:
                            message['id'] = ident
                        p.stdin.write(json.dumps(message) + '\n')
                        p.stdin.flush()
                        if ident is None:
                            return
                        reply = json.loads(p.stdout.readline())
                        self.assertIn('result', reply)
                        return reply['result']
                    rpc('initialize', dict(protocolVersion='2025-06-18', capabilities={},
                                           clientInfo=dict(name='schema-fixture',version='1.0.0')))
                    rpc('notifications/initialized', ident=None)
                    data = rpc('resources/read', dict(uri='goaltree://goal/schema'))
                    actual = json.loads(data['contents'][0]['text'])
                    self.assertEqual(hashlib.sha256(canonical(actual)).hexdigest(), PINS[role, enabled])
                    tools = rpc('tools/list')['tools']
                    preview = next(t for t in tools if t['name']=='goal_preview')
                    self.assertEqual(preview['inputSchema']['properties']['contract'], actual)
                    p.stdin.close()
                    p.wait(timeout=10)

    def test_license_scope_text_matches(self):
        root = Path(__file__).resolve().parent.parent
        a = root/'goaltree_mcp/contract_schema/LICENSE'
        b = root/'schemas/LICENSE'
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertIn('Apache License', a.read_text())
        self.assertIn('Not', (root/'LICENSES.md').read_text())
        self.assertFalse((root/'LICENSE').exists(), 'Do not silently add a blanket license')


if __name__ == '__main__':
    unittest.main()
