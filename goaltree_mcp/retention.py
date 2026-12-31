"""Optional, operator-only release retention. No network, credentials or upload."""
import argparse
import json
import re
from pathlib import Path

from .access import ProjectFiles, read_operator_file
from .core import digest, encode

HEX = re.compile(r'^[0-9a-f]{64}$')
COMMIT = re.compile(r'^[0-9a-f]{40}$')
REPO = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')
VERSION = re.compile(r'^\d+\.\d+\.\d+\.\d+$')
MAX_TOTAL = 100 * 1024**3  # bounded, streaming; no upload or provider quota assumption
MAX_PLAN = 512 * 1024


def _shape(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f'Invalid {label} fields')


def _hex(value, pattern, label):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f'Invalid {label}')
    return value


def _path(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 512:
        raise ValueError('Invalid artifact path')
    parts = value.split('/')
    if any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', p)
           or p.endswith('.') or p.casefold() in ('con', 'prn', 'aux', 'nul')
           or re.fullmatch(r'(com|lpt)[1-9](\..*)?', p.casefold())
           or p.split('.')[0].casefold() in ('con', 'prn', 'aux', 'nul')
           for p in parts):
        raise ValueError('Artifact paths must be safe portable relative names')
    return value


def validate_plan(plan, version):
    """No implicit discovery; only exact expected files supplied by the operator."""
    _shape(plan, ('schema', 'destination', 'source_model', 'artifacts'), 'retention plan')
    if plan['schema'] != 'goaltree-retention-plan/1':
        raise ValueError('Unsupported retention plan schema')
    _hex(version, VERSION, 'milestone version')
    target = plan['destination']
    _shape(target, ('kind', 'repository', 'tag'), 'destination')
    if target['kind'] not in ('huggingface-model', 'local-archive'):
        raise ValueError('Unsupported destination kind')
    _hex(target['repository'], REPO, 'destination repository label')
    if target['tag'] != 'v' + version:
        raise ValueError('Destination tag must match the exact reviewed milestone')
    source = plan['source_model']
    if source is not None:
        _shape(source, ('repository', 'revision'), 'source model')
        _hex(source['repository'], REPO, 'source model repository')
        _hex(source['revision'], COMMIT, 'source model revision')
    files = plan['artifacts']
    if not isinstance(files, list) or not 1 <= len(files) <= 64:
        raise ValueError('Select 1 to 64 artifacts')
    total = 0
    paths = set()
    for item in files:
        _shape(item, ('path', 'size_bytes', 'sha256'), 'artifact')
        path = _path(item['path'])
        if path.casefold() in paths:
            raise ValueError('Duplicate artifact path')
        paths.add(path.casefold())
        size = item['size_bytes']
        if type(size) is not int or size < 1:
            raise ValueError('Invalid artifact size')
        total += size
        if total > MAX_TOTAL:
            raise ValueError('Artifact byte budget exceeded')
        _hex(item['sha256'], HEX, 'artifact digest')
    # Canonical file ordering, independent of presentation order.
    return dict(schema=plan['schema'], destination=dict(target),
                source_model=None if source is None else dict(source),
                artifacts=sorted((dict(i) for i in files), key=lambda i: i['path']))


def verify_files(root, files):
    project = ProjectFiles(root)  # filesystem-wide staging roots refused
    for item in files:
        actual = project.hash_file(item['path'], item['size_bytes'])
        if actual != item['sha256']:
            raise ValueError(f"Artifact digest mismatch: {item['path']}")


def prepare(plan, root, snapshot, record):
    """Called only after the existing review() has rechecked the candidate."""
    version = snapshot['tree']['milestones'][0]['version']
    if (snapshot['tree']['milestones'][0]['disposition'] != 'REVIEW_REQUIRED'
            or record['snapshot_sha256'] != snapshot['snapshot_sha256']):
        raise ValueError('Retention requires matching reviewable snapshot')
    candidate = snapshot['status']['release_evidence']['branch']['goal_commit']
    payload = dict(schema='goaltree-retention-receipt/1', status='PREPARED_ONLY',
                   goal=record['goal'], version=version,
                   candidate_commit=_hex(candidate, COMMIT, 'candidate commit'),
                   snapshot_sha256=_hex(snapshot['snapshot_sha256'], HEX, 'snapshot digest'),
                   plan=validate_plan(plan, version))
    verify_files(root, payload['plan']['artifacts'])
    return dict(payload, receipt_sha256=digest(payload))


def verify_copy(receipt, expected_digest, root, revision=None):
    """Check a separately obtained local copy; not a remote publication proof."""
    _shape(receipt, ('schema', 'status', 'goal', 'version', 'candidate_commit',
                     'snapshot_sha256', 'plan', 'receipt_sha256'), 'retention receipt')
    expected = _hex(expected_digest, HEX, 'trusted receipt digest')
    payload = {k: v for k, v in receipt.items() if k != 'receipt_sha256'}
    if (receipt['schema'] != 'goaltree-retention-receipt/1' or receipt['status'] != 'PREPARED_ONLY'
            or receipt['receipt_sha256'] != expected or digest(payload) != expected):
        raise ValueError('Retention receipt identity mismatch')
    _hex(receipt['candidate_commit'], COMMIT, 'candidate commit')
    _hex(receipt['snapshot_sha256'], HEX, 'snapshot digest')
    plan = validate_plan(receipt['plan'], receipt['version'])
    if plan != receipt['plan']:
        raise ValueError('Noncanonical retention plan')
    if plan['destination']['kind'] == 'huggingface-model':
        _hex(revision, COMMIT, 'operator-declared Hub revision')
    elif revision is not None:
        raise ValueError('Archive destination has no Hub revision')
    verify_files(root, plan['artifacts'])
    return dict(status='MATCHED_LOCAL_COPY', receipt_sha256=expected,
                destination=plan['destination'], operator_declared_revision=revision,
                files_verified=len(plan['artifacts']), remote_verified=False,
                basis='Local byte equality only; caller must establish remote provenance separately.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path, help='Saved retention object from review output')
    parser.add_argument('artifact_root', type=Path, help='Explicit directory containing the retained copy')
    parser.add_argument('--receipt-sha256', required=True)
    parser.add_argument('--revision', help='Full Hub commit of the separately obtained copy')
    args = parser.parse_args()
    receipt = json.loads(read_operator_file(args.receipt, MAX_PLAN))
    # The review CLI may have saved the entire result rather than its retention object.
    if isinstance(receipt, dict) and 'retention' in receipt:
        receipt = receipt['retention']
    print(encode(verify_copy(receipt, args.receipt_sha256, args.artifact_root, args.revision)))


if __name__ == '__main__':
    main()
