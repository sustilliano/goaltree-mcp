"""Confined read and startup policy regressions, using test-owned fixtures."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from goaltree_mcp.access import ProjectFiles, checked_root, read_operator_file
from goaltree_mcp.project import ProjectContext


MANIFEST = '''[project]
name = "Access fixture"
version = "1.0.0"
[roles.reader]
goals = ["safe"]
artifacts = ["visible"]
[roles.writer]
observe_workspace = true
goals = ["safe"]
artifacts = ["visible", "hidden"]
[artifacts.visible]
file = "nested/visible.txt"
[artifacts.hidden]
file = "hidden.txt"
[goals.safe]
description = "Read confined fixture"
observe_artifacts = ["visible"]
'''


class AccessBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'project'
        self.root.mkdir()
        (self.root / 'nested').mkdir()
        (self.root / 'nested/visible.txt').write_bytes(b'visible fixture')
        (self.root / 'hidden.txt').write_bytes(b'role hidden')
        self.outside = self.base / 'outside'
        self.outside.mkdir()
        (self.outside / 'visible.txt').write_bytes(b'separate synthetic fixture')
        (self.root / 'project.toml').write_text(MANIFEST)
        self.files = ProjectFiles(self.root)

    def test_root_policy_requires_explicit_override(self):
        root = Path(self.root.anchor)
        with self.assertRaisesRegex(ValueError, 'explicit operator override'):
            checked_root(root)
        self.assertEqual(checked_root(root, allow_filesystem_root=True), root.resolve())
        self.assertEqual(self.files.root, self.root)
        self.assertFalse(self.files.root_override)
        alias = self.base / 'filesystem-alias'
        try:
            alias.symlink_to(root, target_is_directory=True)
        except (OSError, NotImplementedError):
            return
        with self.assertRaisesRegex(ValueError, 'explicit operator override'):
            checked_root(alias)

    def test_confined_regular_file_and_budget(self):
        self.assertEqual(self.files.read('nested/visible.txt'), b'visible fixture')
        with self.assertRaisesRegex(ValueError, 'budget'):
            self.files.read('nested/visible.txt', 4)
        with self.assertRaises(ValueError):
            self.files.read('nested')
        with self.assertRaises(ValueError):
            self.files.read('../outside/visible.txt')
        with self.assertRaises(ValueError):
            self.files.read(self.outside / 'visible.txt')
        for name in ('.git', '.env', '.GIT', '.ENV', ''):
            with self.assertRaises(ValueError):
                self.files.read(name)

    def test_symlinks_and_directory_replacement(self):
        try:
            (self.root / 'alias.txt').symlink_to(self.outside / 'visible.txt')
            (self.root / 'alias-dir').symlink_to(self.outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('Symlink creation not permitted on this device')
        for name in ('alias.txt', 'alias-dir/visible.txt'):
            with self.assertRaises(ValueError):
                self.files.read(name)
        self.root.rename(self.base / 'old-project')
        self.root.mkdir()
        (self.root / 'nested').mkdir()
        (self.root / 'nested/visible.txt').write_bytes(b'replacement')
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            self.files.read('nested/visible.txt')

    def test_posix_final_component_swap_during_open(self):
        if self.files.backend != 'posix-no-follow':
            self.skipTest('Descriptor-relative POSIX regression')
        actual_open = os.open
        visible = self.root / 'nested/visible.txt'
        original_inode = visible.stat().st_ino

        def change_then_open(path, flags, *args, **kwargs):
            if path == 'visible.txt' and kwargs.get('dir_fd') is not None:
                visible.rename(visible.with_name('original.txt'))
                visible.symlink_to(self.outside / 'visible.txt')
            return actual_open(path, flags, *args, **kwargs)

        with patch('goaltree_mcp.access.os.open', side_effect=change_then_open):
            with self.assertRaises(ValueError):
                self.files.read('nested/visible.txt')
        self.assertEqual(visible.with_name('original.txt').stat().st_ino, original_inode)
        self.assertEqual((self.outside / 'visible.txt').read_bytes(), b'separate synthetic fixture')

    def test_posix_directory_component_swap_and_fifo(self):
        if self.files.backend != 'posix-no-follow':
            self.skipTest('Descriptor-relative POSIX regression')
        actual_open = os.open
        nested = self.root / 'nested'

        def change_then_open(path, flags, *args, **kwargs):
            if path == 'nested' and kwargs.get('dir_fd') is not None:
                nested.rename(self.root / 'original-dir')
                nested.symlink_to(self.outside, target_is_directory=True)
            return actual_open(path, flags, *args, **kwargs)

        with patch('goaltree_mcp.access.os.open', side_effect=change_then_open):
            with self.assertRaises(ValueError):
                self.files.read('nested/visible.txt')
        os.mkfifo(self.root / 'not-a-file')
        with self.assertRaisesRegex(ValueError, 'regular'):
            self.files.read('not-a-file')

    def test_workspace_ceiling_and_separate_explicit_operator_file(self):
        outside_manifest = self.outside / 'project.toml'
        outside_manifest.write_text(MANIFEST)
        with self.assertRaisesRegex(ValueError, 'outside operator-selected workspace'):
            ProjectContext(outside_manifest, 'reader', workspace_root=self.root)
        ctx = ProjectContext(self.root / 'project.toml', 'reader', workspace_root=self.base)
        self.assertEqual(ctx.artifact_read('visible')['sha256'], hashlib.sha256(b'visible fixture').hexdigest())
        with self.assertRaises(ValueError):
            ctx.artifact_read('hidden')
        with self.assertRaises(ValueError):
            ctx.file_bytes('../outside/visible.txt')
        self.assertEqual(read_operator_file(self.outside / 'visible.txt', 128), b'separate synthetic fixture')

    def test_repository_roles_keep_their_real_manifest_scope(self):
        manifest = Path(__file__).resolve().parents[1] / 'project.toml'
        for role in ('maintainer', 'observer-ci', 'reader'):
            ctx = ProjectContext(manifest, role, provider='goaltree')
            result = ctx.roadmap_start()
            goals = {g['commitment_id'] for g in result['goals']}
            self.assertEqual('access-boundary' in goals, role != 'reader')
            if role == 'reader':
                with self.assertRaises(ValueError):
                    ctx.artifact_read('access')

    def test_stdio_role_observer_and_root_policy(self):
        def run(role, extra=()):
            requests = [
                dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                dict(method='notifications/initialized'),
                dict(id=2, method='resources/read', params=dict(uri='goaltree://context/role')),
                dict(id=3, method='tools/call', params=dict(name='artifact_read', arguments=dict(artifact='visible'))),
                dict(id=4, method='tools/call', params=dict(name='artifact_read', arguments=dict(artifact='hidden'))),
                dict(id=5, method='tools/call', params=dict(name='workspace_observe', arguments=dict(commitment_id='safe'))),
            ]
            payload = ''.join(json.dumps(dict(jsonrpc='2.0', **r))+'\n' for r in requests)
            proc = subprocess.run([sys.executable, '-m', 'goaltree_mcp', '--project',
                str(self.root/'project.toml'), '--role', role, '--observer', 'goaltree', *extra],
                input=payload, text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return {row['id']:row for row in map(json.loads, proc.stdout.splitlines())}

        reader = run('reader')
        self.assertIn('result', reader[3])
        self.assertTrue('error' in reader[4] or reader[4]['result'].get('isError'))
        self.assertTrue('error' in reader[5] or reader[5]['result'].get('isError'))
        reader_context = json.loads(reader[2]['result']['contents'][0]['text'])
        self.assertFalse(reader_context['file_access']['filesystem_root_override'])
        writer = run('writer', ['--workspace-root', str(self.base)])
        self.assertEqual(writer[5]['result']['structuredContent']['source_hashes'],
                         {'nested/visible.txt': hashlib.sha256(b'visible fixture').hexdigest()})

        proc = subprocess.run([sys.executable, '-m', 'goaltree_mcp', '--project',
            str(self.root/'project.toml'), '--role', 'reader', '--workspace-root', str(self.outside)],
            text=True, input='', capture_output=True, timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('outside operator-selected workspace', proc.stderr)
        proc = subprocess.run([sys.executable, '-m', 'goaltree_mcp', '--project',
            str(self.root/'project.toml'), '--role', 'reader', '--workspace-root', self.root.anchor],
            text=True, input='', capture_output=True, timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('explicit operator override', proc.stderr)
        overridden = run('reader', ['--workspace-root', self.root.anchor, '--allow-filesystem-root'])
        context = json.loads(overridden[2]['result']['contents'][0]['text'])
        self.assertTrue(context['file_access']['filesystem_root_override'])
        self.assertTrue('error' in overridden[4] or overridden[4]['result'].get('isError'))



if __name__ == '__main__':
    unittest.main()
