"""Local Git observations and create-only goal refs for trusted worktrees."""
import hashlib
import os
import re
import subprocess


class Repository:
    def __init__(self, root):
        self.root = root
        if not (root / '.git').exists() or self.git('rev-parse', '--show-toplevel') != str(root):
            raise ValueError('Manifest must be at the worktree root')
        common = self.git('rev-parse', '--path-format=absolute', '--git-common-dir')
        self.identity = hashlib.sha256(os.fsencode(common) + b'\0' + os.fsencode(root)).hexdigest()

    def git(self, *args, optional=False, transaction=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
        try:
            result = subprocess.run(
                ['git', '--no-replace-objects', '-c', 'core.hooksPath=' + os.devnull,
                 '-c', 'core.fsmonitor=false', *args], cwd=self.root, env=env,
                input=(transaction or "").encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('Git unavailable or timed out. Inspect refs before retrying.') from None
        if optional and result.returncode == 1:
            return None
        if result.returncode:
            raise ValueError('Git verification or ref operation failed')
        return result.stdout.decode().rstrip('\n')

    def blob(self, commit, path):
        obj = commit + ':' + path
        if int(self.git('cat-file', '-s', obj)) > 512 * 1024:
            raise ValueError('Baseline file exceeds read budget')
        return self.git('cat-file', 'blob', obj)

    def tip(self, branch):
        return self.ref_tip('refs/heads/' + branch)

    def resolve(self, branch):
        # A clone usually has one local branch. Never fetch or inspect remote URLs.
        for namespace in ('refs/heads/', 'refs/remotes/origin/'):
            ref = namespace + branch
            tip = self.ref_tip(ref)
            if tip:
                return ref, tip
        return None, None

    def ref_tip(self, ref):
        self.git('check-ref-format', ref)
        if self.git('symbolic-ref', '-q', ref, optional=True):
            raise ValueError('Symbolic branch refused')
        if self.git('show-ref', '--verify', '--quiet', ref, optional=True) is None:
            return None
        return self.git('show-ref', '--verify', '--hash', ref)

    def freshness(self, branch, observed):
        """Compare against the last fetch without contacting or mutating origin."""
        if not isinstance(observed, str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', observed):
            raise ValueError('Expected a full observed commit')
        ref = 'refs/heads/' + branch
        local = self.ref_tip(ref)
        cached = self.ref_tip('refs/remotes/origin/' + branch)
        head = self.git('rev-parse', '--verify', 'HEAD^{commit}')
        current = self.git('symbolic-ref', '-q', 'HEAD', optional=True)
        if current != ref or head != observed or local != observed or (cached and cached != observed):
            state = 'STALE'
        else:
            state = 'CURRENT_AT_FETCH' if cached else 'UNVERIFIED'
        return dict(state=state, ref=ref, observed=observed, head=head, local=local,
                    origin_at_fetch=cached)

    def build(self, version, base, tip):
        """Count each first-parent step once, including empty and merge commits."""
        if not isinstance(version, str) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){3}', version):
            raise ValueError('Expected a four-component branch version')
        if not isinstance(base, str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', base):
            raise ValueError('Expected a pinned branch origin')
        count = int(self.git('rev-list', '--first-parent', '--count', base+'..'+tip))
        if self.git('rev-parse', '--verify', f'{tip}~{count}') != base:
            raise ValueError('Branch origin is outside first-parent history')
        return dict(branch_version=version, branch_base_commit=base, commit=tip,
                    commit_count=count, development_version=f'{version}.dev{count}')

    def inspect(self, goal, requires):
        branch = 'goal/' + goal
        head = self.git('symbolic-ref', '-q', 'HEAD', optional=True)
        current = head.removeprefix('refs/heads/') if head else None
        ref, tip = self.resolve(branch)
        dependencies = {key: self.resolve('goal/' + key) for key in requires}
        return dict(worktree=self.identity, current_branch=current,
                    commit=self.git('rev-parse', '--verify', 'HEAD^{commit}'),
                    dirty=bool(self.git('status', '--porcelain=v1', '-z', '--untracked-files=normal',
                                        '--ignore-submodules=none')),
                    goal_branch=branch, goal_ref=ref, goal_commit=tip,
                    dependency_refs={k: pair[0] for k,pair in dependencies.items()},
                    dependencies={k: pair[1] for k,pair in dependencies.items()})

    def verify(self, goal, requires, worktree, base_branch, base_commit, dependencies):
        state = self.inspect(goal, requires)
        branch = state['goal_branch']
        tip = state['goal_commit']
        state['base_ref'], base_tip = self.resolve(base_branch)
        if tip and state['goal_ref'] != 'refs/heads/' + branch:
            raise ValueError('Existing origin goal branch. Check it out locally before reuse.')
        if (state['dirty'] or worktree != self.identity or branch == base_branch
                or not base_tip or base_tip != base_commit or dependencies != state['dependencies']):
            raise ValueError('Dirty worktree or stale branch binding')
        expected = {base_branch: base_commit}
        if tip:
            expected[branch] = tip
        if expected.get(state['current_branch']) != state['commit']:
            raise ValueError('Expected the authorized base or existing goal branch')
        for commit in dependencies.values():
            if commit:
                self.git('merge-base', '--is-ancestor', commit, base_commit)
        if tip:
            self.git('merge-base', '--is-ancestor', base_commit, tip)
        return state

    def prepare(self, goal, requires, worktree, base_branch, base_commit, dependencies):
        state = self.verify(goal, requires, worktree, base_branch, base_commit, dependencies)
        branch, tip = state['goal_branch'], state['goal_commit']
        if not tip:
            # Git validates ref names above. Only observed full object IDs enter the transaction.
            zero = '0' * len(base_commit)
            expected = {'refs/remotes/origin/' + branch: zero}

            def pin(name, ref, oid):
                local = 'refs/heads/' + name
                if ref != local:
                    expected[local] = zero
                expected[ref or 'refs/remotes/origin/' + name] = oid or zero

            pin(base_branch, state['base_ref'], base_commit)
            for key, oid in dependencies.items():
                pin('goal/' + key, state['dependency_refs'][key], oid)
            commands = [f'verify {ref} {oid}' for ref, oid in expected.items()]
            commands.append(f'create refs/heads/{branch} {base_commit}')
            self.git('update-ref', '--no-deref', '--stdin', transaction='\n'.join(commands) + '\n')
        if self.tip(branch) != (tip or base_commit):
            raise ValueError('Goal ref changed. Inspect before resuming.')
        return {**state, 'goal_ref': 'refs/heads/' + branch, 'goal_commit': tip or base_commit, 'created': not tip,
                'commitment_id': goal, 'base_branch': base_branch, 'base_commit': base_commit}

def current_build(root, goals):
    """Only derive an identity when the local history verifies the declared fork."""
    try:
        repo = Repository(root)
        ref = repo.git('symbolic-ref', '-q', 'HEAD', optional=True)
        prefix = 'refs/heads/goal/'
        if not ref or not ref.startswith(prefix):
            return None
        goal = ref[len(prefix):]
        declaration = goals.get(goal, {})
        origin = declaration.get('branch_base_commit', declaration.get('release_base_commit'))
        if origin and 'branch_version' in declaration:
            tip = repo.tip('goal/' + goal)
            if tip:
                return dict(goal=goal, **repo.build(declaration['branch_version'], origin, tip))
    except (OSError, ValueError):
        return None
    return None
