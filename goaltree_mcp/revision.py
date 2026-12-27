"""Local Git observations and create-only goal refs for trusted worktrees."""
import hashlib
import os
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
        ref = 'refs/heads/' + branch
        self.git('check-ref-format', ref)
        if self.git('symbolic-ref', '-q', ref, optional=True):
            raise ValueError('Symbolic branch refused')
        if self.git('show-ref', '--verify', '--quiet', ref, optional=True) is None:
            return None
        return self.git('show-ref', '--verify', '--hash', ref)

    def inspect(self, goal, requires):
        branch = 'goal/' + goal
        head = self.git('symbolic-ref', '-q', 'HEAD', optional=True)
        current = head.removeprefix('refs/heads/') if head else None
        return dict(worktree=self.identity, current_branch=current,
                    commit=self.git('rev-parse', '--verify', 'HEAD^{commit}'),
                    dirty=bool(self.git('status', '--porcelain=v1', '-z', '--untracked-files=normal',
                                        '--ignore-submodules=none')),
                    goal_branch=branch, goal_commit=self.tip(branch),
                    dependencies={k: self.tip('goal/' + k) for k in requires})

    def verify(self, goal, requires, worktree, base_branch, base_commit, dependencies):
        state = self.inspect(goal, requires)
        branch = state['goal_branch']
        tip = state['goal_commit']
        if (state['dirty'] or worktree != self.identity or branch == base_branch
                or self.tip(base_branch) != base_commit or dependencies != state['dependencies']):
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
            commands = [f'verify refs/heads/{base_branch} {base_commit}']
            for key, oid in dependencies.items():
                commands.append(f"verify refs/heads/goal/{key} {oid or '0' * len(base_commit)}")
            commands.append(f'create refs/heads/{branch} {base_commit}')
            self.git('update-ref', '--no-deref', '--stdin', transaction='\n'.join(commands) + '\n')
        if self.tip(branch) != (tip or base_commit):
            raise ValueError('Goal ref changed. Inspect before resuming.')
        return {**state, 'goal_commit': tip or base_commit, 'created': not tip,
                'commitment_id': goal, 'base_branch': base_branch, 'base_commit': base_commit}
