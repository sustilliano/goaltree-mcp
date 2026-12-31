"""Offline artifact retention, no remote or operator approval inferred."""
import copy
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest

from goaltree_mcp.core import digest
from goaltree_mcp.retention import prepare, validate_plan, verify_copy


class Retention(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'staged'
        self.root.mkdir()
        data = b'fixture artifact' * 100_000
        (self.root / 'model.onnx').write_bytes(data)
        self.plan = dict(schema='goaltree-retention-plan/1',
                         destination=dict(kind='huggingface-model', repository='example/model', tag='v1.2.3.4'),
                         source_model=dict(repository='example/base', revision='1'*40),
                         artifacts=[dict(path='model.onnx', size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())])
        self.snapshot = dict(snapshot_sha256='2'*64,
                             tree=dict(milestones=[dict(version='1.2.3.4', disposition='REVIEW_REQUIRED')]),
                             status=dict(release_evidence=dict(branch=dict(goal_commit='3'*40))))
        self.record = dict(goal='example', snapshot_sha256='2'*64)

    def make(self):
        return prepare(self.plan, self.root, self.snapshot, self.record)

    def test_prepare_and_readback(self):
        receipt = self.make()
        self.assertEqual(receipt['status'], 'PREPARED_ONLY')
        self.assertEqual(receipt['candidate_commit'], '3'*40)
        copy_root = self.root.parent / 'downloaded'
        shutil.copytree(self.root, copy_root)
        result = verify_copy(receipt, receipt['receipt_sha256'], copy_root, '4'*40)
        self.assertEqual(result['status'], 'MATCHED_LOCAL_COPY')
        self.assertFalse(result['remote_verified'])
        self.assertEqual(result['operator_declared_revision'], '4'*40)

    def test_missing_or_changed_artifact(self):
        receipt = self.make()
        file = self.root / 'model.onnx'
        original = file.read_bytes()
        file.write_bytes(b'x' + original[1:])
        with self.assertRaises(ValueError):
            self.make()
        with self.assertRaises(ValueError):
            verify_copy(receipt, receipt['receipt_sha256'], self.root, '4'*40)
        file.write_bytes(original[:-1])
        with self.assertRaises(ValueError):
            self.make()
        file.unlink()
        with self.assertRaises(ValueError):
            self.make()

    def test_held_snapshot_refused(self):
        self.snapshot['tree']['milestones'][0]['disposition'] = 'PENDING_OR_HELD'
        with self.assertRaises(ValueError):
            self.make()

    def test_transforms_and_revision_refused(self):
        receipt = self.make()
        for revision in (None, 'main', 'v1.2.3.4', 'abcd123'):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                verify_copy(receipt, receipt['receipt_sha256'], self.root, revision)
        changed = copy.deepcopy(receipt)
        changed['plan']['destination']['repository'] = 'other/model'
        changed['receipt_sha256'] = digest({k:v for k,v in changed.items() if k != 'receipt_sha256'})
        with self.assertRaises(ValueError):
            verify_copy(changed, receipt['receipt_sha256'], self.root, '4'*40)
        with self.assertRaises(ValueError):
            verify_copy(receipt, '0'*64, self.root, '4'*40)

    def test_invalid_plan(self):
        for name in ('../outside', '/etc/passwd', 'C:/x', 'a\\b', '.env', 'dir/.git/config',
                     'dir/CON.txt', 'trailing.', './a', 'a//b'):
            plan = copy.deepcopy(self.plan)
            plan['artifacts'][0]['path'] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_plan(plan, '1.2.3.4')
        for bad in (0, -1, True, 101 * 1024**3):
            plan = copy.deepcopy(self.plan)
            plan['artifacts'][0]['size_bytes'] = bad
            with self.subTest(size=bad), self.assertRaises(ValueError):
                validate_plan(plan, '1.2.3.4')
        self.plan['artifacts'].append(dict(self.plan['artifacts'][0], path='MODEL.ONNX'))
        with self.assertRaises(ValueError):
            self.make()
        self.plan['artifacts'].pop()
        self.plan['destination']['tag'] = 'v1.2.3.5'
        with self.assertRaises(ValueError):
            self.make()

    def test_symlink_and_root(self):
        file = self.root / 'model.onnx'
        other = self.root.parent / 'outside.onnx'
        file.rename(other)
        try:
            file.symlink_to(other)
        except (OSError, NotImplementedError):
            self.skipTest('Symlinks unavailable')
        with self.assertRaises(ValueError):
            self.make()
        with self.assertRaises(ValueError):
            prepare(self.plan, self.root.anchor, self.snapshot, self.record)

    def test_local_archive(self):
        self.plan['destination']['kind'] = 'local-archive'
        self.plan['source_model'] = None
        receipt = self.make()
        result = verify_copy(receipt, receipt['receipt_sha256'], self.root)
        self.assertIsNone(result['operator_declared_revision'])
        with self.assertRaises(ValueError):
            verify_copy(receipt, receipt['receipt_sha256'], self.root, '4'*40)


if __name__ == '__main__':
    unittest.main()
