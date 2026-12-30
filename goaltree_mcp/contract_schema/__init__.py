# SPDX-License-Identifier: Apache-2.0
"""Portable GoalTree schema definitions; no execution or permission engine.

Original GoalTree project by sustilliano. See the component LICENSE.
"""

def obj(properties=None, required=()):
    return {'type':'object','properties':properties or {},'required':list(required),'additionalProperties':False}

STR = {'type':'string','minLength':1,'maxLength':128}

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
