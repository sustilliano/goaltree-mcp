"""Operator-supplied, source-bound warning receipts and read-only prerequisite todos.

No compiler is invoked, no diagnostic string is interpreted as an instruction,
and no source path from diagnostic data is opened. The project owns evidence
and role declarations; receipt integrity is not attestation of compiler intent.
"""
import hashlib
import json
import re

SCHEMA = 'goaltree-warning-evidence/1'
MAX_RECEIPT = 2 * 1024 * 1024
MAX_RUNS = 32
MAX_SOURCES = 512
MAX_DIAGNOSTICS = 4096
_SHA = re.compile(r'[0-9a-f]{64}')
_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}')


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _path(path):
    if (not isinstance(path, str) or not path or len(path) > 512
            or '\\' in path or ':' in path or any(ord(c) < 32 for c in path)):
        raise ValueError('Invalid warning source path')
    parts = path.split('/')
    if any(not x or x in ('.', '..') or x.casefold() in ('.git', '.env') for x in parts):
        raise ValueError('Invalid warning source path')
    return path


def _text(value, max_length):
    if (not isinstance(value, str) or not value.strip() or len(value) > max_length
            or any(ord(c) < 32 for c in value)):
        raise ValueError('Invalid warning diagnostic text')
    return value


def _unique_object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError('Duplicate JSON property')
        out[k] = v
    return out


def load_receipt(raw):
    """Validate a bounded, normalized warning evidence document."""
    if not isinstance(raw, bytes) or len(raw) > MAX_RECEIPT:
        raise ValueError('Warning evidence size limit')
    data = json.loads(raw, object_pairs_hook=_unique_object)
    if (not isinstance(data, dict) or set(data) != {'schema', 'runs'}
            or data['schema'] != SCHEMA or not isinstance(data['runs'], list)
            or not 1 <= len(data['runs']) <= MAX_RUNS):
        raise ValueError('Invalid warning evidence format')
    runs = {}
    for run in data['runs']:
        if (not isinstance(run, dict)
                or not {'id', 'success', 'sources', 'diagnostics'} <= set(run)
                or set(run) - {'id', 'success', 'sources', 'diagnostics', 'raw_sha256', 'stderr_sha256'}
                or not isinstance(run['id'], str) or not _ID.fullmatch(run['id'])
                or run['id'] in runs or type(run['success']) is not bool
                or not isinstance(run['sources'], dict) or not 1 <= len(run['sources']) <= MAX_SOURCES
                or not isinstance(run['diagnostics'], list) or len(run['diagnostics']) > MAX_DIAGNOSTICS):
            raise ValueError('Invalid warning evidence run')
        for sha_key in ('raw_sha256', 'stderr_sha256'):
            if sha_key in run and (not isinstance(run[sha_key], str) or not _SHA.fullmatch(run[sha_key])):
                raise ValueError('Invalid compiler log SHA-256')
        for path, sha in run['sources'].items():
            _path(path)
            if not isinstance(sha, str) or not _SHA.fullmatch(sha):
                raise ValueError('Invalid warning source SHA-256')
        for item in run['diagnostics']:
            if (not isinstance(item, dict) or not {'path', 'code', 'message'} <= set(item)
                    or set(item) - {'path', 'code', 'message', 'symbol', 'line'}):
                raise ValueError('Invalid warning diagnostic')
            path = _path(item['path'])
            if path not in run['sources']:
                raise ValueError('Warning has no source binding')
            _text(item['code'], 128)
            _text(item['message'], 1024)
            if item.get('symbol') is not None:
                _text(item['symbol'], 256)
            if item.get('line') is not None and (type(item['line']) is not int or item['line'] < 1):
                raise ValueError('Invalid warning source line')
        runs[run['id']] = run
    return runs


def configuration(goals, visible_goals, visible_artifacts, goal_sources, artifacts, default=None):
    """Enroll only explicit goal authors; never infer new source permission."""
    result = {}
    if default is not None and (not isinstance(default,dict) or set(default) != {'warning_evidence','warning_runs'}):
        raise ValueError('Invalid project warning policy')
    for key in sorted(visible_goals):
        g = goals[key]
        if 'warning_evidence' not in g and 'warning_runs' not in g:
            if default is None or not goal_sources[key]:
                continue
            g = default
        evidence = g.get('warning_evidence')
        runs = g.get('warning_runs')
        if (not isinstance(evidence, str) or evidence not in artifacts
                or not isinstance(runs, list) or not 1 <= len(runs) <= MAX_RUNS
                or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in runs)
                or len(set(runs)) != len(runs)
                or not goal_sources[key] or evidence in goal_sources[key]):
            raise ValueError('Invalid warning enrollment for ' + key)
        paths = sorted({_path(artifacts[a]['file']) for a in goal_sources[key]})
        result[key] = {'artifact': evidence, 'path': artifacts[evidence]['file'],
                       'readable': evidence in visible_artifacts,
                       'runs': sorted(runs), 'sources': paths}
    return result


def _todo(key, warning, run_id, stale):
    # A line move or a duplicate invocation does not create another prerequisite.
    identity = [warning['path'], warning['code'], warning.get('symbol') or warning['message']]
    todo_id = 'warning-' + _digest(identity)[:32]
    return todo_id, {'id': todo_id, 'kind': 'compiler-warning', 'status': 'OPEN',
                     'description': 'Resolve ' + warning['code'] + ' in ' + warning['path'],
                     'path': warning['path'], 'code': warning['code'],
                     'symbol': warning.get('symbol'), 'messages': [warning['message']],
                     'lines': [warning['line']] if warning.get('line') is not None else [],
                     'runs': [run_id], 'parents': [key], 'requires': [],
                     'stale': stale, 'actionable': True}


def warning_snapshot(config, read):
    """Compute one role-scoped snapshot, reading only declared artifacts."""
    reports, todos, receipts, hashes = {}, {}, {}, {}
    for key, decl in config.items():
        problems, ids = [], set()
        if not decl['readable']:
            problems.append('WARNING_EVIDENCE_OUTSIDE_ROLE')
            runs = None
        else:
            evidence_path = decl['path']
            if evidence_path not in receipts:
                try:
                    raw = read(evidence_path, MAX_RECEIPT)
                    receipts[evidence_path] = (load_receipt(raw), hashlib.sha256(raw).hexdigest())
                except (OSError, ValueError, KeyError, TypeError, RecursionError):
                    receipts[evidence_path] = (None, None)
            runs, _ = receipts[evidence_path]
            if runs is None:
                problems.append('WARNING_EVIDENCE_MISSING_OR_INVALID')
        scope = set(decl['sources'])
        for path in scope:
            if path not in hashes:
                try:
                    hashes[path] = hashlib.sha256(read(path, MAX_RECEIPT)).hexdigest()
                except (OSError, ValueError, KeyError, TypeError):
                    hashes[path] = None
        if runs is not None:
            for run_id in decl['runs']:
                run = runs.get(run_id)
                if run is None:
                    problems.append('WARNING_RUN_MISSING:' + run_id)
                    continue
                stale = (not run['success'] or any(hashes[p] is None or run['sources'].get(p) != hashes[p]
                                                  for p in scope))
                if not run['success']:
                    problems.append('WARNING_RUN_FAILED:' + run_id)
                if stale and run['success']:
                    problems.append('WARNING_SOURCE_COVERAGE_OR_HASH_MISMATCH:' + run_id)
                for warning in run['diagnostics']:
                    if warning['path'] not in scope:
                        continue
                    todo_id, item = _todo(key, warning, run_id, stale)
                    ids.add(todo_id)
                    if todo_id in todos:
                        old = todos[todo_id]
                        for field in ('messages', 'lines', 'runs', 'parents'):
                            old[field] = sorted(set(old[field]) | set(item[field]))
                        old['stale'] = old['stale'] or item['stale']
                    else:
                        todos[todo_id] = item
        if problems:
            todo_id = 'warning-evidence-' + _digest([key, decl['runs'], decl['sources']])[:24]
            todos[todo_id] = {'id': todo_id, 'kind': 'warning-evidence', 'status': 'OPEN',
                              'description': 'Refresh complete warning evidence for ' + key,
                              'problems': sorted(set(problems)), 'parents': [key],
                              'requires': [], 'actionable': True}
            ids.add(todo_id)
        reports[key] = {'state': 'UNKNOWN' if problems else 'WARNINGS_PRESENT' if ids else 'CLEAN',
                        'required_runs': decl['runs'], 'scope': decl['sources'],
                        'source_hashes': {p: hashes[p] for p in sorted(scope)},
                        'receipt_sha256': receipts.get(decl['path'], (None, None))[1] if decl['readable'] else None,
                        'problems': sorted(set(problems)), 'requires': sorted(ids)}
    return reports, todos


def _cargo_occurrence(spans):
    """One primary-span group is one logical diagnostic per source file.

    Prefer a function + highlighted identifier from the compiler-provided
    source excerpt. When no semantic context is provided, the exact ordered
    span group identifies this occurrence. Never open source from a log.
    """
    locations = sorted({(span['line_start'], span.get('column_start', 0),
                         span.get('line_end', span['line_start']),
                         span.get('column_end', span.get('column_start', 0)))
                        for span in spans})
    context = set()
    for span in spans:
        for row in span.get('text', []):
            text = row.get('text', '')
            fn = re.search(r'\bfn\s+((?:r#)?[A-Za-z_][A-Za-z0-9_]*)\s*(?:[<(])', text)
            if not fn:
                continue
            start, end = row.get('highlight_start'), row.get('highlight_end')
            if (type(start) is int and type(end) is int
                    and 1 <= start < end <= len(text)+1):
                identifier = text[start-1:end-1]
                if re.fullmatch(r'(?:r#)?[A-Za-z_][A-Za-z0-9_]*', identifier):
                    context.add(fn.group(1) + '::' + identifier)
    semantic = '+'.join(sorted(context)) if len(context) == 1 else None
    return locations, semantic


def _cargo_symbol(message, locations, semantic=None):
    message_id = _digest(message)[:12]
    if semantic and len(semantic) <= 200:
        return semantic + ':' + message_id
    # The exact source position is necessary for diagnostics that provide no
    # enclosing symbol. It can change with line movement, but cannot silently
    # merge distinct occurrences or invent a semantic identity.
    return 'span:' + _digest(locations)[:24] + ':' + message_id


def normalize_cargo(run_id, source_hashes, jsonl, stderr=b''):
    """Normalize Cargo --message-format=json and manifest warnings from stderr.

    The caller supplies PRE-build file hashes, verified again after the run.
    Bind only exact declared relative files. Non-source diagnostics and failed /
    incomplete compiler runs cannot be represented as a successful clean run.
    """
    if not isinstance(jsonl, bytes) or not isinstance(stderr, bytes):
        raise ValueError('Compiler logs must be bytes')
    diagnostics = []
    occurrences = {}
    finished = []
    for line in jsonl.splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        if data.get('reason') == 'build-finished':
            finished.append(data.get('success'))
        if data.get('reason') != 'compiler-message':
            continue
        msg = data['message']
        if msg.get('level') != 'warning':
            continue
        code = (msg.get('code') or {}).get('code') or 'cargo-warning'
        message = ' '.join(msg['message'].split())
        spans = msg.get('spans', [])
        grouped = {}
        for span in ([x for x in spans if x.get('is_primary')] or spans):
            path = span['file_name'].removeprefix('./')
            if path in source_hashes:
                grouped.setdefault(path, []).append(span)
        for path, primary in grouped.items():
            locations, semantic = _cargo_occurrence(primary)
            # Identical raw records, replayed in the same log, collapse here.
            # Distinct primary spans with identical messages remain separate.
            key = (path, code, message, tuple(locations))
            occurrences[key] = (locations, semantic)
    # Identical semantic names can occur in distinct impls/scopes. Keep every
    # known distinct occurrence instead of collapsing across repeated names.
    groups = {}
    for (path, code, message, _), (locations, semantic) in occurrences.items():
        symbol = _cargo_symbol(message, locations, semantic)
        groups.setdefault((path, code, symbol), []).append(locations)
    for (path, code, message, _), (locations, semantic) in sorted(occurrences.items()):
        symbol = _cargo_symbol(message, locations, semantic)
        if len(groups[path, code, symbol]) > 1:
            symbol = _cargo_symbol(message, locations)
        diagnostics.append({'path': path, 'code': code, 'message': message,
                            'symbol': symbol, 'line': locations[0][0]})
    # Cargo emits manifest lints to stderr, outside the JSONL diagnostic stream.
    # Associate only warning blocks with an exact source location; do not turn
    # global compiler summaries into guessed file warnings.
    warning = None
    for line in stderr.decode('utf-8', errors='strict').splitlines():
        if line.startswith('warning:'):
            warning = ' '.join(line.removeprefix('warning:').split())
        elif warning and (match := re.match(r'\s*-->\s+(.+?):([0-9]+):([0-9]+)\s*$', line)):
            path = match.group(1).removeprefix('./')
            if path in source_hashes:
                manifest_line = int(match.group(2))
                symbol = _cargo_symbol(warning, [(manifest_line, int(match.group(3)))])
                item = {'path': path, 'code': 'cargo-manifest-warning',
                        'message': warning, 'symbol': symbol, 'line': manifest_line}
                if item not in diagnostics:
                    diagnostics.append(item)
            warning = None
        elif line and not line.startswith((' ', '\t')):
            warning = None
    run = {'id': run_id, 'success': finished == [True],
           'sources': dict(source_hashes), 'diagnostics': diagnostics,
           'raw_sha256': hashlib.sha256(jsonl).hexdigest(),
           'stderr_sha256': hashlib.sha256(stderr).hexdigest()}
    load_receipt(json.dumps({'schema': SCHEMA, 'runs': [run]}).encode())
    return run
