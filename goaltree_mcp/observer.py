"""Optional, operator-installed local observation. No path or command arguments."""
import hashlib
import re
from importlib.metadata import entry_points

from .core import IDENT, digest, obj


def load_provider(name):
    if not IDENT.fullmatch(name):
        raise ValueError('Invalid observer name')
    matches = list(entry_points(group='goaltree.observers', name=name))
    if len(matches) != 1:
        raise ValueError('Install exactly one matching trusted observer provider')
    return matches[0].load()


def register(ctx, provider):
    ctx.observed = {}
    for key in ctx.visible_goals:
        items = ctx.goals[key].get('observe_artifacts')
        if items is None:
            continue
        if (not isinstance(items, list) or not 1 <= len(items) <= 48
                or any(not isinstance(k, str) for k in items) or len(set(items)) != len(items)):
            raise ValueError('Invalid observation scope')
        ctx.observed[key] = items
    allowed = sorted(k for k,v in ctx.observed.items() if set(v) <= ctx.visible_artifacts)
    if not provider or not allowed:
        return
    # Public forks need no plugin or credentials. Reuse GoalTree's canonical
    # digest over the already verified file hashes, without assigning a risk score.
    scan = None if provider == 'goaltree' else load_provider(provider)

    def observe(commitment_id, suggestion=None):
        ctx.project_state()
        if commitment_id not in allowed:
            raise ValueError('Observation outside role')
        files, hashes = {}, {}
        total = 0
        for artifact in ctx.observed[commitment_id]:
            path = ctx.artifacts[artifact]['file']
            raw = ctx.file_bytes(path, 256*1024)
            total += len(raw)
            if path in files or total > 2*1024*1024:
                raise ValueError('Ambiguous or oversized observation')
            files[path] = raw
            hashes[path] = hashlib.sha256(raw).hexdigest()
        try:
            if scan is None:
                workspace = digest(hashes)
                result = dict(workspace_hash=workspace, source_hashes=hashes,
                              report_hash=digest([ctx.project,commitment_id,workspace]),
                              risk_level='unassessed', high_risk_files=None)
                if suggestion is not None:
                    result['suggestion_hash'] = digest([workspace,suggestion])
            else:
                result = scan(dict(files), ctx.project, commitment_id, suggestion)
            fields = ['workspace_hash', 'report_hash']
            if suggestion is not None:
                fields.append('suggestion_hash')
            if (result['source_hashes'] != hashes
                    or any(not re.fullmatch('[0-9a-f]{64}', result[k]) for k in fields)
                    or (scan is not None and (
                        result['risk_level'] not in ('low','medium','high','critical')
                        or type(result['high_risk_files']) is not int
                        or not 0 <= result['high_risk_files'] <= len(files)))):
                raise ValueError()
        except Exception:
            raise ValueError('Incomplete or invalid local observation') from None
        evidence = dict(provider=provider, project=ctx.project, environment=commitment_id,
                        role=ctx.role, manifest_sha256=ctx.config_sha256,
                        source_hashes=hashes, files_scanned=len(files),
                        risk_level=result['risk_level'], high_risk_files=result['high_risk_files'],
                        **{k:result[k] for k in fields})
        return dict(**evidence, observation_sha256=digest(evidence), dry_run=True,
                    basis='Local file identity and advisory risk only. Independent review required.')

    ctx.add('workspace_observe','Read scoped workspace evidence. Suggestions are dry-run only.',
            obj({'commitment_id':{'enum':allowed},'suggestion':{'type':'string','minLength':1,'maxLength':512}},
                ('commitment_id',)), observe)
    ctx.checkpoint_only.add('workspace_observe')


def check_route(ctx, key, steps, branch, first):
    if key not in ctx.observed:
        return
    scans = [s for s in steps.values() if s['tool']=='workspace_observe']
    if (len(scans)!=1 or scans[0]['arguments']['commitment_id']!=key
            or scans[0]['id'] not in branch['after'] or not set(scans[0]['checks']) <= set(first)):
        raise ValueError('Require one scoped observation immediately before branch preparation')


def recheck(ctx, key, steps, records):
    if key not in ctx.observed:
        return None
    scan, = [s for s in steps.values() if s['tool']=='workspace_observe']
    record = records[scan['id']]
    current = ctx.tools['workspace_observe'][1](**scan['arguments'])
    if record['status'] != 'PASS' or digest(current) != record.get('observation_sha256'):
        raise ValueError('Workspace evidence stale. Recheck sources.')
    return current
