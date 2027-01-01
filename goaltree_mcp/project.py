"""Operator-owned TOML manifest: role-scoped files, JSON Schemas and roadmap goals.
No shell dispatch, remote schema fetching or code execution from project metadata.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tomllib
from jsonschema import Draft202012Validator
from . import observer, warnings
from .access import MAX_MANIFEST, ProjectFiles, checked_root, read_operator_file, source_limits
from .core import BaseContext, RPCError, IDENT, MAX_GOAL, MAX_SCHEMA, STR, digest, encode, obj, serve
from .dependency_health import package_key, validate_goal_map, planning_input
from .revision import Repository, current_build
from .versioning import VERSION_PATTERN, release_base, next_milestone
from .graph import dependency_order
from .rgano import Terrain, SOURCE_SUFFIXES, conversation_context


def checked_ids(values, label):
    if not isinstance(values, list) or any(not isinstance(v, str) or not IDENT.fullmatch(v) for v in values) or len(values) != len(set(values)):
        raise ValueError(f'Invalid or duplicate {label}')
    return values


class ProjectContext(BaseContext):
    """A usable standalone consumer for explicit local project data."""
    def __init__(self, manifest, role, contract=None, provider=None, *, allow_filesystem_root=False, workspace_root=None):
        manifest = Path(manifest).resolve(strict=True)
        if workspace_root is not None:
            ceiling = checked_root(workspace_root, allow_filesystem_root=allow_filesystem_root)
            if not manifest.is_relative_to(ceiling):
                raise ValueError('Manifest outside operator-selected workspace')
        self.files = ProjectFiles(manifest.parent, allow_filesystem_root=allow_filesystem_root)
        self.root = self.files.root
        self.manifest = manifest
        raw = self.files.read(manifest.name, MAX_MANIFEST)
        config = tomllib.loads(raw.decode('utf-8'))
        self.project = config['project']['name']
        self.config_sha256 = hashlib.sha256(raw).hexdigest()
        role_config = config['roles'][role]
        self.version_file = config['project'].get('version_file')
        self.changelog_file = config['project'].get('changelog_file')
        version = self.file_bytes(self.version_file).decode().strip() if self.version_file else config['project']['version']
        self.working_version = version
        if re.search(r'\.dev[0-9]+$', version) and 'development_base' in config['project']:
            version = config['project']['development_base']
        super().__init__(role,version,role_config.get('release_versions') is True)
        self.schemas = config.get('schemas',{})
        self.artifacts = config.get('artifacts',{})
        self.goals = config.get('goals',{})
        health_config = config.get('dependency_health', {})
        if (not isinstance(health_config, dict)
                or set(health_config) - {'goal_map_artifact', 'goal_packages'}):
            raise ValueError('Invalid dependency-health project configuration')
        configured_goal_packages = health_config.get('goal_packages', {})
        if not isinstance(configured_goal_packages, dict):
            raise ValueError('Invalid dependency-health goal package mapping')
        for data,label in [(self.schemas,'schema IDs'),(self.artifacts,'artifact IDs'),(self.goals,'goal IDs')]: checked_ids(list(data),label)
        self.visible_schemas=set(checked_ids(role_config.get('schemas',[]),'role schemas'))
        self.visible_artifacts=set(checked_ids(role_config.get('artifacts',[]),'role artifacts'))
        self.visible_goals=set(checked_ids(role_config.get('goals',[]),'role goals'))
        for allowed,available in [(self.visible_schemas,self.schemas),(self.visible_artifacts,self.artifacts),(self.visible_goals,self.goals)]:
            if not allowed<=available.keys(): raise ValueError('Role references unknown project item')
        self.schema_graph={k:checked_ids(v.get('requires',[]),'schema prerequisites') for k,v in self.schemas.items()}
        versions = [g['branch_version'] for g in self.goals.values() if 'branch_version' in g]
        if not all(isinstance(v,str) for v in versions) or len(set(versions)) != len(versions):
            raise ValueError('Each goal branch needs a distinct branch version')
        self.goal_graph={k:checked_ids(v.get('requires',[]),'goal prerequisites') for k,v in self.goals.items()}
        dependency_order(self.schema_graph); dependency_order(self.goal_graph)
        for visible, graph in [(self.visible_schemas,self.schema_graph),(self.visible_goals,self.goal_graph)]:
            if any(not set(graph[k])<=visible for k in visible): raise ValueError('Role lacks declared prerequisite context')
        self.schema_defs={}
        for k in sorted(self.visible_schemas):
            raw=self.file_bytes(self.schemas[k]['file'], MAX_SCHEMA)
            definition=json.loads(raw); encode(definition)
            self.guard_schema(definition); Draft202012Validator.check_schema(definition)
            self.schema_defs[k]={'schema':definition,'source':self.schemas[k]['file'],'sha256':hashlib.sha256(raw).hexdigest()}
        self.schema_digests={}
        for k in dependency_order(self.schema_graph):
            if k in self.visible_schemas:
                self.schema_digests[k]=digest([self.schema_defs[k],[[d,self.schema_digests[d]] for d in sorted(self.schema_graph[k])]])
        self.roadmap_revision=digest({k:self.goals[k] for k in sorted(self.visible_goals)})
        self.add('project_state','Read actual project baseline and changelog identity.',obj(),self.project_state)
        self.add('roadmap_start','Read project state, the role-scoped goal tree, and current journey disposition. Does not dispatch or approve work.',obj(),self.roadmap_start)
        self.add('schema_context','Read a project-owned schema and its declared prerequisites.',obj({'profile':STR},('profile',)),self.profile)
        self.add('commitment_context','Read project roadmap goal and prerequisites. Acceptance checks require recorded CLOSED status, not independent product qualification.',obj({'commitment_id':STR,'mode':{'enum':['context','acceptance'],'default':'context'}},('commitment_id',)),self.commitment)
        self.add('artifact_read','Read an operator-allowlisted text artifact, including its current SHA-256.',obj({'artifact':STR,'start':{'type':'integer','minimum':1},'count':{'type':'integer','minimum':1,'maximum':150}},('artifact',)),self.artifact_read)
        self.add('schema_ingest','Ingest a self-contained external JSON Schema in this session.',obj({'name':STR,'source':{'type':'string','minLength':1,'maxLength':512},'schema':{'type':'object'}},('name','source','schema')),self.ingest)
        self.add('schema_validate','Validate an instance against an ingested schema; does not validate application behavior.',obj({'name':STR,'instance':{}},('name','instance')),self.validate)
        self.add('project_schema_validate','Validate an instance against a role-visible project schema.',obj({'profile':STR,'instance':{}},('profile','instance')),self.project_schema_validate)
        self.source_limits=source_limits(config.get('source_limits'))
        self.terrain=Terrain({k:self.artifacts[k]['file'] for k in sorted(self.visible_artifacts) if self.artifacts[k].get('kind')=='source' or Path(self.artifacts[k]['file']).suffix in SOURCE_SUFFIXES},self.file_bytes,limits=config.get('source_limits'))
        self.goal_artifacts={k:checked_ids(self.goals[k].get('artifacts',[]),'goal artifacts') for k in self.visible_goals}
        if any(not set(v)<=self.visible_artifacts for v in self.goal_artifacts.values()):
            raise ValueError('Goal artifact outside role or unknown')
        # Non-source context remains declared and visible; never make a lockfile
        # or a review document pretend to be compilable source.
        self.goal_sources={k:[a for a in v if a in self.terrain.paths] for k,v in self.goal_artifacts.items()}
        self.warning_config = warnings.configuration(self.goals, self.visible_goals, self.visible_artifacts, self.goal_sources, self.artifacts, config.get('warning_policy'))
        self.local_dependency_goal_map={}
        for goal_id, packages in configured_goal_packages.items():
            if goal_id not in self.goals or not isinstance(packages, list):
                raise ValueError('Dependency-health mapping references an unknown goal')
            if any(package_key(package) != package for package in packages) or len(packages) != len(set(packages)):
                raise ValueError('Dependency-health packages must be unique canonical package URLs')
        for goal_id in self.visible_goals:
            packages = configured_goal_packages.get(goal_id, [])
            self.local_dependency_goal_map[goal_id] = {
                'requires': self.goal_graph[goal_id],
                'dependency_packages': packages,
                'artifacts': [self.artifacts[key]['file'] for key in self.goal_artifacts[goal_id]],
                'status': self.goals[goal_id].get('status', 'UNKNOWN'),
                'description': self.goals[goal_id].get('description', ''),
            }
        self.health_plan = None
        self.dependency_health_goal_map = None
        self.dependency_health_map_source = None
        self.dependency_health_map_sha256 = None
        map_artifact = health_config.get('goal_map_artifact')
        if map_artifact is not None:
            if not isinstance(map_artifact, str) or map_artifact not in self.visible_artifacts:
                raise ValueError('Dependency-health goal map must be a role-visible artifact')
            try:
                self.dependency_health_map_source = self.artifacts[map_artifact]['file']
                goal_map_bytes = self.file_bytes(self.dependency_health_map_source)
                self.dependency_health_goal_map = validate_goal_map(json.loads(goal_map_bytes))
                self.dependency_health_map_sha256 = hashlib.sha256(goal_map_bytes).hexdigest()
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                raise ValueError('Invalid dependency-health goal map artifact') from error
        if self.terrain.paths: self.terrain.register(self)
        self.conversations={k:self.artifacts[k]['file'] for k in self.visible_artifacts if self.artifacts[k].get('kind')=='conversation'}
        if self.conversations:
            self.add('rgano_process_conversation','Compare code blocks from an explicitly allowed historical JSON conversation against current role-scoped source.',obj({'artifact':STR},('artifact',)),self.process_conversation)
        observer.register(self, provider if role_config.get('observe_workspace') is True else None)
        self.read_only_tools=set(self.tools)-{'schema_ingest'}
        if role_config.get('prepare_branches') is True:
            self.checkpoint_only.add('branch_prepare')
            fields = dict(commitment_id={'enum': sorted(self.visible_goals)}, worktree=STR,
                          base_branch=STR, base_commit=STR, dependencies={'type':'object'})
            self.add('branch_prepare', 'Checkpoint only. Create or verify the exact local goal ref without checkout.',
                     obj(fields, tuple(fields)), self.prepare_branch)
        self.managed_tools=set(self.tools)
        self.dependency_tools={'schema_context','commitment_context'} | ({'rgano_analyze_file'} if self.terrain.paths else set()) | ({'dependency_health_query'} if 'dependency_health_query' in self.tools else set())
        self.bind_goal(contract)

    def file_bytes(self, relative, max_size=512*1024):
        return self.files.read(relative, max_size)

    def project_state(self):
        current=self.file_bytes(self.version_file).decode().strip() if self.version_file else self.working_version
        if current!=self.working_version or hashlib.sha256(self.file_bytes(self.manifest.name, MAX_MANIFEST)).hexdigest()!=self.config_sha256: raise ValueError('Project baseline changed; reopen session')
        out={'project':self.project,'version':current,'role':self.role,'manifest_sha256':self.config_sha256,'source_limits':self.source_limits.copy()}
        if 'branch_prepare' in self.tools:
            out['recorded_version'] = self.base_version
            out['release_base'] = release_base(self.base_version)
            out['version_gate'] = ('RELEASE_DISABLED' if not self.release_enabled else
                                   'PLAN_BOUND' if self.goal and self.goal.release_tree else
                                   'PLAN_REQUIRED' if re.fullmatch(VERSION_PATTERN, out['release_base']) else
                                   'INVALID_RELEASE_BASE')
        build = current_build(self.root, self.goals)
        if build:
            if build['goal'] in self.visible_goals:
                out['build'] = build
                if 'release_base' in out and self.goals[build['goal']].get('release_predecessor'):
                    try:
                        out['accepted_predecessor'] = self.predecessor(build['goal'])
                        out['release_base'] = out['accepted_predecessor']['branch_version']
                    except (ValueError, OSError, KeyError):
                        out.update(version_gate='UNVERIFIED_PREDECESSOR', release_base=None)
            if current != build['branch_version']:
                out['version'] = build['development_version']
        if self.changelog_file:
            out['changelog_sha256']=hashlib.sha256(self.file_bytes(self.changelog_file)).hexdigest()
        return out

    def load_health_snapshot(self, repository, path, checksum):
        if 'workspace_observe' not in self.tools:
            raise ValueError('Snapshot requires a role-visible observer')
        raw = read_operator_file(path, 2*1024*1024)
        if len(raw) > 2*1024*1024 or hashlib.sha256(raw).hexdigest() != checksum:
            raise ValueError('Invalid dependency snapshot size or SHA-256')
        try:
            data = json.loads(raw)
            if not isinstance(data['captured_at'], str) or not data['captured_at']:
                raise ValueError()
            self.health_plan = planning_input(data['result'], repository, self.local_dependency_goal_map,
                                              self.config_sha256, data['local_goal_manifest_sha256'],
                                              captured_at=data['captured_at'])
            self.health_plan['snapshot_sha256'] = checksum
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise ValueError('Invalid dependency snapshot') from None

    def roadmap_start(self):
        project = self.project_state()
        snapshot = self.warning_snapshot()
        graph = self.effective_graph(snapshot)
        result = {'project':project,'goals':[self.commitment(k, _warning_snapshot=snapshot) for k in sorted(graph)],'dependency_order':list(dependency_order(graph)),'active_goal':self.goal.status() if self.goal else None,'terrain':self.terrain.boundaries() if self.terrain.paths else None,'basis':'Current project files, effective warning prerequisites and operator-defined roadmap; statuses are not independent certification.'}
        if self.warning_config:
            result['warning_prerequisites'] = {'reports': snapshot[0], 'todos': list(snapshot[1].values())}

        if self.health_plan is not None:
            result['dependency_health'] = self.health_plan
        return result

    def process_conversation(self,artifact):
        if artifact not in self.conversations: raise ValueError('Conversation outside role or unknown')
        return conversation_context(self.file_bytes(self.conversations[artifact],512*1024),self.terrain)

    def planning_context(self,plans):
        return self.goal_planning_context(None,plans)

    def goal_planning_context(self,goal,plans):
        terrain = self.terrain.route_context(plans,self.goal_sources,goal) if self.terrain.paths else None
        if self.health_plan is None and self.policy_plan is None and not self.warning_config:
            return terrain
        self.project_state()
        targets = {s['arguments'].get('commitment_id') for p in plans for s in p['steps']
                   if s['tool'] in ('commitment_context','workspace_observe','branch_prepare')}
        if goal in self.visible_goals: targets.add(goal)
        result = dict(terrain or {})
        if self.warning_config:
            reports, todos = self.warning_snapshot()
            relevant = {k for k in targets if k in self.visible_goals}
            for k in list(relevant):
                relevant.update(self.prerequisite_order(k))
            result['warning_prerequisites'] = {
                'reports': {k:v for k,v in reports.items() if k in relevant},
                'todos': [t for t in todos.values() if set(t['parents']) & relevant],
            }
        if self.health_plan is not None:
            result.update(dependency_health=self.health_plan['state'],
                          priority_inputs=[r for r in self.health_plan['ranked'] if r['goal'] in targets])
        if self.policy_plan is not None:
            # Keep the finding-to-goal relationship tied to the actual bytes.
            # A changed file or missing path invalidates the prior priorities.
            plan = self.policy_plan
            try:
                current = {p:hashlib.sha256(self.file_bytes(p,self.source_limits['max_file_bytes'])).hexdigest()
                           for p in plan['hashes']}
            except (OSError,ValueError):
                current = {}
            if plan['manifest_sha256'] != self.config_sha256 or current != plan['hashes']:
                result.update(policy_state='STALE_OBSERVATION', policy_inputs=[])
            else:
                findings = plan['result']
                result.update(policy_state=findings['disposition'],
                              policy_sha256=findings['policy_sha256'],
                              policy_inputs=[r for r in findings['ranked'] if r['goal'] in targets])
        return result

    def profile(self,profile):
        if profile not in self.visible_schemas: raise ValueError('Schema outside role or unknown')
        data=self.schema_defs[profile]
        if hashlib.sha256(self.file_bytes(data['source'],MAX_SCHEMA)).hexdigest()!=data['sha256']: raise ValueError('Schema changed; reopen session')
        return {'profile':profile,**data,'requires':self.schema_graph[profile],'definition_sha256':self.schema_digests[profile],'basis':'Project-owned schema; not runtime qualification'}

    def warning_snapshot(self):
        return warnings.warning_snapshot(self.warning_config, self.file_bytes)

    def effective_graph(self, snapshot):
        reports, todos = snapshot
        graph = {k: list(self.goal_graph[k]) + list(reports.get(k, {}).get('requires', []))
                 for k in sorted(self.visible_goals)}
        if any(k in self.goals for k in todos):
            raise ValueError('Warning prerequisite identity collides with operator goal')
        graph.update({k: [] for k in todos})
        return graph

    def effective_status(self, key, snapshot):
        status = self.goals[key].get('status','OPEN')
        if status == 'CLOSED':
            reports, _ = snapshot
            if any(reports.get(k, {}).get('requires') for k in [*self.prerequisite_order(key),key]):
                return 'PARTIAL'
        return status

    def commitment(self,commitment_id,mode='context',*,_warning_snapshot=None):
        self.project_state()
        snapshot = self.warning_snapshot() if _warning_snapshot is None else _warning_snapshot
        reports, todos = snapshot
        graph = self.effective_graph(snapshot)
        if commitment_id in todos:
            t = todos[commitment_id]
            return {'commitment_id':commitment_id,'description':t['description'],'status':'OPEN',
                    'recorded_status':None,'requires':[],'mode':mode,'revision':self.roadmap_revision,
                    'kind':t['kind'],'actionable':True,'warning_todo':t,'git':None,
                    'gates':{'order':[],'prerequisites':{},'local_checks':{},'blockers':[],
                             'basis':'Actionable warning prerequisite; resolve source and refresh evidence.'},
                    'basis':'Source-bound warning todo, not a Git release goal or execution authorization'}
        if commitment_id not in self.visible_goals: raise ValueError('Goal outside role or unknown')
        g=self.goals[commitment_id]
        try:
            git = Repository(self.root).inspect(commitment_id, self.goal_graph[commitment_id])
        except (OSError, ValueError):
            git = None
        origin = g.get('branch_base_commit', g.get('release_base_commit'))
        if git and origin and 'branch_version' in g and git['goal_commit']:
            try:
                git['build'] = Repository(self.root).build(g['branch_version'], origin, git['goal_commit'])
            except (OSError, ValueError):
                git['build'] = None
        gates = self.gates(commitment_id, snapshot)
        if 'release_major' in g and self.release_enabled:
            try:
                baseline = self.release_baseline(commitment_id)
                prefix, minor = next_milestone(baseline, g['release_major'])
                gates['release_base'] = release_base(baseline)
            except (OSError, ValueError, KeyError):
                gates['blockers'].append('Unverified predecessor')
                prefix, minor = None, None
            gates['planned'] = None if prefix is None else {'goal_version':prefix+'.0', 'next_milestone':f'{prefix}.{minor}',
                                'disposition':'PENDING_OR_HELD' if gates['blockers'] else 'PLAN_ONLY'}
            base = g.get('release_base_commit')
            if git and git['goal_commit'] and base and re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', base):
                try:
                    gates['candidate'] = self.changes(Repository(self.root),base,git['goal_commit'])
                except (ValueError, OSError):
                    gates['candidate'] = None
        result = {'gates':gates,'git':git,'commitment_id':commitment_id,'description':g['description'],'status':self.effective_status(commitment_id,snapshot),'requires':graph[commitment_id],'mode':mode,'revision':self.roadmap_revision,'basis':'Operator-maintained roadmap, not independent acceptance'}

        if type(g.get('priority')) is int:
            result['priority'] = g['priority']
        result['declared_artifacts'] = self.goal_artifacts[commitment_id].copy()
        result['source_artifacts'] = self.goal_sources[commitment_id].copy()
        result['context_artifacts'] = [a for a in self.goal_artifacts[commitment_id] if a not in self.terrain.paths]
        if self.warning_config:
            result['recorded_status'] = g.get('status','OPEN')
            result['warning_gate'] = reports.get(commitment_id, {'state':'NOT_ENROLLED','requires':[]})
        if mode == 'context' and self.health_plan is not None:
            for entry in self.health_plan['ranked']:
                if entry['goal'] == commitment_id:
                    result['priority_input'] = entry
                    break
        return result

    def local_checks(self, key):
        """Match declared Loom receipts only against role-visible artifact bytes."""
        allowed = {self.artifacts[k]['file'] for k in self.visible_artifacts}
        results = {}
        for check, artifact in self.goals[key].get('loom_checks', {}).items():
            results[check] = 'RECHECK_REQUIRED'
            if artifact not in self.visible_artifacts:
                continue
            try:
                rows = json.loads(self.file_bytes(self.artifacts[artifact]['file']))
                row, = [r for r in rows if r['id'] == check and key in r['goals']]
                if not isinstance(row['goals'], list):
                    continue
                inputs = row['inputs']
                if (isinstance(inputs, dict) and inputs and inputs.keys() <= allowed
                        and row['verification_log'].strip()
                        and hashlib.sha256(row['verification_log'].encode()).hexdigest() == row['log_sha256']
                        and all(hashlib.sha256(self.file_bytes(path)).hexdigest() == sha
                                for path, sha in inputs.items())):
                    results[check] = 'HASHES_MATCH'
            except (OSError, TypeError, AttributeError, ValueError, KeyError, RecursionError):
                pass
        return results

    def gates(self, key, snapshot=None):
        snapshot = self.warning_snapshot() if snapshot is None else snapshot
        reports, todos = snapshot
        required = self.prerequisite_order(key)
        statuses = {k:self.effective_status(k,snapshot) for k in required}
        local = {k:self.local_checks(k) for k in [*required,key]}
        blockers = [k for k in required if statuses[k] != 'CLOSED']
        blockers.extend(k+'/'+check for k,rows in local.items() for check,state in rows.items()
                        if state != 'HASHES_MATCH')
        dynamic = sorted({todo for k in [*required,key] for todo in reports.get(k, {}).get('requires',[])})
        statuses.update({todo:'OPEN' for todo in dynamic})
        blockers.extend(dynamic)
        result = {'order':dynamic + required, 'prerequisites':statuses, 'local_checks':local,
                  'blockers':blockers, 'basis':'Recorded status, receipt integrity and effective warning prerequisites. Independent review required.'}
        if self.warning_config:
            result['warning_prerequisites'] = dynamic
            result['warning_reports'] = {k:reports[k] for k in [*required,key] if k in reports}
        return result

    def completion_issue(self, goal):
        # Warnings don't prevent executing the work required to fix them.
        # Gate only completion/review of this declared destination and its prerequisites.
        key = goal.contract['goal']
        if key not in self.visible_goals:
            return None, []
        snapshot = self.warning_snapshot()
        reports, todos = snapshot
        active = sorted({todo for k in [*self.prerequisite_order(key), key]
                         for todo in reports.get(k, {}).get('requires', [])})
        if not active:
            return None, []
        return 'Unresolved warning prerequisite todos; fix sources and refresh scoped evidence.', [todos[k] for k in active]

    def prerequisite_order(self, key):
        needed = {key}
        order = dependency_order(self.goal_graph)
        for node in reversed(order):
            if node in needed:
                needed.update(self.goal_graph[node])
        return [node for node in order if node in needed and node != key]

    def predecessor(self, key):
        """Verify the accepted integration commit separately from the last publication."""
        if key not in self.visible_goals:
            return None
        item = self.goals[key]
        parent = item.get('release_predecessor')
        if parent is None:
            return None
        pin = item['release_base_commit']
        if parent not in self.goal_graph[key] or not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', pin):
            raise ValueError('Invalid release predecessor')
        repo = Repository(self.root)
        if repo.resolve('goal/'+parent)[1] != pin:
            raise ValueError('Predecessor ref changed')
        previous = tomllib.loads(repo.blob(pin, self.manifest.name))
        source = previous['goals'][parent]
        if (source != self.goals[parent] or source.get('status') != 'CLOSED'
                or previous['project']['name'] != self.project
                or previous['project'].get('development_base') != self.base_version
                or previous['project'].get('version_file') != self.version_file
                or not self.version_file):
            raise ValueError('Predecessor acceptance or project identity changed')
        origin = source.get('branch_base_commit', source.get('release_base_commit'))
        build = repo.build(source['branch_version'], origin, pin)
        if repo.blob(pin, self.version_file).strip() != build['development_version']:
            raise ValueError('Invalid predecessor development stamp')
        return build

    def release_baseline(self, key):
        predecessor = self.predecessor(key)
        return predecessor['branch_version'] if predecessor else self.base_version

    def validate_route(self, goal, steps, order):
        if 'branch_prepare' not in self.tools:
            if goal.release_tree and goal.contract['goal'] in self.observed:
                raise ValueError('Observed release requires branch authority')
            return
        actions = [s for s in steps.values() if s['tool'] == 'branch_prepare']
        if not actions and not goal.release_tree:
            return
        key = goal.contract['goal']
        if (not goal.release_tree or len(actions) != 1 or key not in self.visible_goals
                or actions[0]['arguments']['commitment_id'] != key):
            raise ValueError('Require a release plan and one branch checkpoint for the exact visible goal')
        declaration = self.goals[key]
        if ('release_major' in declaration and declaration['release_major'] != goal.contract['release']['major']
                or 'release_base_commit' in declaration
                and declaration['release_base_commit'] != actions[0]['arguments']['base_commit']):
            raise ValueError('Release plan differs from declared goal or base commit')
        planned = goal.release_tree['milestones'][0]['version']
        if (declaration.get('branch_version', planned) != planned or
                any(k != key and g.get('branch_version') == planned for k,g in self.goals.items())):
            raise ValueError('Next milestone must match this branch and have a unique version')
        if (self.working_version != self.base_version and
                not re.fullmatch(re.escape(planned) + r'\.dev[0-9]+',
                                 self.working_version)):
            raise ValueError('Development version differs from next milestone')
        first = goal.release_tree['milestones'][0]['requirements']
        observer.check_route(self, key, steps, actions[0], first)
        if (not set(actions[0]['checks']) <= set(first)
                or not any(goal.requirements[k]['mode'] == 'operator_review' for k in first)):
            raise ValueError('Next milestone requires branch checks and independent review')
        # Every alternative and hybrid must preserve ordered acceptance, even
        # when optional discovery of additional context is disabled.
        accepted = {}
        for node in order:
            step = steps[node]
            prior = set().union(*(accepted[d] for d in step['after']))
            accepted[node] = prior
            if step['tool'] == 'commitment_context' and step['arguments'].get('mode') == 'acceptance':
                target = step['arguments']['commitment_id']
                if target in self.visible_goals and set(self.goal_graph[target]) <= prior:
                    prior.add(target)
        gate = actions[0]
        if key in self.observed:
            gate = next(s for s in steps.values() if s['tool']=='workspace_observe')
        missing = set(self.prerequisite_order(key)) - accepted[gate['id']]
        if missing:
            raise ValueError('Missing ordered acceptance checkpoints: ' + ', '.join(sorted(missing)))

    def changes(self, repo, base, tip):
        repo.git('merge-base', '--is-ancestor', base, tip)
        paths = repo.git('diff', '--no-ext-diff', '--no-textconv', '--no-renames',
                         '--name-only', '-z', base, tip, '--')
        changed = paths.rstrip('\0').split('\0') if paths else []
        allowed = {self.artifacts[k]['file'] for k in self.visible_artifacts}
        visible = [path for path in changed if path in allowed]
        return dict(base_commit=base, candidate_commit=tip, changed_paths=visible,
                    changed_count=len(changed), changed_paths_sha256=digest(changed))

    def evidence_issue(self, goal):
        for node, step in goal.nodes.items():
            if step['tool'] != 'workspace_observe' or goal.steps[node]['status'] != 'PASS':
                continue
            observed = goal.observations.get(node, {}).get('source_hashes', {})
            # Paths come exclusively from role-visible project artifacts.
            key = step['arguments']['commitment_id']
            try:
                files = [self.artifacts[k]['file'] for k in self.observed[key]]
                hashes = {p: hashlib.sha256(self.file_bytes(p,self.source_limits['max_file_bytes'])).hexdigest() for p in files}
                if hashes == observed:
                    continue
            except (OSError, ValueError):
                pass
            return 'Workspace evidence stale. Recheck sources under a new route.'

    def release_evidence(self, goal):
        if 'branch_prepare' not in self.tools:
            return None
        key = goal.contract['goal']
        gates = self.gates(key)
        evidence = {'manifest_sha256': self.config_sha256, 'gates': gates, 'blockers': list(gates['blockers'])}
        branch = next((k for k,s in goal.nodes.items() if s['tool']=='branch_prepare'), None)
        receipt = goal.observations.get(branch)
        if not receipt or goal.steps[branch]['status'] != 'PASS':
            evidence['blockers'].append('Branch checkpoint pending')
            return evidence
        self.project_state()
        evidence['branch'] = receipt
        if key in self.observed:
            try:
                evidence['workspace'] = observer.recheck(self,key,goal.nodes,goal.steps)
            except (ValueError, OSError):
                evidence['blockers'].append('Workspace evidence stale or unavailable')
        try:
            repo = Repository(self.root)
            bound = goal.nodes[branch]['arguments']
            if self.predecessor(key) != receipt.get('predecessor'):
                raise ValueError('Predecessor changed')
            state = repo.verify(key, self.goal_graph[key], **{k:v for k,v in bound.items() if k!='commitment_id'})
            if (state['current_branch'] != state['goal_branch']
                    or state['commit'] != receipt['goal_commit']):
                raise ValueError('Candidate differs from observed branch')
            changes = self.changes(repo, receipt['base_commit'], state['commit'])
            evidence.update(changes)
            if not changes['changed_count']:
                evidence['blockers'].append('No candidate changes')
            elif len(changes['changed_paths']) != changes['changed_count']:
                evidence['blockers'].append('Candidate changes outside review scope')
        except (OSError, ValueError):
            evidence['blockers'].append('Recheck clean candidate, base and dependency refs')
        return evidence

    def prepare_branch(self, commitment_id, **binding):
        if (not self.goal or not self.goal.release_tree or self.goal.contract['goal'] != commitment_id
                or commitment_id not in self.visible_goals):
            raise ValueError('Requires an approved versioned contract for this exact goal')
        self.project_state()
        snapshot = self.warning_snapshot()
        gates = self.gates(commitment_id, snapshot)
        own_warnings = set(snapshot[0].get(commitment_id, {}).get('requires', []))
        prerequisite_warnings = {t for k in self.prerequisite_order(commitment_id)
                                 for t in snapshot[0].get(k, {}).get('requires', [])}
        working_blockers = [b for b in gates['blockers'] if b not in own_warnings - prerequisite_warnings]
        if working_blockers:
            raise ValueError('Unresolved gates: ' + ', '.join(working_blockers))
        repo = Repository(self.root)
        observer.recheck(self,commitment_id,self.goal.nodes,self.goal.steps)
        self.verify_base(repo, binding['base_commit'], commitment_id)
        declaration = self.goals[commitment_id]
        origin = declaration.get('branch_base_commit', binding['base_commit'])
        version = declaration.get('branch_version', self.goal.release_tree['milestones'][0]['version'])
        tip = repo.tip('goal/' + commitment_id) or binding['base_commit']
        build = repo.build(version, origin, tip)
        receipt = repo.prepare(commitment_id, self.goal_graph[commitment_id], **binding)
        if receipt['goal_commit'] != tip:
            raise ValueError('Branch changed while preparing version')
        receipt['build'] = build
        receipt['predecessor'] = self.predecessor(commitment_id)
        return {**receipt, 'recorded_version':self.base_version, 'base_version':release_base(self.goal.release_base),
                'next_milestone':self.goal.release_tree['milestones'][0]['version'],
                'contract_sha256':self.goal.sha, 'gates':gates}

    def verify_base(self, repo, base, key):
        previous = self.predecessor(key)
        if previous:
            if base != previous['commit']:
                raise ValueError('Base differs from accepted predecessor')
            return
        if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', base):
            raise ValueError('Expected full Git base commit')
        # Read only the same project files already authorized at startup.
        parent = tomllib.loads(repo.blob(base, self.manifest.name))['project']
        if parent['name'] != self.project or parent.get('version_file') != self.version_file:
            raise ValueError('Base project identity changed')
        version = repo.blob(base, self.version_file).strip() if self.version_file else parent['version']
        if version != self.base_version:
            raise ValueError('Release baseline differs from Git base')

    def artifact_read(self,artifact,start=1,count=100):
        if artifact not in self.visible_artifacts: raise ValueError('Artifact outside role or unknown')
        path=self.artifacts[artifact]['file']; raw=self.file_bytes(path); lines=raw.decode('utf-8').splitlines()
        return {'artifact':artifact,'path':path,'sha256':hashlib.sha256(raw).hexdigest(),'total_lines':len(lines),'lines':[{'line':i,'text':s[:2000]} for i,s in enumerate(lines[start-1:start-1+count],start)]}

    def project_schema_validate(self,profile,instance):
        schema=self.profile(profile)
        if len(encode(instance).encode())>MAX_SCHEMA: raise ValueError('Instance size limit')
        errors=[]
        for err in Draft202012Validator(schema['schema']).iter_errors(instance):
            errors.append({'path':list(err.absolute_path),'rule':err.validator,'message':err.message[:500]})
            if len(errors)>=20: break
        return {'valid':not errors,'errors':errors,'definition_sha256':schema['definition_sha256'],'basis':'Schema conformance only'}

    def dependencies_for(self,step,result,goal):
        tool=step['tool']
        if tool=='rgano_analyze_file':
            expected=self.terrain.analyze(**step['arguments'])
            if result!=expected: raise ValueError('Source terrain changed during checkpoint')
            return [(d,{'artifact':d,'expand':False}) for d in expected['dependency_context']] if expected['expand'] else []
        if tool=='schema_context':
            p=step['arguments']['profile']; expected=self.profile(p)
            if result!=expected: raise ValueError('Schema identity changed')
            return [(d,{'profile':d}) for d in expected['requires']]
        if tool=='commitment_context':
            p=step['arguments']['commitment_id']; mode=step['arguments'].get('mode','context'); expected=self.commitment(p,mode)
            if result!=expected: raise ValueError('Roadmap identity changed')
            # An explicit predecessor already executed under this contract.
            # Do not dispatch it again as an optional discovered checkpoint.
            prior = set(step['after'])
            for node in reversed(dependency_order(goal.graph())):
                if node in prior:
                    prior.update(goal.nodes[node]['after'])
            completed = [goal.nodes[node]['arguments'] for node in prior
                         if goal.nodes[node]['tool']=='commitment_context'
                         and goal.steps[node]['status']=='PASS']
            return [(d,{'commitment_id':d,'mode':mode}) for d in expected['requires']
                    if {'commitment_id':d,'mode':mode} not in completed]
        return None

    def dependency_check(self,step,result):
        if step['tool']=='rgano_analyze_file':
            expected=self.terrain.analyze(**step['arguments'])
            parent_hashes={v['terrain_sha256'] for k,v in self.goal.observations.items() if 'terrain_sha256' in v and k in self.goal.nodes and self.goal.nodes[k]['tool']=='rgano_analyze_file'} if self.goal else set()
            ok=result==expected and (not parent_hashes or parent_hashes=={result['terrain_sha256']}) and result['source']['parse']!='python_syntax_error'
            return {'state':'PASS' if ok else 'UNKNOWN','basis':'Source dependency context retrieved; no functionality claimed'}
        if step['tool']=='schema_context': return {'state':'PASS' if result==self.profile(step['arguments']['profile']) else 'FAIL','basis':'Schema context retrieved'}
        mode=step['arguments'].get('mode','context'); status=result['status']
        return {'state':'PASS' if mode=='context' or (status=='CLOSED' and not result['gates']['blockers']) else 'UNKNOWN','recorded_status':status,'basis':'Recorded roadmap only'}

    def qualify_checks(self,step,result,checks):
        if step['tool']=='rgano_analyze_file' and result['source']['parse']=='python_syntax_error':
            return {k:{'state':'UNKNOWN','reason':'Python source could not be parsed'} for k in checks}
        if step['tool']=='commitment_context' and step['arguments'].get('mode')=='acceptance' and (result['status']!='CLOSED' or result['gates']['blockers']):
            return {k:{'state':'UNKNOWN','recorded_status':result['status'],'reason':'Goal or prerequisite gates unresolved','blockers':result['gates']['blockers']} for k in checks}
        return checks

    def role_context(self):
        return {**super().role_context(),'project':self.project,'version':self.project_state()['version'],'schemas':sorted(self.visible_schemas),'artifacts':sorted(self.visible_artifacts),'goals':sorted(self.visible_goals), 'file_access': {'backend': self.files.backend, 'filesystem_root_override': self.files.root_override}}

    def project_resources(self):
        rows=[{'uri':'goaltree://project/'+n,'name':n,'mimeType':'application/json'} for n in (('state','roadmap','terrain') if self.terrain.paths else ('state','roadmap'))]
        rows += [{'uri':'goaltree://schema/'+k,'name':k,'mimeType':'application/json'} for k in sorted(self.visible_schemas)]
        rows += [{'uri':'goaltree://artifact/'+k,'name':k,'mimeType':'application/json'} for k in sorted(self.visible_artifacts)]
        return rows

    def project_read(self,uri):
        if uri=='goaltree://project/state': return self.project_state()
        if uri=='goaltree://project/roadmap': return self.roadmap_start()
        if uri=='goaltree://project/terrain' and self.terrain.paths: return self.terrain.inspect()
        if uri.startswith('goaltree://schema/'): return self.profile(uri.removeprefix('goaltree://schema/'))
        if uri.startswith('goaltree://artifact/'): return self.artifact_read(uri.removeprefix('goaltree://artifact/'))
        raise RPCError(-32002,'Unknown resource')


def read_contract(path):
    if path is None: return None
    raw=read_operator_file(path, MAX_GOAL)
    if len(raw)>MAX_GOAL: raise ValueError('Goal contract size limit')
    value=json.loads(raw); encode(value)
    if not isinstance(value,dict): raise ValueError('Goal contract must be an object')
    return value


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project',type=Path,required=True,help='Trusted local TOML project manifest')
    p.add_argument('--role',required=True)
    p.add_argument('--allow-filesystem-root',action='store_true',help='Explicit operator override for a filesystem-wide project root; not recommended')
    p.add_argument('--workspace-root',type=Path,help='Optional trusted enclosing workspace boundary')
    p.add_argument('--observer',help='Trusted installed observer entry point')
    p.add_argument('--health-snapshot',nargs=3,metavar=('OWNER/REPO','FILE','SHA256'),
                   help='Attach a pinned historical query for offline planning')
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--resume-from',nargs=4,metavar=('REPO','COMMIT','PATH','SNAPSHOT_SHA256'),
                      help='Read-only preview of a pinned local Git snapshot')
    mode.add_argument('--goal-file',type=Path,help='Operator-approved immutable goal contract')
    args=p.parse_args(argv)
    try:
        ctx=ProjectContext(args.project,args.role,read_contract(args.goal_file),args.observer,allow_filesystem_root=args.allow_filesystem_root,workspace_root=args.workspace_root)
        if args.health_snapshot:
            if args.observer != 'goaltree':
                raise ValueError('Offline planning requires --observer goaltree')
            ctx.load_health_snapshot(*args.health_snapshot)
        if args.resume_from:
            from .resume import register
            register(ctx,*args.resume_from)
        serve(ctx)
    except (ValueError,KeyError,OSError) as e:
        print(str(e)[:500],file=sys.stderr);return 1
    return 0
