"""Shared goal engine and MCP stdio transport. Project integrations are injected."""
import hashlib, json, math, re, sys, time
from . import __version__
from .graph import dependency_order, missing_prerequisites
from .versioning import goal_versions, goal_release_snapshot

PROTOCOL = '2025-11-25'
VERSIONS = {PROTOCOL, '2025-06-18', '2025-03-26', '2024-11-05'}
IDENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
MAX_LINE = 1024 * 1024
MAX_SCHEMA = 65536
MAX_SCHEMAS = 32

def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))

def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()

def obj(properties=None, required=()):
    return {'type':'object','properties':properties or {},'required':list(required),'additionalProperties':False}

STR = {'type':'string','minLength':1,'maxLength':128}

class RPCError(Exception):
    def __init__(self, code, message):
        super().__init__(message); self.code=code


# Flight-style mission envelope: an operator-authored objective and requirements,
# alternate itineraries, bounded actions, explicit checkpoints and a hold state.
# No model-written approval, autonomous retry, execution loop or hardware action.
MAX_GOAL = 128 * 1024

def pointer(value, path):
    """RFC 6901 pointer; absence is not zero, false, or a successful check."""
    if path == '': return value
    if not isinstance(path,str) or not path.startswith('/') or re.search(r'~(?![01])',path):
        raise ValueError('Invalid JSON pointer')
    for token in path[1:].split('/'):
        token=token.replace('~1','/').replace('~0','~')
        if isinstance(value,dict) and token in value: value=value[token]
        elif isinstance(value,list) and re.fullmatch(r'0|[1-9][0-9]{0,8}',token) and int(token)<len(value): value=value[int(token)]
        else: raise KeyError(path)
    return value


def tri_check(value, rule):
    """Conservative three-valued check. All route predicates apply to ONE candidate."""
    try: actual=pointer(value,rule['path'])
    except KeyError: return {'state':'UNKNOWN','reason':'Required field absent'}
    if actual is None: return {'state':'UNKNOWN','reason':'Required field null'}
    op=rule['op']; expected=rule.get('value')
    if op=='any_all':
        if not isinstance(actual,list): return {'state':'UNKNOWN','reason':'Expected a candidate list'}
        uncertain=0
        for i,candidate in enumerate(actual):
            checks=[tri_check(candidate,r) for r in expected]
            if all(r['state']=='PASS' for r in checks): return {'state':'PASS','candidate_index':i,'checks':checks}
            if all(r['state']!='FAIL' for r in checks): uncertain+=1
        return {'state':'UNKNOWN' if uncertain else 'FAIL','candidates':len(actual),'unknown_candidates':uncertain,'reason':'No returned candidate satisfies all conditions together'}
    if op=='exists': return {'state':'PASS'}
    if op=='eq': ok=encode(actual)==encode(expected)
    else:
        if not isinstance(actual,(int,float)) or isinstance(actual,bool) or not isinstance(expected,(int,float)) or isinstance(expected,bool):
            return {'state':'UNKNOWN','reason':'Numeric comparison requires numbers'}
        ok=actual<=expected if op=='lte' else actual>=expected
    return {'state':'PASS' if ok else 'FAIL','actual':actual if isinstance(actual,(str,int,float,bool)) else {'sha256':digest(actual)}}


def validate_rule(rule, nested=False):
    if not isinstance(rule,dict) or set(rule)-{'path','op','value'} or not {'path','op'}<=rule.keys(): raise ValueError('Malformed requirement predicate')
    path=rule['path']; op=rule['op']
    if not isinstance(path,str) or len(path)>512 or (path and (not path.startswith('/') or re.search(r'~(?![01])',path))): raise ValueError('Invalid predicate pointer')
    if op not in ('exists','eq','lte','gte','any_all') or (nested and op=='any_all'): raise ValueError('Unknown or nested predicate operator')
    if op=='exists':
        if 'value' in rule: raise ValueError('exists does not take a value')
    elif 'value' not in rule: raise ValueError('Predicate needs value')
    elif op in ('lte','gte') and (type(rule['value']) not in (int,float) or not math.isfinite(rule['value'])): raise ValueError('Numeric predicate requires finite number')
    elif op=='any_all':
        if not isinstance(rule['value'],list) or not 1<=len(rule['value'])<=16: raise ValueError('any_all needs 1–16 candidate predicates')
        for child in rule['value']: validate_rule(child,True)


def goal_step_schema():
    text={'type':'string','minLength':1,'maxLength':2000}
    ident={'type':'string','pattern':r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'}
    return obj({'id':ident,'purpose':text,'tool':ident,'arguments':{'type':'object'},'after':{'type':'array','items':ident,'maxItems':24,'uniqueItems':True},'checks':{'type':'array','items':ident,'minItems':1,'maxItems':32,'uniqueItems':True}},('id','purpose','tool','arguments','after','checks'))

def goal_schema(role, release_enabled=False):
    text={'type':'string','minLength':1,'maxLength':2000}
    ident={'type':'string','pattern':r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'}
    req=obj({'id':ident,'description':text,'mode':{'enum':['check','operator_review']},'tool':ident,'predicate':{'type':'object'}},('id','description','mode'))
    step=goal_step_schema()
    plan=obj({'id':ident,'description':text,'tradeoffs':text,'steps':{'type':'array','items':step,'minItems':1,'maxItems':24}},('id','description','tradeoffs','steps'))
    schema=obj({'goal':text,'role':{'const':role},'requirements':{'type':'array','items':req,'minItems':1,'maxItems':32},'constraints':{'type':'array','items':text,'minItems':1,'maxItems':32},'max_actions':{'type':'integer','minimum':1,'maximum':48},'max_elapsed_s':{'type':'integer','minimum':1,'maximum':86400},'alternatives':{'type':'array','items':plan,'minItems':1,'maxItems':6},'no_alternative_reason':text,'allow_subgoals':{'type':'boolean','default':False,'description':'Operator permits bounded, role-scoped read-only dependency resolution from canonical schema and roadmap edges. Other discoveries require review.'},'allow_hybrid':{'type':'boolean','default':False,'description':'Operator permits registering combinations of exact approved checkpoint bindings and preserved dependencies within this session budget.'}},('goal','role','requirements','constraints','max_actions','max_elapsed_s','alternatives'))
    # An operator may approve recovery destinations without prescribing when a disruption occurs.
    recovery=obj({'id':ident,'kind':ident,'description':text,'tool':ident,'arguments':{'type':'object'},'predicate':{'type':'object'}},('id','kind','description','tool','arguments','predicate'))
    schema['properties']['contingencies']={'type':'array','items':recovery,'maxItems':12}
    milestone=obj({'minor':{'type':'integer','minimum':0,'maximum':9999},'title':text,'requirements':{'type':'array','items':ident,'minItems':1,'maxItems':32,'uniqueItems':True}},('minor','title','requirements'))
    if release_enabled:
        schema['properties']['release']=obj({'base_version':{'type':'string','pattern':r'^\d+\.\d+\.\d+\.\d+$'},'major':{'type':'integer','minimum':0,'maximum':9999},'goal':text,'milestones':{'type':'array','items':milestone,'minItems':1,'maxItems':32}},('base_version','major','goal','milestones'))
    return schema


class Goal:
    """Immutable local flight-plan contract; session state is separate from the contract."""
    def __init__(self,context,contract):
        self.context=context
        from jsonschema import Draft202012Validator
        schema=goal_schema(context.role, context.release_enabled)
        Draft202012Validator(schema).validate(contract)
        self.schema=schema; self.contract=contract; self.sha=digest(contract)
        self.release_base = context.release_baseline(contract['goal']) if 'release' in contract else context.base_version
        self.release_tree=goal_versions(self.release_base,contract)
        self.requirements={r['id']:r for r in contract['requirements']}
        if len(self.requirements)!=len(contract['requirements']): raise ValueError('Duplicate requirement IDs')
        required=set()
        for r in self.requirements.values():
            if r['mode']=='check':
                if r.get('tool') not in self.context.managed_tools or r.get('tool') not in context.tools or 'predicate' not in r: raise ValueError('Check must identify an available managed tool and predicate')
                validate_rule(r['predicate']); required.add(r['id'])
            elif 'tool' in r or 'predicate' in r: raise ValueError('Operator review cannot be satisfied by tool output')
        if not required: raise ValueError('At least one observable checkpoint is required')
        self.plans={p['id']:p for p in contract['alternatives']}
        if len(self.plans)!=len(contract['alternatives']): raise ValueError('Duplicate alternative IDs')
        if len(self.plans)==1 and not contract.get('no_alternative_reason'): raise ValueError('Provide competing alternatives or an explicit reason there is only one executable route')
        self.required=required
        self.approved_ids=frozenset(self.plans)
        self.derived={}
        for plan in self.plans.values(): self.validate_plan(plan)
        self.contingencies={r['id']:r for r in contract.get('contingencies',[])}
        if len(self.contingencies)!=len(contract.get('contingencies',[])): raise ValueError('Duplicate contingency IDs')
        for r in self.contingencies.values():
            if r['tool'] in self.context.checkpoint_only or r['tool'] not in self.context.managed_tools or r['tool'] not in context.tools or r['tool'] in context.dependency_tools:
                raise ValueError('Recovery needs a role-visible managed operation other than canonical dependency discovery')
            Draft202012Validator(context.tools[r['tool']][0]['inputSchema']).validate(r['arguments']); validate_rule(r['predicate'])
        self.events=[]; self.invalidated=[]
        self.selected=None; self.reason=None; self.steps={}; self.history=[]; self.used=0; self.started=time.monotonic(); self.state='UNSELECTED'; self.hold_reason=None; self.attempted=set(); self.nodes={}; self.subgoals={}; self.observations={}; self.unresolved=[]; self.roadmap_revision=None

    def validate_plan(self,plan):
        from jsonschema import Draft202012Validator
        Draft202012Validator(self.schema['properties']['alternatives']['items']).validate(plan)
        steps={s['id']:s for s in plan['steps']}
        if len(steps)!=len(plan['steps']) or len(steps)>self.contract['max_actions']: raise ValueError('Duplicate steps or plan exceeds action budget')
        mapped=[]
        for s in steps.values():
            if s['tool'] not in self.context.managed_tools or s['tool'] not in self.context.tools: raise ValueError('Step tool is outside role or managed interface')
            Draft202012Validator(self.context.tools[s['tool']][0]['inputSchema']).validate(s['arguments'])
            for check in s['checks']:
                if check not in self.required or self.requirements[check]['tool']!=s['tool']: raise ValueError('Requirement must match its actual tool')
                mapped.append(check)
        if len(mapped)!=len(set(mapped)) or set(mapped)!=self.required: raise ValueError('Every alternative must cover each machine-checkable requirement exactly once')
        order = dependency_order({k:s['after'] for k,s in steps.items()})
        self.context.validate_route(self, steps, order)
        return order

    @staticmethod
    def binding(step):
        # Labels/purpose are presentation; actual tool, exact arguments and check IDs bind execution.
        return digest([step['tool'],step['arguments'],sorted(step['checks'])])

    def plan_identity(self,plan):
        by_id={s['id']:self.binding(s) for s in plan['steps']}
        return digest(sorted((by_id[s['id']],sorted(by_id[d] for d in s['after'])) for s in plan['steps']))

    def summarize(self,p):
        order=self.validate_plan(p); graph={s['id']:s['after'] for s in p['steps']}; levels=[]; depth={}
        for k in order:
            level=max((depth[d]+1 for d in graph[k]),default=0);depth[k]=level
            while len(levels)<=level: levels.append([])
            levels[level].append(k)
        return {'id':p['id'],'description':p['description'],'tradeoffs':p['tradeoffs'],'actions':len(p['steps']),'dependency_levels':levels,'dependency_order':list(order),'tools':sorted({s['tool'] for s in p['steps']}),'requirements':sorted(self.requirements),'route_sha256':digest(p),'execution_identity':self.plan_identity(p),'origin':'operator_contract' if p['id'] in self.approved_ids else 'derived' if p['id'] in self.derived else 'proposal','disposition':'ATTEMPTED' if p['id'] in self.attempted else 'WITHIN_ACTION_BUDGET' if self.used+len(p['steps'])<=self.contract['max_actions'] else 'ACTION_BUDGET_EXCEEDED'}

    def release_snapshot(self):
        if self.release_tree is None: raise ValueError('No operator-defined release tree')
        status=self.status()
        status['checkpoint_requirements']={k:v['checks'] for k,v in self.nodes.items()}
        evidence = self.context.release_evidence(self)
        if evidence is not None:
            status['release_evidence'] = evidence
            if evidence['blockers']:
                status.update(state='HELD', hold_reason='Release evidence incomplete')
        return goal_release_snapshot(self.release_base,self.contract,status)

    def compare(self):
        return {'terrain':self.context.goal_planning_context(self.contract['goal'], list(self.plans.values())), 'release_tree':self.release_tree,'contract_sha256':self.sha,'alternatives':[self.summarize(p) for p in self.plans.values()],'active_route':{'id':self.selected,'effective_dependencies':self.graph(),'discovered_subgoals':len(self.subgoals),'remaining_known_dispatches':sum(s['status']=='WAITING' for s in self.steps.values()),'unresolved_dependencies':len(self.unresolved),'remaining_actions':self.contract['max_actions']-self.used} if self.selected else None,'basis':'Static alternatives and observed active dependency graph only; further discovered prerequisites, actual outcomes and elapsed costs remain unknown. No automatic selection.'}

    def customize(self,mode,route_id,description,tradeoffs,picks=None,steps=None,register=False):
        self.expire()
        if route_id in self.plans: raise ValueError('Route ID already exists')
        provenance=[]
        if mode=='hybrid':
            if not picks or steps is not None: raise ValueError('Hybrid requires picks, not custom steps')
            chosen=[]; aliases=set(); bindings={}
            for pick in picks:
                route=pick['route']; checkpoint=pick['step']; alias=pick['id']
                if route not in self.approved_ids: raise ValueError('Hybrid sources must be original approved alternatives')
                source=next((s for s in self.plans[route]['steps'] if s['id']==checkpoint),None)
                if source is None or alias in aliases: raise ValueError('Unknown source checkpoint or duplicate output ID')
                key=self.binding(source)
                if key in bindings: raise ValueError('Duplicate selected checkpoint binding')
                aliases.add(alias); bindings[key]=alias; chosen.append((pick,source))
            # Preserve the entire prerequisite closure of each chosen checkpoint,
            # not merely its immediate edges when an equivalent binding is borrowed.
            edges={alias:set() for alias in aliases}
            for pick,source in chosen:
                original={s['id']:s for s in self.plans[pick['route']]['steps']}
                visited=set(); todo=[source]
                while todo:
                    node=todo.pop()
                    if node['id'] in visited: continue
                    visited.add(node['id']); target=bindings[self.binding(node)]
                    for dep in node['after']:
                        predecessor=original[dep]; key=self.binding(predecessor)
                        if key not in bindings: raise ValueError('Missing exact approved prerequisite: '+pick['route']+'/'+dep)
                        edges[target].add(bindings[key]); todo.append(predecessor)
            steps=[]
            for pick,source in chosen:
                alias=pick['id']; after=sorted(edges[alias]|set(pick.get('after',[])))
                step={**source,'id':alias,'after':after}
                steps.append(step)
                provenance.append({'id':alias,'route':pick['route'],'step':source['id'],'source_step_sha256':digest(source),'binding_sha256':self.binding(source),'preserved_after':sorted(edges[alias]),'added_after':pick.get('after',[])})
        elif mode=='custom':
            if picks is not None or not steps: raise ValueError('Custom requires full step definitions, not hybrid picks')
            if register: raise ValueError('Custom route needs separate operator approval; preview only')
        else: raise ValueError('Unknown customization mode')
        plan={'id':route_id,'description':description,'tradeoffs':tradeoffs,'steps':steps}
        summary=self.summarize(plan)
        result={'authorization':'PROPOSAL_ONLY','contract_sha256':self.sha,'route':plan,'comparison':summary,'provenance':provenance,'requirements_unchanged':True,'remaining_actions':self.contract['max_actions']-self.used,'next':'Operator may review this proposal and add the exact route to a local goal contract. A new session has a new budget and does not inherit evidence automatically.'}
        if register:
            if not self.contract.get('allow_hybrid',False): raise ValueError('Operator contract does not authorize live hybrid registration')
            if self.state not in ('UNSELECTED','HELD') or any(s['status']=='PENDING' for s in self.steps.values()): raise ValueError('Hold the route and resolve pending jobs before registering a hybrid')
            if time.monotonic()-self.started>=self.contract['max_elapsed_s'] or self.used+len(steps)>self.contract['max_actions']: raise ValueError('Hybrid exceeds remaining mission budget')
            if len(self.derived)>=6: raise ValueError('Session hybrid limit reached')
            if any(self.plan_identity(p)==summary['execution_identity'] for p in self.plans.values()): raise ValueError('Equivalent executable route already exists; select it instead')
            self.plans[route_id]=plan; self.derived[route_id]={'route':plan,'route_sha256':digest(plan),'provenance':provenance}
            result.update(authorization='OPERATOR_POLICY_HYBRID',comparison=self.summarize(plan),next='Use goal_select to explicitly select this registered route. No checkpoint has executed.')
        return result

    def definition(self):
        return {'contract':self.contract,'contract_sha256':self.sha,'derived_routes':self.derived,'authority':'Operator-supplied immutable local file; role-scoped MCP, not system-wide sandbox','constraints_basis':'Natural-language constraints require human interpretation. Exact approved tool arguments, action budget, checkpoint dependencies and predicates are enforced.','fallback':'HOLD: no further managed actions. No automatic retry or plan selection. Read-only discovery remains available.'}

    def expire(self):
        if self.state in ('ACTIVE','UNSELECTED') and time.monotonic()-self.started>=self.contract['max_elapsed_s']:
            self.state='HELD'; self.hold_reason='Elapsed dispatch budget exhausted; pending jobs require explicit cancellation or polling.'

    def graph(self):
        return {k: list(s['after']) for k,s in self.nodes.items()}

    def status(self):
        self.expire()
        if self.state in ('ACTIVE','CHECKPOINTS_SATISFIED','REVIEW_REQUIRED'):
            issue = self.context.evidence_issue(self)
            if issue:
                self.state='HELD'
                self.hold_reason=issue
        checks={k:{'state':'REVIEW_REQUIRED' if r['mode']=='operator_review' else 'NOT_EVALUATED','description':r['description']} for k,r in self.requirements.items()}
        for step_id,s in self.steps.items():
            if step_id in self.subgoals: continue
            for k,v in s.get('checks',{}).items():
                if s['status']=='WAITING_DEPENDENCIES':
                    checks[k].update(state='WAITING_DEPENDENCIES',observed=v)
                else: checks[k].update(v)
        incident=next((e for e in self.events if e['state']!='RESOLVED'),None)
        if incident:
            for k in incident['affected']:
                for check in self.nodes[k]['checks']:
                    checks[check].update(state='STALE_EVENT',event_id=incident['id'])
        ready=[]
        if self.state=='ACTIVE' and self.used<self.contract['max_actions'] and not any(s['status']=='PENDING' for s in self.steps.values()):
            satisfied={k for k,v in self.steps.items() if v['status']=='PASS'}
            ready=[k for k in dependency_order(self.graph()) if self.steps[k]['status']=='WAITING' and not missing_prerequisites(self.nodes[k]['after'],satisfied)]
        if incident: ready=[k for k in ready if k==incident.get('recovery_node')]
        children={k:{**v,'parents':sorted(p for p,step in self.nodes.items() if k in step['after']), 'requires':list(self.nodes[k]['after']), 'status':self.steps[k]['status']} for k,v in self.subgoals.items()}
        return {'goal':self.contract['goal'],'contract_sha256':self.sha,'state':self.state,'selected':self.selected,'selected_route_sha256':digest(self.plans[self.selected]) if self.selected else None,'selection_reason':self.reason,'hold_reason':self.hold_reason,'remaining_actions':self.contract['max_actions']-self.used,'remaining_seconds':max(0,int(self.contract['max_elapsed_s']-(time.monotonic()-self.started))),'requirements':checks,'steps':self.steps,'subgoals':children,'unresolved_dependencies':self.unresolved,'effective_dependencies':self.graph(),'ready':ready,'prior_attempts':self.history,'operational_events':self.events,'invalidated_checkpoints':self.invalidated,'untried_alternatives':[p for p in self.plans if p not in self.attempted],'completion_basis':'Machine checkpoints and dependency observations are not independent product or mission qualification. Operator review cannot be self-certified.'}

    def select(self,alternative,reason):
        self.expire()
        if self.state not in ('UNSELECTED','HELD') or alternative not in self.plans or alternative in self.attempted: raise ValueError('Choose an untried approved or policy-derived alternative from unselected/held state')
        if any(e['state']!='RESOLVED' for e in self.events): raise ValueError('Resolve operational interruption before selecting another route')
        if self.unresolved: raise ValueError('Unresolved externally reported dependency needs operator review; cannot bypass it by switching routes')
        if any(s['status']=='PENDING' for s in self.steps.values()): raise ValueError('Resolve or cancel the outstanding job first')
        if time.monotonic()-self.started>=self.contract['max_elapsed_s'] or self.used+len(self.plans[alternative]['steps'])>self.contract['max_actions']: raise ValueError('Alternative exceeds remaining mission budget')
        if self.selected: self.history.append({'alternative':self.selected,'route_sha256':digest(self.plans[self.selected]),'reason':self.reason,'hold_reason':self.hold_reason,'steps':self.steps,'subgoals':self.subgoals,'effective_dependencies':self.graph()})
        self.selected=alternative; self.reason=reason; self.attempted.add(alternative); self.state='ACTIVE'; self.hold_reason=None
        self.nodes={s['id']:{**s,'after':list(s['after'])} for s in self.plans[alternative]['steps']}
        self.steps={k:{'status':'WAITING','checks':{}} for k in self.nodes}
        self.subgoals={}; self.observations={}; self.roadmap_revision=None
        return self.status()

    def report_event(self,kind,description,affected,source_step=None,path=None):
        """An event is not a requirement or an authorization. Hold even for unverified reports."""
        self.expire()
        if not self.selected: raise ValueError('Select a route first')
        if len(self.events)>=16 or any(e['state']!='RESOLVED' for e in self.events): raise ValueError('Resolve current interruption before recording another; event limit 16')
        if not affected or not set(affected)<=self.nodes.keys(): raise ValueError('Affected checkpoints must be in the current route')
        evidence={'basis':'Reported external condition; not independently verified'}
        if source_step is not None or path is not None:
            if source_step not in self.observations or path is None: raise ValueError('Observation source and pointer must both be supplied')
            value=pointer(self.observations[source_step],path)
            evidence={'basis':'Actual observation pointer; event interpretation not independently verified','source_step':source_step,'path':path,'observation_sha256':digest(self.observations[source_step]),'value_sha256':digest(value)}
        closure=set(affected)
        for k in dependency_order(self.graph()):
            if set(self.nodes[k]['after']) & closure: closure.add(k)
        e={'id':'event-'+str(len(self.events)+1),'kind':kind,'description':description,'affected':sorted(closure),'original_affected':sorted(affected),'route':self.selected,'state':'HOLD','evidence':evidence,'recovery_options':[r['id'] for r in self.contingencies.values() if r['kind']==kind]}
        self.events.append(e);self.state='HELD';self.hold_reason='Operational interruption '+e['id']
        return self.status()

    def divert(self,event_id,recovery_id):
        """Insert an exact preapproved recovery checkpoint, retaining original destination and history."""
        self.expire()
        e=next((e for e in self.events if e['id']==event_id and e['state']=='HOLD'),None)
        if e is None or recovery_id not in e['recovery_options']: raise ValueError('No matching approved recovery for this interruption')
        if self.state!='HELD' or self.unresolved or any(s['status']=='PENDING' for s in self.steps.values()): raise ValueError('Resolve pending jobs and external dependencies before diverting')
        if time.monotonic()-self.started>=self.contract['max_elapsed_s']: raise ValueError('Elapsed budget exhausted')
        affected=set(e['affected']);needed=1+sum(k in affected or v['status']=='WAITING' for k,v in self.steps.items())
        if self.used+needed>self.contract['max_actions'] or len(self.nodes)>=96: raise ValueError('Recovery and remaining route exceed budget')
        r=self.contingencies[recovery_id]; key='recovery-'+event_id
        if key in self.nodes: raise ValueError('Recovery node collision')
        proposed=self.graph();proposed[key]=[]
        for k in affected: proposed[k]=sorted(set(proposed[k])|{key})
        dependency_order(proposed)
        for k in affected:
            self.invalidated.append({'event_id':event_id,'checkpoint':k,'record':self.steps[k]})
            self.observations.pop(k,None)
            self.steps[k]={'status':'WAITING','checks':{}}
            self.nodes[k]['after']=proposed[k]
        self.nodes[key]={'id':key,'purpose':r['description'],'tool':r['tool'],'arguments':r['arguments'],'after':[],'checks':[]}
        self.steps[key]={'status':'WAITING','checks':{}}
        self.subgoals[key]={'target':r['description'],'goal':r['description'],'tool':r['tool'],'arguments':r['arguments'],'basis':'Operator-approved operational contingency','event_id':event_id,'recovery_id':recovery_id}
        e.update(state='RECOVERING',recovery_node=key,recovery_id=recovery_id,recovery_sha256=digest(r));self.state='ACTIVE';self.hold_reason=None
        return self.status()

    def discover(self,step,result):
        """Only typed canonical outputs can expand executable context. Never interpret free text as authority."""
        tool=step['tool']
        deps=self.context.dependencies_for(step,result,self)
        if deps is None: return
        if not isinstance(deps,list) or len(deps)>96: raise ValueError('Invalid canonical dependency list')
        parent=step['id']; new_nodes={}; additions=[]
        for dep,args in deps:
            if tool not in self.context.managed_tools: raise ValueError('Dependency tool not approved')
            from jsonschema import Draft202012Validator
            Draft202012Validator(self.context.tools[tool][0]['inputSchema']).validate(args)
            key='dep-'+digest([tool,args])[:24]
            if key in self.nodes and key not in self.subgoals: raise ValueError('Dependency ID collides with an approved checkpoint')
            if key not in self.nodes:
                new_nodes[key]={'id':key,'purpose':'Resolve prerequisite '+dep,'tool':tool,'arguments':args,'after':[],'checks':[]}
            additions.append((key,dep))
        proposed={**self.graph(),**{k:[] for k in new_nodes}}
        proposed[parent]=sorted(set(proposed[parent])|{k for k,_ in additions})
        dependency_order(proposed)
        if len(proposed)>96: raise ValueError('Dependency graph exceeds session node limit')
        for key,dep in additions:
            if key in new_nodes:
                self.nodes[key]=new_nodes[key]
                self.steps[key]={'status':'WAITING','checks':{}}
                self.subgoals[key]={'target':dep,'tool':tool,'arguments':new_nodes[key]['arguments'],'goal':'Resolve '+dep,'basis':'Project-defined canonical dependency','discovered_from':[]}
            self.subgoals[key]['discovered_from'].append({'parent':parent,'observation_sha256':digest(result),'field':'/requires'})
        self.nodes[parent]['after']=proposed[parent]
        if additions and not self.contract.get('allow_subgoals',False):
            self.state='HELD'; self.hold_reason='Discovered subgoals need operator policy allow_subgoals; no new action authorized.'
        elif self.used+sum(r['status']=='WAITING' for r in self.steps.values())>self.contract['max_actions']:
            self.state='HELD'; self.hold_reason='Discovered prerequisites exceed remaining action budget.'

    def report_subgoal(self,parent_id,source_step,path,description):
        """Record a dependency outside the typed resolvers, not model-issued execution permission."""
        self.expire()
        if parent_id not in self.nodes or source_step not in self.observations: raise ValueError('Need a selected parent and retained actual source observation')
        if self.state not in ('ACTIVE','HELD','REVIEW_REQUIRED','CHECKPOINTS_SATISFIED'): raise ValueError('No selected goal')
        value=pointer(self.observations[source_step],path)
        if value is None or value=='' or value==[] or value=={}: raise ValueError('Dependency evidence is empty')
        identity='dep-external-'+digest([parent_id,source_step,path,description])[:24]
        if identity in self.nodes: raise ValueError('Dependency already reported or ID collision')
        if len(self.unresolved)>=32 or len(self.nodes)>=96: raise ValueError('External dependency limit')
        dependency={'id':identity,'goal':description,'parent':parent_id,'source_step':source_step,'pointer':path,'observation_sha256':self.steps[source_step]['observation_sha256'],'dependency_evidence_sha256':digest(value),'state':'OPERATOR_REVIEW_REQUIRED','basis':'Model-reported dependency; evidence location bound, interpretation not verified'}
        self.unresolved.append(dependency)
        self.nodes[identity]={'id':identity,'purpose':description,'tool':None,'arguments':{},'after':[],'checks':[]}
        self.steps[identity]={'status':'OPERATOR_REVIEW_REQUIRED','checks':{}}
        self.subgoals[identity]={**dependency,'target':description,'tool':None,'arguments':{}}
        self.nodes[parent_id]['after']=sorted(set(self.nodes[parent_id]['after'])|{identity})
        if self.steps[parent_id]['status']=='PASS': self.steps[parent_id]['status']='WAITING_DEPENDENCIES'
        self.state='HELD';self.hold_reason='Unresolved dependency requires an operator-approved resolution itinerary.'
        return {'mission':self.status(),'dependency':self.unresolved[-1],'authorization':'PROPOSAL_ONLY','next':'Review the dependency and approve a revised goal contract with the original destination and requirements plus the additional prerequisite. No arbitrary new execution is authorized.'}

    def settle(self):
        # A checkpoint's own observation is not its completed acceptance while children remain open.
        for k in dependency_order(self.graph()):
            record=self.steps[k]
            if record['status']!='WAITING_DEPENDENCIES': continue
            if missing_prerequisites(self.nodes[k]['after'],(n for n,v in self.steps.items() if v['status']=='PASS')): continue
            record['status']=record['local_status']
            if record['status']!='PASS':
                self.state='HELD'; self.hold_reason='Checkpoint '+k+' '+record['status']
        for e in self.events:
            if e['state']=='RECOVERING' and self.steps[e['recovery_node']]['status']=='PASS':
                e.update(state='RESOLVED',resolution_sha256=self.steps[e['recovery_node']]['observation_sha256'])
            elif e['state']=='RECOVERING' and self.steps[e['recovery_node']]['status'] in ('FAIL','UNKNOWN','ERROR'):
                e['state']='RECOVERY_FAILED'
        if self.state=='ACTIVE' and all(e['state']=='RESOLVED' for e in self.events) and all(s['status']=='PASS' for s in self.steps.values()):
            self.state='REVIEW_REQUIRED' if any(r['mode']=='operator_review' for r in self.requirements.values()) else 'CHECKPOINTS_SATISFIED'

    def finish(self,step,result):
        key=step['id']; record=self.steps[key]
        if key in self.subgoals:
            if 'recovery_id' in self.subgoals[key]:
                checks={'recovery':tri_check(result,self.contingencies[self.subgoals[key]['recovery_id']]['predicate'])}
            else:
                checks={'dependency':self.context.dependency_check(step,result)}
        else:
            checks={k:tri_check(result,self.requirements[k]['predicate']) for k in step['checks']}
            checks=self.context.qualify_checks(step,result,checks)
        local='PASS' if all(v['state']=='PASS' for v in checks.values()) else 'FAIL' if any(v['state']=='FAIL' for v in checks.values()) else 'UNKNOWN'
        record.update(checks=checks,observation_sha256=digest(result),local_status=local,status='WAITING_DEPENDENCIES')
        # Retain bounded actual evidence for explicit dependency reports, not fabricated observations.
        if len(encode(result).encode())<=MAX_LINE: self.observations[key]=result
        if isinstance(result,dict) and isinstance(result.get('receipt'),dict):
            receipt=result['receipt']; record['result_id']=receipt.get('result_id'); record['publication_hashes']=receipt.get('sha256')
        self.discover(step,result)
        self.settle()
        return {'mission':self.status(),'observation':result}

    def execute(self,step_id):
        current=self.status()
        if self.state!='ACTIVE' or step_id not in current['ready'] or self.used>=self.contract['max_actions']: raise ValueError('Checkpoint is not executable in current mission state')
        step=self.nodes[step_id]
        record=self.steps[step_id]; self.used+=1; record['status']='STARTED'
        try:
            result=self.context.tools[step['tool']][1](**step['arguments'])
            if step['tool'] in self.context.async_tools:
                record.update(status='PENDING',job_id=result['job_id'])
                return {'mission':self.status(),'job':result}
            return self.finish(step,result)
        except Exception:
            record['status']='ERROR'; self.state='HELD'; self.hold_reason='Actual operation failed at '+step_id; raise

    def poll(self,step_id):
        self.expire()
        record=self.steps.get(step_id,{})
        if record.get('status')!='PENDING': raise ValueError('No outstanding job for checkpoint')
        step=self.nodes[step_id]
        result=self.context.job_result(record['job_id']); job=result['job']
        if job['status']=='completed': return self.finish(step,result)
        if job['status'] not in ('queued','running'):
            record.update(status='ERROR',job_status=job['status']); self.state='HELD'; self.hold_reason='Scheduler did not complete '+step_id
        return {'mission':self.status(),'job':job}

    def hold(self,reason):
        if self.state in ('CHECKPOINTS_SATISFIED','REVIEW_REQUIRED'): raise ValueError('Mission execution has ended')
        self.state='HELD'; self.hold_reason=reason
        return self.status()

    def cancel(self,step_id):
        record=self.steps.get(step_id,{})
        if record.get('status')!='PENDING': raise ValueError('No outstanding job for checkpoint')
        self.state='HELD'; self.hold_reason='Cancellation requested: '+step_id
        return {'mission':self.status(),'job':self.context.job_status(record['job_id'],cancel=True)}


class BaseContext:
    """Adapter registers role-visible tools; engine owns routes and checkpoint state."""
    def __init__(self, role, base_version, release_enabled=False):
        self.role=role; self.base_version=base_version; self.release_enabled=release_enabled
        self.external={}; self.tools={}; self.read_only_tools=set(); self.managed_tools=set(); self.async_tools=set(); self.dependency_tools=set()
        self.checkpoint_only=set()
        self.goal=None

    def validate_route(self, goal, steps, order): pass
    def evidence_issue(self, goal): return None
    def release_baseline(self, key): return self.base_version
    def release_evidence(self, goal): return None
    def goal_planning_context(self, goal, plans):
        # Keep the original hook for adapters which do not use roadmap IDs.
        return self.planning_context(plans)

    def planning_context(self, plans): return None
    def dependencies_for(self, step, result, goal): return None
    def dependency_check(self, step, result): return {'state':'UNKNOWN','reason':'No project dependency evaluator'}
    def qualify_checks(self, step, result, checks): return checks
    def job_result(self, job_id): raise ValueError('Adapter has no async result resolver')
    def job_status(self, job_id, cancel=False): raise ValueError('Adapter has no async job resolver')

    def bind_goal(self, goal_contract=None):
        self.goal = None
        self.add('goal_preview','Validate and compare a proposed goal contract without authorizing or executing it. Save an approved contract outside MCP and relaunch with --goal-file.',obj({'contract':goal_schema(self.role, self.release_enabled)},('contract',)),self.preview_goal)
        if goal_contract is not None:
            self.goal=Goal(self,goal_contract)
            if self.goal.release_tree is not None:
                self.add('goal_release','Read the release goal/subgoal version tree, checkpoint and diversion dispositions, and export the snapshot for the local release script. Does not publish or change files.',obj(),self.goal.release_snapshot)
            self.add('goal_context','Read immutable goal, requirements, exact approved alternatives and constraints before selecting a route.',obj(),self.goal.definition)
            self.add('goal_compare','Compare approved routes, dependency levels, required tools and remaining action budget; outcomes remain unknown until execution.',obj(),self.goal.compare)
            self.add('goal_status','Read mission state, all requirement dispositions, remaining action/time budget and ready checkpoints.',obj(),self.goal.status)
            self.add('goal_select','Explicitly select an untried operator-approved or policy-derived alternative; give the tradeoff rationale. HOLD is always available.',obj({'alternative':STR,'reason':{'type':'string','minLength':1,'maxLength':2000}},('alternative','reason')),self.goal.select)
            ident={'type':'string','pattern':r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'}
            text={'type':'string','minLength':1,'maxLength':2000}
            pick=obj({'route':ident,'step':ident,'id':ident,'after':{'type':'array','items':ident,'maxItems':24,'uniqueItems':True}},('route','step','id'))
            self.add('goal_customize','Preview a hybrid of exact original checkpoint bindings or a full custom route. Hybrid preserves source dependencies; optional extra edges may constrain order. Register only with operator allow_hybrid policy; custom changes require external approval. No execution or goal rewrite.',obj({'mode':{'enum':['hybrid','custom']},'route_id':ident,'description':text,'tradeoffs':text,'picks':{'type':'array','items':pick,'minItems':1,'maxItems':24},'steps':{'type':'array','items':goal_step_schema(),'minItems':1,'maxItems':24},'register':{'type':'boolean','default':False}},('mode','route_id','description','tradeoffs')),self.goal.customize)
            checkpoint=obj({'step_id':STR},('step_id',))
            self.add('goal_subgoal','Report an otherwise unresolved dependency at a pointer in a retained actual observation. Hold for operator review; cannot authorize arbitrary new tools.',obj({'parent_id':STR,'source_step':STR,'path':{'type':'string','maxLength':512},'description':{'type':'string','minLength':1,'maxLength':2000}},('parent_id','source_step','path','description')),self.goal.report_subgoal)
            self.add('goal_event','Hold on a reported operational disruption. Bind optional actual observation evidence; external reports are explicitly unverified. Mark affected checkpoints and downstream results stale.',obj({'kind':ident,'description':text,'affected':{'type':'array','items':ident,'minItems':1,'maxItems':96,'uniqueItems':True},'source_step':ident,'path':{'type':'string','maxLength':512}},('kind','description','affected')),self.goal.report_event)
            self.add('goal_divert','Insert a matching operator-approved recovery destination into the active route. Preserve independent results; re-execute invalidated descendants only after actual recovery predicate passes.',obj({'event_id':ident,'recovery_id':ident},('event_id','recovery_id')),self.goal.divert)
            self.add('goal_step','Execute exactly one approved checkpoint or policy-authorized discovered prerequisite; no arbitrary arguments, automatic follow-up or retry.',checkpoint,self.goal.execute)
            self.add('goal_poll','Retrieve the actual scheduled calculation and evaluate its bound requirements; no new computation.',checkpoint,self.goal.poll)
            self.add('goal_hold','Hold further actions, retaining the pending job and all observed evidence.',obj({'reason':{'type':'string','minLength':1,'maxLength':2000}},('reason',)),self.goal.hold)
            self.add('goal_cancel','Hold and request cancellation of the actual outstanding checkpoint calculation. Poll for terminal status.',checkpoint,self.goal.cancel)
        self.protocol = PROTOCOL
        self.initialized = False
        self.ready = False

    def preview_goal(self,contract):
        if self.goal: raise ValueError('Cannot propose a replacement while a goal contract is bound')
        candidate=Goal(self,contract)
        return {'authorization':'PROPOSAL_ONLY','comparison':candidate.compare(),'contract_sha256':candidate.sha,'next':'Operator reviews and saves contract; restart with --goal-file.'}

    def add(self,name,description,schema,fn):
        self.tools[name]=({'name':name,'description':description,'inputSchema':schema},fn)

    def guard_schema(self,schema):
        # Disallow external resolution, dynamic resolution and dialect changes, including nested schemas.
        stack=[(schema,0)]; count=0
        while stack:
            node,depth=stack.pop(); count+=1
            if depth>64 or count>20000: raise ValueError('Schema complexity limit')
            if isinstance(node,dict):
                if '$schema' in node and node['$schema'] != 'https://json-schema.org/draft/2020-12/schema': raise ValueError('Only Draft 2020-12 is supported')
                if '$id' in node or '$dynamicRef' in node or '$recursiveRef' in node: raise ValueError('External or dynamic identifiers are not supported')
                if '$ref' in node: raise ValueError('Supply a self-contained, dereferenced schema; reference resolution is disabled')
                # Regex and recursive references can lead to unbounded work. No patterns in this bounded bridge.
                if 'pattern' in node or 'patternProperties' in node: raise ValueError('Regular-expression schemas are not supported by the bounded bridge')
                stack.extend((v,depth+1) for v in node.values())
            elif isinstance(node,list): stack.extend((v,depth+1) for v in node)

    def ingest(self,name,source,schema):
        from jsonschema import Draft202012Validator
        if not IDENT.fullmatch(name): raise ValueError('Invalid schema name')
        if len(encode(schema).encode())>MAX_SCHEMA: raise ValueError('Schema size limit')
        self.guard_schema(schema)
        Draft202012Validator.check_schema(schema)
        item={'name':name,'source':source,'schema':schema,'sha256':digest(schema),'role':self.role,'basis':'user-supplied; session-local; not canonical'}
        if name in self.external:
            if self.external[name]!=item: raise ValueError('Name already exists; use a new name for a revision')
        elif len(self.external)>=MAX_SCHEMAS: raise ValueError('Session schema limit')
        self.external[name]=item
        return {'uri':'goaltree://ingested/'+name,'sha256':item['sha256'],'role':self.role,'persistence':'session only'}

    def validate(self,name,instance):
        from jsonschema import Draft202012Validator
        if name not in self.external: raise ValueError('Unknown session schema')
        if len(encode(instance).encode())>MAX_SCHEMA: raise ValueError('Instance size limit')
        schema=self.external[name]
        # References are refused at ingestion, so validation cannot fetch resources.
        errors=[]
        for error in Draft202012Validator(schema['schema']).iter_errors(instance):
            errors.append({'path':list(error.absolute_path),'rule':error.validator,'message':error.message[:500]})
            if len(errors)>=20: break
        return {'valid':not errors,'errors':errors,'schema_sha256':schema['sha256'],'basis':'schema conformance only'}

    def project_resources(self): return []
    def project_read(self, uri): raise RPCError(-32002,'Unknown resource')
    def role_context(self):
        return {'role':self.role,'tools':sorted(self.tools),'boundary':'Role scoped local tools; not an operating-system sandbox. Results are not independent acceptance.','goal_mode':bool(self.goal)}
    def resources(self):
        rows=[{'uri':'goaltree://context/role','name':'Role context','mimeType':'application/json'}]
        rows+=self.project_resources()
        rows += [{'uri':'goaltree://ingested/'+n,'name':n,'mimeType':'application/json'} for n in sorted(self.external)]
        rows += [{'uri':'goaltree://goal/schema','name':'Goal proposal schema','mimeType':'application/json'}]
        if self.goal:
            rows += [{'uri':'goaltree://goal/'+n,'name':'Goal '+n,'mimeType':'application/json'} for n in ('contract','status')]
            if self.goal.release_tree is not None: rows.append({'uri':'goaltree://goal/release','name':'Release goal tree','mimeType':'application/json'})
        return rows
    def read(self,uri):
        if uri=='goaltree://context/role': value=self.role_context()
        elif uri=='goaltree://goal/schema': value=goal_schema(self.role,self.release_enabled)
        elif self.goal and uri=='goaltree://goal/contract': value=self.goal.definition()
        elif self.goal and uri=='goaltree://goal/status': value=self.goal.status()
        elif self.goal and uri=='goaltree://goal/release': value=self.goal.release_snapshot()
        elif uri.startswith('goaltree://ingested/'):
            value=self.external.get(uri.removeprefix('goaltree://ingested/'))
            if value is None: raise RPCError(-32002,'Unknown resource')
        else: value=self.project_read(uri)
        return {'contents':[{'uri':uri,'mimeType':'application/json','text':encode(value)}]}

    def dispatch(self,method,p):
        if method=='initialize':
            if self.initialized: raise RPCError(-32600,'Already initialized')
            requested=p.get('protocolVersion'); self.protocol=requested if requested in VERSIONS else PROTOCOL
            self.initialized=True
            return {'protocolVersion':self.protocol,'capabilities':{'tools':{},'resources':{'listChanged':True},'prompts':{}},'serverInfo':{'name':'GoalTree MCP','version':__version__},'instructions':'Read role context and canonical schemas before using tools. Application evidence and schema conformance are distinct.'+(' Read goaltree://goal/contract and status; compare approved alternatives and use goal checkpoints only for execution.' if self.goal else '')}
        if method=='ping': return {}
        if method=='notifications/initialized':
            if self.initialized: self.ready=True
            return None
        if not self.ready: raise RPCError(-32600,'Initialize first')
        if method=='tools/list': return {'tools':[self.tools[n][0] for n in sorted(self.tools) if not self.goal or (n.startswith('goal_') and n!='goal_preview') or n in self.read_only_tools]}
        if method=='resources/list': return {'resources':self.resources()}
        if method=='resources/templates/list': return {'resourceTemplates':[]}
        if method=='resources/read': return self.read(p.get('uri',''))
        if method=='prompts/list': return {'prompts':[{'name':'role_workflow','description':'Use role-specific schema and evidence context before development decisions.'}]}
        if method=='prompts/get':
            if p.get('name')!='role_workflow': raise RPCError(-32602,'Unknown prompt')
            return {'messages':[{'role':'user','content':{'type':'text','text':f'Work in the {self.role} role. Read goaltree://context/role and the project resources. Read relevant canonical contracts and their dependencies; execute the actual applicable application tools. Preserve unknowns, data provenance, and distinction between schema validation, retained observations and physical tests. Do not generate substitute results. Respect the project role and permissions.'+(' Read goaltree://goal/contract and goaltree://goal/status. Compare all authorized alternatives; use goal_customize to preview compatible hybrid or custom routes. Register hybrids only when the operator contract permits it; never execute a custom proposal without external approval. Choose explicitly, and execute only ready checkpoints and policy-authorized subgoals. Treat discovered canonical prerequisites as child goals, not completed requirements; use goal_subgoal to report other observed dependencies and hold for review. Use goal_event for disruptions and goal_divert for approved recovery waypoints; never treat a report as independently verified. Hold on failure or unknowns; never change requirements or self-certify operator review.' if self.goal else '')}}]}
        if method=='tools/call':
            from jsonschema import Draft202012Validator
            name=p.get('name'); args=p.get('arguments',{})
            if name not in self.tools: raise RPCError(-32602,'Unknown or ungranted tool')
            if self.goal and (name=='goal_preview' or (not name.startswith('goal_') and name not in self.read_only_tools)): raise RPCError(-32602,'Goal-bound execution requires an approved checkpoint')
            spec,fn=self.tools[name]
            try:
                Draft202012Validator(spec['inputSchema']).validate(args)
                result=fn(**args)
                reply={'content':[{'type':'text','text':encode(result)}]}
                if self.protocol in (PROTOCOL,'2025-06-18') and isinstance(result,dict): reply['structuredContent']=result
                return reply
            except Exception as exc:
                # Never echo credential headers, process environment, or tracebacks.
                return {'isError':True,'content':[{'type':'text','text':str(exc)[:800]}]}
        if method.startswith('notifications/'): return None
        raise RPCError(-32601,'Method not found')


def serve(context):
    def send(x): print(encode(x),flush=True)
    while True:
        line=sys.stdin.buffer.readline(MAX_LINE+1)
        if not line: return
        if len(line)>MAX_LINE: return
        ident=None; notification=False
        try:
            msg=json.loads(line)
            if not isinstance(msg,dict) or msg.get('jsonrpc')!='2.0' or not isinstance(msg.get('method'),str): raise RPCError(-32600,'Invalid request')
            ident=msg.get('id'); notification='id' not in msg
            p=msg.get('params',{})
            if not isinstance(p,dict): raise RPCError(-32602,'Invalid params')
            before=len(context.external)
            result=context.dispatch(msg['method'],p)
            if not notification: send({'jsonrpc':'2.0','id':ident,'result':result})
            if len(context.external)!=before: send({'jsonrpc':'2.0','method':'notifications/resources/list_changed'})
        except (RPCError,ValueError,TypeError,KeyError,RecursionError) as exc:
            if not notification: send({'jsonrpc':'2.0','id':ident,'error':{'code':getattr(exc,'code',-32602),'message':str(exc)[:500]}})
        except Exception:
            if not notification: send({'jsonrpc':'2.0','id':ident,'error':{'code':-32603,'message':'Internal context error'}})


