"""Optional four-component goal/subgoal version policy, independent of publishing."""
import re, hashlib
VERSION_PATTERN = r"[0-9]+(?:\.[0-9]+){3}"

def canonical_sha(value):
    import json
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def release_base(version):
    """A three-component package baseline starts at subgoal zero."""
    if re.fullmatch(r'[0-9]+(?:\.[0-9]+){2}', version):
        return version + '.0'
    return version


def next_milestone(base, target):
    base = release_base(base)
    if not re.fullmatch(VERSION_PATTERN, base):
        raise ValueError('Invalid release baseline')
    a,b,major,minor=map(int,base.split('.'))
    if type(target) is not int or target not in (major,major+1):
        raise ValueError('Goal major must continue current goal or start next goal')
    return f'{a}.{b}.{target}', minor+1 if target==major else 0


def goal_versions(base, contract):
    plan=contract.get('release')
    if plan is None:
        return None
    base = release_base(base)
    if plan['base_version']!=base:
        raise ValueError('Release plan must name the current baseline')
    prefix,first = next_milestone(base, plan['major'])
    ids={r['id'] for r in contract['requirements']}
    machine={r['id'] for r in contract['requirements'] if r['mode']=='check'}
    mapped=set(); rows=[]
    for offset,m in enumerate(plan['milestones']):
        keys=set(m['requirements'])
        if m['minor']!=first+offset or not keys or not keys<=ids or keys&mapped or not keys&machine:
            raise ValueError('Milestones must be consecutive, uniquely own requirements, and include a machine checkpoint')
        mapped|=keys
        rows.append({'version':f'{prefix}.{m["minor"]}', 'title':m['title'],'requirements':sorted(keys)})
    if mapped!=ids: raise ValueError('Release tree must account for every goal requirement')
    return {'base_version':base,'goal_version':f'{prefix}.0','goal':plan['goal'],'milestones':rows}


def goal_release_snapshot(base, contract, status):
    tree=goal_versions(base,contract)
    if tree is None: return None
    owners={r:m['version'] for m in tree['milestones'] for r in m['requirements']}
    graph=status['effective_dependencies']; steps=status['steps']; children=status['subgoals']
    checks=status['requirements']; node_versions={k:set() for k in graph}
    for k,record in steps.items():
        if k not in children:
            node_versions[k].update(owners[r] for r in record.get('checks',{}) if r in owners)
    # Waiting nodes have no observations yet: use the effective route's bindings.
    for k,ids in status.get('checkpoint_requirements',{}).items():
        if k in node_versions: node_versions[k].update(owners[r] for r in ids if r in owners)
    for _ in graph:
        for k,deps in graph.items():
            for d in deps: node_versions[d].update(node_versions[k])
    tree['checkpoints']=[{'id':k,'versions':sorted(node_versions[k]),'requires':graph[k], 'status':steps[k]['status'], 'observation_sha256':steps[k].get('observation_sha256'), 'child':children.get(k)} for k in sorted(graph)]
    for m in tree['milestones']:
        m['checks']={r:checks[r]['state'] for r in m['requirements']}
        related=[k for k in graph if m['version'] in node_versions[k]]
        m['disposition']='REVIEW_REQUIRED' if status['state'] in ('ACTIVE','CHECKPOINTS_SATISFIED','REVIEW_REQUIRED') and related and all(steps[k]['status']=='PASS' and steps[k].get('observation_sha256') for k in related) and all(v in ('PASS','REVIEW_REQUIRED') for v in m['checks'].values()) and not status['unresolved_dependencies'] and all(e['state']=='RESOLVED' for e in status['operational_events']) else 'PENDING_OR_HELD'
    snapshot={'contract':contract,'contract_sha256':canonical_sha(contract),'status':status,'tree':tree,'authority':'Operator review required; snapshot is not signed or independent acceptance evidence.'}
    return {**snapshot,'snapshot_sha256':canonical_sha(snapshot)}


