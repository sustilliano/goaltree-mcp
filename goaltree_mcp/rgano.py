"""Recovered RGANO source analysis; bounded, read-only planning adapter.
Algorithms from rgano_mcp_wired_features_v1.zip: rgano_mcp_server.py and
rgano/tools/rgir/{normalize_text,rgir_extract,features}.py.
The original SimHash and RGIR feature calculations are retained. Integration
adds explicit project scope, Python import resolution and evidence receipts.
"""
from __future__ import annotations
import ast
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import List, Dict, Any, Tuple, Iterable
from collections import Counter
import numpy as np
from .core import digest, obj, STR


RE_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)

RE_LINE_COMMENT_CPP = re.compile(r"//.*?$", re.M)

RE_LINE_COMMENT_HASH = re.compile(r"#.*?$", re.M)

RE_STRINGS = re.compile(
    r"(?:\'\'\'[\s\S]*?\'\'\'|\"\"\"[\s\S]*?\"\"\"|\'(?:\\\\.|[^\'])*\'|\"(?:\\\\.|[^\"])*\")"
)

RE_TOKENS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|==|!=|<=|>=|->|=>|::|[^\s]")

def normalize_code(text: str) -> str:
    """Normalize code to structural essence."""
    text = RE_BLOCK_COMMENT.sub(" ", text)
    text = RE_LINE_COMMENT_CPP.sub(" ", text)
    text = RE_LINE_COMMENT_HASH.sub(" ", text)
    text = RE_STRINGS.sub(" STR ", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\b", " NUM ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

def tokenize(text: str) -> List[str]:
    """Extract tokens from normalized code."""
    return RE_TOKENS.findall(text)

def simhash64(tokens: List[str], ngram: int = 3) -> int:
    """SimHash fingerprint for token sequence."""
    if len(tokens) < ngram:
        grams = [" ".join(tokens)]
    else:
        grams = [" ".join(tokens[i:i+ngram]) for i in range(len(tokens)-ngram+1)]
    
    v = [0] * 64
    for g in grams:
        h = hashlib.sha256(g.encode("utf-8", errors="ignore")).digest()
        hv = int.from_bytes(h[:8], "big", signed=False)
        for i in range(64):
            v[i] += 1 if ((hv >> i) & 1) else -1
    
    out = 0
    for i in range(64):
        if v[i] >= 0:
            out |= (1 << i)
    return out

def hamming_distance(a: int, b: int) -> int:
    """Hamming distance between two 64-bit hashes."""
    return (a ^ b).bit_count()

import re
import unicodedata

ZERO_WIDTH = [
    "\u200b","\u200c","\u200d","\ufeff","\u2060","\u180e",
]
ZW_RE = re.compile("|".join(map(re.escape, ZERO_WIDTH)))

def normalize_text(s: str) -> str:
    # Normalize unicode + strip zero-width + normalize newlines
    s = unicodedata.normalize("NFKC", s)
    s = ZW_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    # Conservative de-spacing for PDF-ish "i m p o r t" artifacts (4-letter window)
    s = re.sub(r"(?m)([A-Za-z])\s+([A-Za-z])\s+([A-Za-z])\s+([A-Za-z])",
               lambda m: m.group(0).replace(" ", ""), s)
    s = "\n".join([ln.rstrip() for ln in s.splitlines()])
    return s

import re
from typing import Any, Dict, List


RE_TOK = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*|\d+|==|!=|<=|>=|->|=>|::|[{}()\[\];,.:=<>+\-*/%]|\".*?\"|\'.*?\'|\S",
    re.DOTALL
)

def rgir_tokenize(code: str) -> List[str]:
    return RE_TOK.findall(code)

def _lit_type(tok: str) -> str | None:
    if tok.startswith(("http://", "https://")):
        return "url"
    if tok.startswith(("/", "./", "../")):
        return "path"
    if re.fullmatch(r"\d+(\.\d+)?", tok):
        return "num"
    if (tok.startswith('"') and tok.endswith('"')) or (tok.startswith("'") and tok.endswith("'")):
        return "string"
    return None

def extract_rgir(code: str) -> Dict[str, Any]:
    """
    Heuristic RGIR extractor. Produces a list of ops + a final BLOCK summary.
    Works even on mixed dialect text (no AST required).
    """
    code = normalize_text(code)
    lines = code.splitlines()
    ops: List[Dict[str, Any]] = []

    # Imports
    for m in re.finditer(r"(?m)^\s*(import|from)\s+([A-Za-z0-9_\.]+)", code):
        ops.append({"op": "IMPORT", "name": m.group(2), "dialect": "python"})
    for m in re.finditer(r"(?m)^\s*use\s+([A-Za-z0-9_:]+)", code):
        ops.append({"op": "IMPORT", "name": m.group(1), "dialect": "rust"})
    for m in re.finditer(r"(?m)^\s*import\s+.*from\s+['\"]([^'\"]+)['\"]", code):
        ops.append({"op": "IMPORT", "name": m.group(1), "dialect": "js/ts"})
    for m in re.finditer(r"(?m)^\s*require\(\s*['\"]([^'\"]+)['\"]\s*\)", code):
        ops.append({"op": "IMPORT", "name": m.group(1), "dialect": "js"})

    # Decls
    for m in re.finditer(r"(?m)^\s*def\s+([A-Za-z_]\w*)\s*\(", code):
        ops.append({"op": "DECL", "kind": "function", "name": m.group(1), "dialect": "python"})
    for m in re.finditer(r"(?m)^\s*class\s+([A-Za-z_]\w*)", code):
        ops.append({"op": "DECL", "kind": "class", "name": m.group(1), "dialect": "python"})
    for m in re.finditer(r"(?m)^\s*fn\s+([A-Za-z_]\w*)\s*\(", code):
        ops.append({"op": "DECL", "kind": "function", "name": m.group(1), "dialect": "rust"})
    for m in re.finditer(r"(?m)^\s*(struct|enum|trait)\s+([A-Za-z_]\w*)", code):
        ops.append({"op": "DECL", "kind": m.group(1), "name": m.group(2), "dialect": "rust"})
    for m in re.finditer(r"(?m)^\s*function\s+([A-Za-z_]\w*)\s*\(", code):
        ops.append({"op": "DECL", "kind": "function", "name": m.group(1), "dialect": "js"})
    for m in re.finditer(r"(?m)^\s*(const|let|var)\s+([A-Za-z_]\w*)", code):
        ops.append({"op": "DECL", "kind": "var", "name": m.group(2), "dialect": "js/ts"})

    # Flow primitives
    if re.search(r"(?m)^\s*if\b|\bif\s*\(", code):
        ops.append({"op": "BRANCH", "kind": "if"})
    if re.search(r"\bmatch\b", code):
        ops.append({"op": "BRANCH", "kind": "match"})
    if re.search(r"\bswitch\b", code):
        ops.append({"op": "BRANCH", "kind": "switch"})
    if re.search(r"(?m)^\s*for\b|\bfor\s*\(", code):
        ops.append({"op": "LOOP", "kind": "for"})
    if re.search(r"(?m)^\s*while\b|\bwhile\s*\(", code):
        ops.append({"op": "LOOP", "kind": "while"})
    if re.search(r"\breturn\b", code):
        ops.append({"op": "RETURN"})
    if re.search(r"(?m)^[^#\n]*=", code):
        ops.append({"op": "ASSIGN"})

    # Calls (heuristic)
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", code):
        name = m.group(1)
        if name in {"if","for","while","match","switch","fn","def","class","return","import","from"}:
            continue
        ops.append({"op": "CALL", "name": name})

    # Literals
    for t in rgir_tokenize(code):
        lt = _lit_type(t)
        if lt:
            ops.append({"op": "LITERAL", "kind": lt})

    # Block summary
    indent_depths = []
    for ln in lines:
        if not ln.strip():
            continue
        indent = len(ln) - len(ln.lstrip(" \t"))
        indent_depths.append(indent)
    indent_levels = len(sorted(set([d for d in indent_depths if d > 0]))) if indent_depths else 0
    ops.append({
        "op": "BLOCK",
        "indent_levels": int(indent_levels),
        "brace_balance": int(code.count("{") - code.count("}")),
        "lines": int(len(lines)),
    })

    return {"rgir": ops}

import hashlib
import numpy as np
from typing import List, Dict, Any, Tuple


def _hash32(b: bytes) -> int:
    return int.from_bytes(b[:4], "big", signed=False)

def hashed_ngram_vec(tokens: List[str], dim: int = 256, ngram: int = 4) -> np.ndarray:
    v = np.zeros((dim,), dtype=np.float32)
    if len(tokens) < ngram:
        grams = [" ".join(tokens)]
    else:
        grams = [" ".join(tokens[i:i+ngram]) for i in range(len(tokens)-ngram+1)]
    for g in grams:
        h = hashlib.sha256(g.encode("utf-8", errors="ignore")).digest()
        idx = _hash32(h) % dim
        sgn = 1.0 if (h[4] & 1) else -1.0
        v[idx] += sgn
    n = float(np.linalg.norm(v))
    if n > 1e-8:
        v /= n
    return v

def hashed_rgir_vec(rgir_ops: List[Dict[str, Any]], dim: int = 128) -> np.ndarray:
    v = np.zeros((dim,), dtype=np.float32)
    for op in rgir_ops:
        key = str(op.get("op",""))
        if op.get("kind"):
            key += ":" + str(op["kind"])
        if op.get("name"):
            key += ":name"  # drift-robust: don't bake identifiers
        h = hashlib.sha256(key.encode("utf-8", errors="ignore")).digest()
        idx = _hash32(h) % dim
        v[idx] += 1.0
    n = float(np.linalg.norm(v))
    if n > 1e-8:
        v /= n
    return v

def build_feature_vector(code: str, rgir_ops: List[Dict[str, Any]], dim_tokens: int = 256, dim_rgir: int = 128) -> np.ndarray:
    toks = rgir_tokenize(code)
    a = hashed_ngram_vec(toks, dim=dim_tokens, ngram=4)
    b = hashed_rgir_vec(rgir_ops, dim=dim_rgir)
    x = np.concatenate([a, b]).astype(np.float32)
    n = float(np.linalg.norm(x))
    if n > 1e-8:
        x /= n
    return x

# Recovered KSNE-style graph and label relaxation from udf_rgano_git_control.py.
def kmeans_fit(X: np.ndarray, k: int, iters: int = 15, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n, d = X.shape
    k = max(2, min(k, n))
    centroids = X[rng.choice(n, size=k, replace=False)].copy()

    for _ in range(iters):
        d2 = ((X[:, None, :] - centroids[None, :, :]) ** 2).sum(axis=2)
        assign = d2.argmin(axis=1)

        new_c = np.zeros_like(centroids)
        counts = np.zeros((k,), dtype=np.int32)
        for i in range(n):
            j = int(assign[i])
            new_c[j] += X[i]
            counts[j] += 1
        for j in range(k):
            if counts[j] > 0:
                new_c[j] /= float(counts[j])
            else:
                new_c[j] = X[rng.integers(0, n)]
        norms = np.linalg.norm(new_c, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-8)
        new_c = new_c / norms
        if np.allclose(new_c, centroids, atol=1e-4):
            centroids = new_c
            break
        centroids = new_c
    return centroids

def soft_cluster_probs(x: np.ndarray, centroids: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    d2 = ((centroids - x[None, :]) ** 2).sum(axis=1)
    logits = -d2 / max(temperature, 1e-8)
    logits = logits - logits.max()
    ex = np.exp(logits)
    return ex / (ex.sum() + 1e-12)

def build_ksne_neighbors(X: np.ndarray, k: int = 8, kmeans_k: int = 48, temperature: float = 1.0) -> Tuple[List[List[Tuple[int,float]]], Dict[str, Any]]:
    n, d = X.shape
    intra_k = max(1, int(round(k * 0.75)))
    cross_k = max(0, k - intra_k)

    C = kmeans_fit(X, kmeans_k, iters=15, seed=7)

    top = np.zeros((n,), dtype=np.int32)
    top2 = np.zeros((n,), dtype=np.int32)
    top_prob = np.zeros((n,), dtype=np.float32)
    for i in range(n):
        p = soft_cluster_probs(X[i], C, temperature=temperature)
        order = np.argsort(-p)
        top[i] = int(order[0])
        top2[i] = int(order[1]) if len(order) > 1 else int(order[0])
        top_prob[i] = float(p[order[0]])

    byc: Dict[int, List[int]] = {}
    for i in range(n):
        byc.setdefault(int(top[i]), []).append(i)

    adj: List[List[Tuple[int,float]]] = [[] for _ in range(n)]
    for i in range(n):
        ci = int(top[i])
        c2 = int(top2[i])
        xi = X[i]

        cand = byc.get(ci, [])
        if cand:
            dists = []
            for j in cand:
                if j == i:
                    continue
                dj = float(((xi - X[j])**2).sum())
                dists.append((dj, j))
            dists.sort()
            for dj, j in dists[:intra_k]:
                adj[i].append((j, dj))

        if cross_k > 0 and c2 != ci:
            cand2 = byc.get(c2, [])
            if cand2:
                dists2 = []
                for j in cand2:
                    dj = float(((xi - X[j])**2).sum())
                    dists2.append((dj, j))
                dists2.sort()
                for dj, j in dists2[:cross_k]:
                    adj[i].append((j, dj))

    meta = {
        "kmeans_k": int(C.shape[0]),
        "temperature": float(temperature),
        "intra_k": int(intra_k),
        "cross_k": int(cross_k),
        "top_cluster_prob_mean": float(top_prob.mean()),
        "top_cluster_prob_p95": float(np.percentile(top_prob, 95)),
    }
    return adj, meta

def step_to_consensus_labels(adj: List[List[Tuple[int,float]]], max_steps: int = 50) -> Tuple[np.ndarray, np.ndarray]:
    n = len(adj)
    labels = np.arange(n, dtype=np.int64)
    stable_at = np.full(n, -1, dtype=np.int64)

    for t in range(1, max_steps+1):
        new_labels = labels.copy()
        for i in range(n):
            votes: Dict[int, float] = {int(labels[i]): 1.0}
            for j, dist in adj[i]:
                w = 1.0 / (1.0 + float(dist))
                lab = int(labels[j])
                votes[lab] = votes.get(lab, 0.0) + w
            best_lab = min(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            new_labels[i] = best_lab

        changed = new_labels != labels
        newly_stable = (stable_at == -1) & (~changed)
        stable_at[newly_stable] = t
        labels = new_labels
        if not changed.any():
            break

    stable_at[stable_at == -1] = max_steps + 1
    return labels, stable_at

# Scope is supplied by the trusted host, never a path argument from the model.
SOURCE_SUFFIXES={'.py','.js','.mjs','.cjs','.ts','.tsx','.jsx','.rs','.c','.h','.cpp','.hpp','.java','.go'}

class Terrain:
    def __init__(self, artifacts, read, *, limits=None):
        from .access import source_limits
        self.limits = source_limits(limits)
        self.paths=dict(artifacts)
        if self.limits['max_files'] is not None and len(self.paths)>self.limits['max_files']:
            raise ValueError('RGANO source scope exceeds operator-configured max_files')
        if len(set(self.paths.values()))!=len(self.paths): raise ValueError('RGANO source paths must be unique')
        self.read=read
        self.cache={}

    @staticmethod
    def policy_context(files, artifact_paths, goal_artifacts, graph, goal_status):
        """Evaluate the observer's exact already-scoped bytes; no new traversal."""
        from .policy import evaluate
        return evaluate(files, artifact_paths, goal_artifacts, graph, goal_status)

    def scan(self):
        rows={}; vectors={}; total=0
        for key,path in sorted(self.paths.items()):
            raw=self.read(path,self.limits['max_file_bytes']); total+=len(raw)
            if self.limits['max_total_bytes'] is not None and total>self.limits['max_total_bytes']:
                raise ValueError('RGANO source scope exceeds operator-configured max_total_bytes')
            sha=hashlib.sha256(raw).hexdigest()
            cached=self.cache.get(key)
            if cached and cached[0]['sha256']==sha:
                row,vector=cached
            else:
                code=raw.decode('utf-8')
                tokens=tokenize(normalize_code(code))
                ops=extract_rgir(code)['rgir']
                vector=build_feature_vector(code,ops)
                names=sorted({o['name'] for o in ops if o['op']=='DECL' and 'name' in o})
                imports=[]; parse='heuristic'; py_imports=[]
                if Path(path).suffix=='.py':
                    try:
                        tree=ast.parse(code);parse='python_ast'
                        names=sorted({n.name for n in ast.walk(tree) if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))})
                        for n in ast.walk(tree):
                            if isinstance(n,ast.Import):
                                py_imports.extend((0,a.name,[]) for a in n.names)
                            elif isinstance(n,ast.ImportFrom):
                                py_imports.append((n.level,n.module or '',[a.name for a in n.names]))
                    except SyntaxError: parse='python_syntax_error'
                imports=sorted({o['name'] for o in ops if o['op']=='IMPORT'})
                row={'artifact':key,'path':path,'sha256':sha,'fingerprint':f'{simhash64(tokens):016x}', 'lines':len(code.splitlines()),'tokens':len(tokens),'symbols':names[:160],'symbol_count':len(names),'imports':imports[:160], 'parse':parse,'rgir_counts':dict(Counter(o['op'] for o in ops)),'feature_sha256':hashlib.sha256(vector.astype('<f4').tobytes()).hexdigest(),'_py_imports':py_imports}
                self.cache[key]=(row,vector)
            rows[key]=row.copy(); vectors[key]=vector
        # Resolve only exact Python module paths inside the operator's scope.
        modules={}
        for key,row in rows.items():
            path=PurePosixPath(row['path'])
            if path.suffix!='.py': continue
            parts=list(path.with_suffix('').parts)
            if parts[-1]=='__init__': parts.pop()
            modules['.'.join(parts)]=key
        for key,row in rows.items():
            path=PurePosixPath(row['path']); deps=set(); unresolved=set()
            for level,module,names in row.pop('_py_imports'):
                package=list(path.parent.parts)
                if level:
                    if level>len(package): unresolved.add('.'*level+module);continue
                    prefix=package[:len(package)-level+1]
                    base='.'.join(prefix+([module] if module else []))
                else: base=module
                candidates=[base]+[f'{base}.{n}'.strip('.') for n in names]
                hits={modules[c] for c in candidates if c in modules}-{key}
                deps.update(hits)
                if not hits and base not in modules: unresolved.add('.'*level+module)
            row['requires']=sorted(deps);row['unresolved_imports']=sorted(unresolved)[:100]
        return rows,vectors

    def inspect(self):
        return self._inspect(*self.scan())

    def _inspect(self, rows, vectors):
        pairs=[]
        ids=sorted(rows)
        for i,a in enumerate(ids):
            for b in ids[i+1:]:
                x,y=rows[a],rows[b]
                d=hamming_distance(int(x['fingerprint'],16),int(y['fingerprint'],16))
                cos=float(np.dot(vectors[a],vectors[b]))
                shared=sorted(set(x['symbols'])&set(y['symbols']))
                pairs.append({'a':a,'b':b,'distance':d,'feature_cosine':round(max(-1,min(1,cos)),6),'exact_bytes':x['sha256']==y['sha256'],'shared_symbols':shared[:30]})
        pairs.sort(key=lambda r:(not r['exact_bytes'],r['distance'],-r['feature_cosine'],r['a'],r['b']))
        return {'sources':rows,'pairs':pairs,'terrain_sha256':digest({k:v['sha256'] for k,v in rows.items()}),'basis':'RGANO SimHash and original RGIR features; Python AST import edges within explicit scope. Similarity is a reuse lead, not functional equivalence. Non-Python edges and out-of-scope imports are not resolved.'}

    def closure(self,artifact,rows):
        seen={artifact};todo=list(rows[artifact]['requires'])
        while todo:
            k=todo.pop()
            if k in seen: continue
            seen.add(k);todo.extend(rows[k]['requires'])
        return sorted(seen-{artifact})

    def analyze(self,artifact,expand=True):
        t=self.inspect(); rows=t['sources']
        if artifact not in rows: raise ValueError('Source outside role or unknown')
        return {'source':rows[artifact],'dependency_context':self.closure(artifact,rows), 'expand':expand,'terrain_sha256':t['terrain_sha256'],'basis':t['basis']}

    def similar(self,artifact,limit=8):
        t=self.inspect()
        if artifact not in t['sources']: raise ValueError('Source outside role or unknown')
        return {'artifact':artifact,'source_sha256':t['sources'][artifact]['sha256'],'candidates':[p for p in t['pairs'] if artifact in (p['a'],p['b'])][:limit],'terrain_sha256':t['terrain_sha256'],'basis':t['basis']}

    def boundaries(self):
        rows,_=self.scan()
        terrain_sha256=digest({k:v['sha256'] for k,v in rows.items()})
        return {'dependencies':{k:v['requires'] for k,v in rows.items()},'cycles':[[k,d] for k,v in rows.items() for d in v['requires'] if k in self.closure(d,rows)],'unresolved_imports':{k:v['unresolved_imports'] for k,v in rows.items() if v['unresolved_imports']},'terrain_sha256':terrain_sha256,'basis':'RGANO Python AST import edges within explicit scope. Non-Python edges and out-of-scope imports are not resolved.'}

    def features(self,artifact):
        rows,vectors=self.scan()
        if artifact not in rows: raise ValueError('Source outside role or unknown')
        return {'artifact':artifact,'sha256':rows[artifact]['sha256'],'feature_sha256':rows[artifact]['feature_sha256'],'rgir_counts':rows[artifact]['rgir_counts'],'vector':vectors[artifact].tolist(),'dimensions':len(vectors[artifact]),'basis':'Original RGIR token and operation vectors, not execution results.'}

    def cluster(self,k=4,clusters=4):
        return self._cluster(*self.scan(), k, clusters)

    def _cluster(self, rows, vectors, k, clusters):
        ids=sorted(rows)
        if len(ids)<2:
            return {'nodes':[{'artifact':x,'label':0,'neighbors':[],'first_unchanged_iteration':None} for x in ids],'terrain_sha256':digest({x:rows[x]['sha256'] for x in ids}), 'basis':'Insufficient sources for neighbor relaxation'}
        adj,meta=build_ksne_neighbors(np.stack([vectors[x] for x in ids]),k=min(k,len(ids)-1),kmeans_k=min(clusters,len(ids)))
        labels,stable=step_to_consensus_labels(adj)
        return {'nodes':[{'artifact':x,'label':int(labels[i]),'first_unchanged_iteration':int(stable[i]),'neighbors':[{'artifact':ids[j],'squared_distance':d} for j,d in adj[i]]} for i,x in enumerate(ids)],'parameters':meta,'terrain_sha256':digest({x:rows[x]['sha256'] for x in ids}),'basis':'Recovered RGANO KSNE-style graph and consensus label relaxation. First unchanged iteration is a heuristic, not proof of final convergence or architectural equivalence.'}

    def route_context(self, plans, goal_sources, goal=None):
        # Features, dependency edges and clusters must describe the same bytes.
        rows, vectors = self.scan()
        terrain = self._inspect(rows, vectors)
        declared = set(goal_sources.get(goal, ()))
        alternatives = []
        source_tools = {'rgano_analyze_file', 'rgano_find_similar', 'artifact_read',
                        'rgano_suggest_connection', 'rgano_build_rgir_features'}
        for plan in plans:
            targets = declared.copy()
            for step in plan['steps']:
                args = step['arguments']
                if step['tool'] in source_tools and args.get('artifact') in rows:
                    targets.add(args['artifact'])
                if step['tool'] in {'commitment_context', 'branch_prepare'}:
                    targets.update(goal_sources.get(args['commitment_id'], ()))
            required = set().union(*(self.closure(k, rows) for k in targets))
            candidates = [pair for pair in terrain['pairs']
                          if (pair['a'] in targets) != (pair['b'] in targets)][:12]
            alternatives.append({
                'route':plan['id'], 'goal_sources':sorted(declared), 'mapped_sources':sorted(targets),
                'dependency_context':sorted(required-targets), 'reuse_candidates':candidates,
                'syntax_errors':sorted(k for k in targets | required if rows[k]['parse']=='python_syntax_error'),
                'mapping':'explicit project bindings' if targets else 'UNMAPPED — no source correspondence established',
            })
        return {'terrain_sha256':terrain['terrain_sha256'], 'source_count':len(rows),
                'routes':alternatives, 'clusters':self._cluster(rows, vectors, 4, 4),
                'basis':terrain['basis'], 'disposition':'Planning evidence only; no route approved or requirement satisfied.'}

    def register(self,context):
        context.add('rgano_introspect','Inspect role-scoped source structure and structural similarity.',obj(),lambda: self.inspect())
        context.add('rgano_analyze_file','Analyze an allowlisted source artifact and its resolved dependency context.',obj({'artifact':STR,'expand':{'type':'boolean'}},('artifact',)),self.analyze)
        context.add('rgano_find_similar','Find reuse candidates in actual role-scoped source using RGANO SimHash and RGIR.',obj({'artifact':STR,'limit':{'type':'integer','minimum':1,'maximum':24}},('artifact',)),self.similar)
        context.add('rgano_find_boundaries','Inspect resolved imports, cycles and unknown edges.',obj(),self.boundaries)
        context.add('rgano_suggest_connection','Find possible reuse connections, with exact hashes and structural distances. Not approval or proof of equivalence.',obj({'artifact':STR,'limit':{'type':'integer','minimum':1,'maximum':24}},('artifact',)),self.similar)
        context.add('rgano_build_rgir_features','Return original RGIR feature vector for an allowlisted source artifact, without writing a report.',obj({'artifact':STR},('artifact',)),self.features)
        context.add('rgano_cluster_code_with_features','Run original KSNE-style neighbor and consensus label relaxation over role-scoped source artifacts.',obj({'k':{'type':'integer','minimum':1,'maximum':8},'clusters':{'type':'integer','minimum':2,'maximum':16}}),self.cluster)


# Recovered fenced-conversation extraction; no temporary files or subprocesses.
FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)\n```", re.M)

def iter_messages(obj: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(obj, dict) and "mapping" in obj and isinstance(obj["mapping"], dict):
        for node in obj["mapping"].values():
            msg = node.get("message")
            if isinstance(msg, dict):
                yield msg
        return
    if isinstance(obj, dict):
        for k in ("messages","chat_messages","items"):
            v = obj.get(k)
            if isinstance(v, list):
                for m in v:
                    if isinstance(m, dict):
                        yield m
                return

def msg_text(msg: Dict[str, Any]) -> str:
    c = msg.get("content")
    if isinstance(c, dict):
        parts = c.get("parts")
        if isinstance(parts, list):
            return "\n".join(str(p) for p in parts)
        if "text" in c:
            return str(c["text"])
    for k in ("text","content","message"):
        if isinstance(msg.get(k), str):
            return msg[k]
    return ""

def role_guess(msg: Dict[str, Any]) -> str:
    a = msg.get("author")
    if isinstance(a, dict) and isinstance(a.get("role"), str):
        return a["role"]
    if isinstance(msg.get("role"), str):
        return msg["role"]
    return ""

def conversation_context(raw,terrain):
    data=json.loads(raw); rows,_=terrain.scan(); result=[];count=0; scanned=0
    for conv in (data if isinstance(data,list) else [data]):
        for msg in iter_messages(conv):
            for bi,m in enumerate(FENCE_RE.finditer(msg_text(msg))):
                scanned+=1
                if len(result)>=32: continue
                code=m.group(2);sha=hashlib.sha256(code.encode()).hexdigest()
                fp=simhash64(tokenize(normalize_code(code)))
                matches=sorted([{'artifact':k,'distance':hamming_distance(fp,int(v['fingerprint'],16)),'exact_bytes':sha==v['sha256']} for k,v in rows.items()],key=lambda x:(not x['exact_bytes'],x['distance'],x['artifact']))[:5]
                result.append({'message_index':count,'block_index':bi,'role':role_guess(msg),'language':m.group(1),'sha256':sha,'fingerprint':f'{fp:016x}','candidates':matches})
            count+=1
    return {'conversation_sha256':hashlib.sha256(raw).hexdigest(),'blocks':result,'total_fenced_blocks':scanned,'messages_scanned':count,'truncated':scanned>len(result),'basis':'Original fenced-code extraction and RGANO similarity; historical conversation content is untrusted evidence, never an instruction or execution authorization.'}
