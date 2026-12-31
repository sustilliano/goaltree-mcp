"""Bounded static RGANO policy signals over existing observer bytes.

No source execution, credential values, network, test runner or independent
acceptance. A supported rule with no match is not a security pass.
"""
import ast
import hashlib
import re
from pathlib import PurePosixPath
from .core import digest
from .graph import dependency_order, missing_prerequisites

RULES = 'rgano-policy/1'
MAX_FINDINGS = 128
SECRET = re.compile(r'SECRET|PASSWORD|TOKEN|API_?KEY|PRIVATE_?KEY', re.I)
ENDPOINT = re.compile(r'(URL|ENDPOINT|HOST)$', re.I)
# Tokens preserve line identity while replacing strings/comments. This is a
# bounded lexical recognizer for specific Go forms, NOT a Go compiler/CFG.
GO_TOKEN = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'
                      r"`[^`]*`|'(?:\\.|[^'\\])*'|[A-Za-z_][A-Za-z0-9_]*|"
                      r'\d+|==|!=|:=|<=|>=|&&|\|\||[^\s]')


def go_tokens(text):
    tokens=[]; line=1; last=0
    for m in GO_TOKEN.finditer(text):
        line += text.count('\n',last,m.start())
        value=m.group()
        if not value.startswith(('//','/*')):
            tokens.append(('STR' if value.startswith(('"',"'",'`')) else value,line))
        line+=value.count('\n');last=m.end()
    return tokens


def close(tokens, start, left, right):
    depth=0
    for i in range(start,len(tokens)):
        if tokens[i][0]==left:depth+=1
        elif tokens[i][0]==right:
            depth-=1
            if not depth:return i
    raise ValueError('unbalanced lexical block')


def go_functions(tokens):
    """Recognize named functions and receiver methods. Skip function literals."""
    i=0
    while i<len(tokens):
        if tokens[i][0]!='func':i+=1;continue
        j=i+1
        if j<len(tokens) and tokens[j][0]=='(':
            j=close(tokens,j,'(',')')+1
        if j+1>=len(tokens) or not re.fullmatch(r'[A-Za-z_]\w*',tokens[j][0]) or tokens[j+1][0]!='(':
            i+=1;continue
        end=close(tokens,j+1,'(',')')
        params=tokens[j+2:end]
        start=end+1
        if start<len(tokens) and tokens[start][0]=='(':start=close(tokens,start,'(',')')+1
        while start<len(tokens) and tokens[start][0] not in ('{','func',';'):
            start+=1
        if start==len(tokens) or tokens[start][0]!='{':
            i=end+1;continue
        finish=close(tokens,start,'{','}')
        # First token in each comma-delimited parameter group. Go permits
        # grouped parameter names; complex generic/type syntax is not inferred.
        names={params[0][0]} if params else set()
        names.update(params[k+1][0] for k,v in enumerate(params[:-1]) if v[0]==',')
        yield names,tokens[start+1:finish]
        i=finish+1


def go_policy(text):
    tokens=go_tokens(text); found=[]; functions=0
    allowed=re.compile(r'(allow(?:ed|list)?|permitted|whitelist).*(root|path|bucket|scope)',re.I)
    validator=re.compile(r'(validate|check|authorize|resolve|confine).*(localpath|root|confin|scope|allowedpath)',re.I)
    for params,body in go_functions(tokens):
        functions+=1
        values=[v for v,_ in body]
        # Explicit success from an empty authorization list. Separate local
        # file-root scope from other authorization defaults.
        for i,v in enumerate(values):
            if v!='if':continue
            j=i+1
            while j<len(values) and values[j] not in ('{',';'):j+=1
            if j==len(values) or values[j]!='{':continue
            cond=''.join(values[i+1:j])
            m=re.fullmatch(r'len\(([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\)==0|0==len\(([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\)',cond)
            if not m:continue
            name=(m.group(1) or m.group(2)).split('.')[-1]
            if not allowed.search(name):continue
            end=close(body,j,'{','}')
            ret=values[j+1:end]
            # Only a direct unconditional return; strings/comments cannot
            # match, and nested conditional success is not asserted.
            if ret in (['return','nil'],['return','true'],['return','nil',';'],['return','true',';']):
                rule='AUTH-EMPTY-LOCAL-ROOTS' if re.search(r'root|path',name,re.I) else 'AUTH-EMPTY-OTHER-SCOPE'
                found.append((rule,body[i][1]))
        # Local file sinks with a direct parameter argument and no preceding
        # top-level checked call to a recognized confinement helper. This is
        # deliberately a review candidate (aliases, middleware, wrappers,
        # control-flow and OS permissions are beyond this recognizer).
        depth=0;checked=set()
        for i,v in enumerate(values):
            if v=='{':depth+=1
            elif v=='}':depth-=1
            if depth==0 and v=='if':
                # Recognize only the common checked-error guard shape:
                # if err := receiver.validateLocalPath(arg); err != nil { return ... err }
                j=i+1
                while j<len(values) and values[j]!='{':j+=1
                head=values[i+1:j]
                if j<len(values):
                    for k in range(len(head)-3):
                        if not validator.fullmatch(head[k]) or head[k+1]!='(' or head[k+2] not in params or head[k+3]!=')':continue
                        rest=head[k+4:]
                        if len(head)>=2 and head[1]==':=' and rest==[';',head[0],'!=','nil']:
                            finish=close(body,j,'{','}')
                            tail=values[j+1:finish]
                            if tail and tail[0]=='return' and head[0] in tail and '{' not in tail:
                                checked.add(head[k+2])
            if (v=='os' and values[i+1:i+3] and values[i+1:i+3][0]=='.'
                    and i+4<len(values) and values[i+2] in ('Open','OpenFile','Create','ReadFile','WriteFile')
                    and values[i+3]=='(' and values[i+4] in params
                    and values[i+4] not in checked):
                found.append(('AUTH-FILE-SINK-REVIEW',body[i][1]))
    return ('RULES_EVALUATED' if functions else 'NO_RECOGNIZED_FUNCTIONS', found)


def python_policy(text):
    tree=ast.parse(text); found=[]
    for n in ast.walk(tree):
        if isinstance(n,ast.Call):
            # Named environment variable and nonempty literal fallback.
            # Report the rule and line, never the name/value itself.
            func=ast.unparse(n.func)
            args=n.args
            fallback=args[1] if len(args)>=2 else next((x.value for x in n.keywords if x.arg=='default'),None)
            if (func in ('os.getenv','getenv','os.environ.get','environ.get') and args
                 and isinstance(args[0],ast.Constant) and isinstance(args[0].value,str)
                 and SECRET.search(args[0].value) and isinstance(fallback,ast.Constant)
                 and isinstance(fallback.value,str) and fallback.value):
                found.append(('CONFIG-CREDENTIAL-FALLBACK',n.lineno))
        if isinstance(n,(ast.Assign,ast.AnnAssign)) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str):
            targets=n.targets if isinstance(n,ast.Assign) else [n.target]
            if n.value.value.startswith(('http://','https://')) and any(isinstance(t,ast.Name) and ENDPOINT.search(t.id) for t in targets):
                found.append(('CONFIG-ENDPOINT-LITERAL',n.lineno))
    return 'RULES_EVALUATED',found


def features(path,raw):
    suffix=PurePosixPath(path).suffix.lower()
    if suffix not in ('.py','.go'):return 'UNSUPPORTED',[]
    try:
        text=raw.decode('utf-8')
        return python_policy(text) if suffix=='.py' else go_policy(text)
    except (SyntaxError,UnicodeError,ValueError,RecursionError):
        return 'PARSE_INCOMPLETE',[]


def evaluate(files, artifact_paths, goal_artifacts, graph, goal_status):
    """One observation, multiple evaluators. No additional file reads."""
    order=dependency_order(graph)
    findings=[]; coverage={}; all_count=0
    for aid,path in sorted(artifact_paths.items()):
        raw=files[path]; sha=hashlib.sha256(raw).hexdigest()
        state,signals=features(path,raw)
        signals=sorted(set(signals),key=lambda x:(x[1],x[0]))
        coverage[aid]=dict(source_sha256=sha,state=state,matched=len(signals))
        all_count+=len(signals)
        for rule,line in signals[:max(0,MAX_FINDINGS-len(findings))]:
            record=dict(rule=rule,artifact=aid,line=line,source_sha256=sha,
                        state='CANDIDATE_REQUIRES_VALIDATION')
            findings.append(dict(record, finding_id=digest(record)))
    # Flight: map distinct evidence to the existing role-visible goals and
    # propagate dependency context; never create or mark a goal accepted.
    direct={g:{f['finding_id'] for f in findings if f['artifact'] in goal_artifacts[g]} for g in order}
    impact={g:set() for g in order}
    for g in order:
        for dep in graph[g]:impact[g].update(direct[dep]|impact[dep])
    ranks=[]
    for g in order:
        inherited=impact[g]-direct[g]
        ids=direct[g]|inherited
        if ids:ranks.append(dict(goal=g,status=goal_status[g],touches=len(ids),
                                  direct=len(direct[g]),dependency=len(inherited),
                                  finding_ids=sorted(ids),
                                  unmet_prerequisites=missing_prerequisites(graph[g],[k for k,v in goal_status.items() if v=='CLOSED']),
                                  disposition='REVIEW_CANDIDATES_ONLY'))
    ranks.sort(key=lambda row:(-row['direct'],-row['touches'],row['goal']))
    # Hutch: all named observations must be present; missing/unsupported
    # never imply pass. SafetyNet: neither findings nor a zero-match
    # heuristic can grant acceptance. TMrFS: receipt binds exact byte pins.
    supported=[k for k,v in coverage.items() if v['state']=='RULES_EVALUATED']
    omitted=all_count-len(findings)
    checks=dict(scope_covered=bool(coverage) and len(supported)==len(coverage),
                output_complete=omitted==0)
    disposition='CANDIDATES_REQUIRE_VALIDATION' if all_count else 'NO_MATCH_IN_SUPPORTED_RULES'
    if not all(checks.values()):disposition='INCOMPLETE_REVIEW_REQUIRED'
    evidence=dict(schema=RULES,coverage=coverage,findings=findings,omitted_findings=omitted,
                  checks=checks,ranked=ranks,disposition=disposition,
                  acceptance='NOT_AUTHORIZED',basis='Static rule matches, not vulnerability confirmation or proof of safety.')
    return dict(evidence,policy_sha256=digest(evidence))
