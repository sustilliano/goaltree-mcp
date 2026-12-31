"""Read-only GitHub dependency evidence, projected onto operator-owned GoalTree links."""
from datetime import date
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, unquote
from urllib.request import Request, urlopen

from .graph import dependency_order
from .core import digest

API = 'https://api.github.com'
PAGE_SIZE = 100
MAX_PAGES = 20
MAX_REPOSITORIES = 500
FAILED_CONCLUSIONS = ('failure', 'timed_out', 'cancelled', 'action_required', 'startup_failure')
SEVERITY_ORDER = {'critical': 5, 'high': 4, 'moderate': 3, 'medium': 3, 'low': 2, 'unknown': 1}


class GitHubAPIError(Exception):
    def __init__(self, state, message, status=None, url=None):
        super().__init__(message)
        self.state = state
        self.status = status
        self.url = url


class GitHubClient:
    """Minimal HTTPS-only GitHub API reader. No write methods are exposed."""
    def __init__(self, token=None, opener=None):
        self.token = token or os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        if not self.token:
            raise GitHubAPIError('inaccessible', 'Set GH_TOKEN or GITHUB_TOKEN for read-only GitHub access.')
        self.opener = opener or urlopen

    def get(self, path, params=None):
        if not path.startswith('/') or path.startswith('//') or '..' in path.split('/'):
            raise ValueError('Invalid GitHub API path')
        query = urlencode(params or {})
        url = API + path + (('?' + query) if query else '')
        request = Request(url, headers={
            'Accept': 'application/vnd.github+json',
            'Authorization': 'Bearer ' + self.token,
            'User-Agent': 'GoalTree-MCP',
            'X-GitHub-Api-Version': '2022-11-28',
        }, method='GET')
        try:
            with self.opener(request, timeout=20) as response:
                return json.loads(response.read()), response.geturl()
        except HTTPError as error:
            body = error.read(65536)
            message = 'GitHub API returned HTTP ' + str(error.code)
            try:
                detail = json.loads(body).get('message', '')
            except (ValueError, AttributeError):
                detail = ''
            if detail:
                message += ': ' + str(detail)[:300]
            disabled = (error.code == 403 and 'dependabot alerts are disabled' in detail.lower())
            state = 'disabled' if disabled else 'unavailable' if error.code in (404, 410) else 'inaccessible'
            raise GitHubAPIError(state, message, error.code, url) from None
        except URLError:
            raise GitHubAPIError('inaccessible', 'GitHub API request could not be completed.', url=url) from None

    def items(self, path, params=None):
        rows, urls = [], []
        for page in range(1, MAX_PAGES + 1):
            query = {**(params or {}), 'per_page': PAGE_SIZE, 'page': page}
            response, url = self.get(path, query)
            if not isinstance(response, list):
                raise ValueError('GitHub list endpoint returned an invalid response')
            rows.extend(response)
            urls.append(url)
            if len(response) < PAGE_SIZE:
                return rows, urls
        raise GitHubAPIError('inaccessible', 'GitHub pagination limit exceeded.', url=urls[-1] if urls else None)

    def workflow_runs(self, path, since):
        rows, urls = [], []
        for page in range(1, MAX_PAGES + 1):
            response, url = self.get(path, {'created': '>=' + since, 'per_page': PAGE_SIZE, 'page': page})
            batch = response.get('workflow_runs') if isinstance(response, dict) else None
            if not isinstance(batch, list):
                raise ValueError('GitHub Actions endpoint returned an invalid response')
            rows.extend(batch)
            urls.append(url)
            if len(rows) >= response.get('total_count', 0) or len(batch) < PAGE_SIZE:
                return rows, urls
        raise GitHubAPIError('inaccessible', 'GitHub Actions pagination limit exceeded.', url=urls[-1] if urls else None)

    def check_runs(self, path):
        rows, urls = [], []
        for page in range(1, MAX_PAGES + 1):
            response, url = self.get(path, {'per_page': PAGE_SIZE, 'page': page})
            batch = response.get('check_runs') if isinstance(response, dict) else None
            if not isinstance(batch, list):
                raise ValueError('GitHub check-runs endpoint returned an invalid response')
            rows.extend(batch)
            urls.append(url)
            if len(rows) >= response.get('total_count', 0) or len(batch) < PAGE_SIZE:
                return rows, urls
        raise GitHubAPIError('inaccessible', 'GitHub check-runs pagination limit exceeded.', url=urls[-1] if urls else None)


def package_key(purl):
    """Canonicalize a package URL while deliberately dropping its version."""
    if not isinstance(purl, str) or not purl.startswith('pkg:') or len(purl) > 512:
        return None
    locator = purl[4:].split('?', 1)[0].split('#', 1)[0]
    ecosystem, separator, name = locator.partition('/')
    if not separator or not ecosystem or not name:
        return None
    version_at = name.rfind('@')
    if version_at > name.rfind('/'):
        name = name[:version_at]
    name = unquote(name).strip().lower()
    ecosystem = ecosystem.strip().lower()
    if ecosystem == 'pypi':
        name = re.sub(r'[-_.]+', '-', name)
    if not name or not re.fullmatch(r'[a-z0-9.+_-]+', ecosystem):
        return None
    return 'pkg:' + ecosystem + '/' + name


def validate_goal_map(value):
    """Validate explicit GoalTree-to-package links; no relationship is inferred."""
    if not isinstance(value, dict) or set(value) - {'schema_version', 'repositories'}:
        raise ValueError('Invalid dependency-health goal map')
    if value.get('schema_version') != 1 or not isinstance(value.get('repositories'), dict):
        raise ValueError('Unsupported dependency-health goal map')
    if len(value['repositories']) > MAX_REPOSITORIES:
        raise ValueError('Dependency-health goal map is too large')
    output = {'schema_version': 1, 'repositories': {}}
    for repository, definition in value['repositories'].items():
        if (not isinstance(repository, str)
                or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository)
                or not isinstance(definition, dict)
                or set(definition) - {'source_url', 'source_sha256', 'goals'}):
            raise ValueError('Invalid repository entry in dependency-health goal map')
        source_url = definition.get('source_url', '')
        source_sha = definition.get('source_sha256', '')
        goals = definition.get('goals')
        if (not isinstance(source_url, str) or (source_url and not source_url.startswith('https://'))
                or not isinstance(source_sha, str)
                or (source_sha and not re.fullmatch('[0-9a-f]{64}', source_sha))
                or not isinstance(goals, dict) or len(goals) > 256):
            raise ValueError('Invalid repository goal mapping')
        clean = {}
        for goal_id, goal in goals.items():
            if (not isinstance(goal_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', goal_id)
                    or not isinstance(goal, dict)
                    or set(goal) - {'requires', 'dependency_packages', 'artifacts', 'status', 'description'}):
                raise ValueError('Invalid goal mapping')
            requires = goal.get('requires', [])
            packages = goal.get('dependency_packages', [])
            artifacts = goal.get('artifacts', [])
            if (not isinstance(requires, list) or any(not isinstance(v, str) for v in requires)
                    or len(requires) != len(set(requires))
                    or not isinstance(packages, list) or any(package_key(v) != v for v in packages)
                    or len(packages) != len(set(packages))
                    or not isinstance(artifacts, list) or any(not isinstance(v, str) or len(v) > 512 for v in artifacts)
                    or len(artifacts) != len(set(artifacts))):
                raise ValueError('Invalid goal dependencies or artifacts')
            clean[goal_id] = {
                'requires': requires,
                'dependency_packages': packages,
                'artifacts': artifacts,
                'status': str(goal.get('status', 'UNKNOWN'))[:32],
                'description': str(goal.get('description', ''))[:1000],
            }
        dependency_order({key: row['requires'] for key, row in clean.items()})
        output['repositories'][repository] = {
            'source_url': source_url,
            'source_sha256': source_sha,
            'goals': clean,
        }
    return output


def _source_error(error):
    return {
        'state': error.state,
        'count': None,
        'items': [],
        'error': str(error),
        'http_status': error.status,
        'source_url': error.url,
    }


def _goal_links(repository, packages, goal_map, repository_scope=False, artifact_path=None):
    entry = goal_map.get(repository)
    if not entry:
        return {'state': 'unmapped', 'direct': [], 'downstream': [], 'source_url': None}
    goals = entry['goals']
    if repository_scope:
        return dict(state='repository_only', direct=[], downstream=[], source_url=None)
    direct = set()
    wanted = set(packages)
    for goal_id, goal in goals.items():
        if wanted.intersection(goal['dependency_packages']):
            direct.add(goal_id)
        if artifact_path:
            relative = artifact_path.strip('/')
            if any(path.strip('/').startswith(relative.rstrip('/') + '/') or path.strip('/') == relative
                   for path in goal['artifacts']):
                direct.add(goal_id)
    reverse = {goal: set() for goal in goals}
    for goal, definition in goals.items():
        for prerequisite in definition['requires']:
            if prerequisite not in goals:
                raise ValueError('Goal map prerequisite is missing: ' + prerequisite)
            reverse[prerequisite].add(goal)
    downstream = set()
    frontier = list(direct)
    while frontier:
        current = frontier.pop()
        for child in reverse[current]:
            if child not in direct and child not in downstream:
                downstream.add(child)
                frontier.append(child)
    return {
        'state': 'linked' if direct else 'no_matching_goal',
        'goal_source': 'local_manifest' if entry.get('local_manifest') else 'historical_unverified',
        'direct': sorted(direct),
        'downstream': sorted(downstream),
        'source_url': entry['source_url'] or None,
        'source_sha256': entry['source_sha256'] or None,
    }


def _purl_package(package):
    purls = [
        ref.get('referenceLocator')
        for ref in package.get('externalRefs', [])
        if ref.get('referenceType') == 'purl'
    ]
    keys = sorted({key for key in (package_key(purl) for purl in purls) if key})
    version = package.get('versionInfo')
    versions = [version] if isinstance(version, str) and version.strip() and version.upper() != 'NOASSERTION' else []
    if not versions:
        versions = sorted({
            unquote(purl.rsplit('@', 1)[1].split('?', 1)[0])
            for purl in purls
            if '@' in purl.rsplit('/', 1)[-1]
        })
    return keys, versions, sorted(purls)


def _aggregate_ci(checks):
    relevant = [
        row for row in checks
        if ((row.get('app') or {}).get('slug') or '').lower() != 'dependabot'
        and not str(row.get('name', '')).lower().startswith('graph update:')
    ]
    if not relevant:
        return {'state': 'not_observed', 'checks': [], 'basis': 'No project checks were returned for this dependency-update PR.'}
    if any(row.get('status') != 'completed' for row in relevant):
        state = 'pending'
    elif any(row.get('conclusion') in FAILED_CONCLUSIONS for row in relevant):
        state = 'failed'
    elif all(row.get('conclusion') == 'success' for row in relevant):
        state = 'passed'
    else:
        state = 'unknown'
    return {
        'state': state,
        'checks': [{
            'name': row.get('name'),
            'app': (row.get('app') or {}).get('name'),
            'status': row.get('status'),
            'conclusion': row.get('conclusion'),
            'url': row.get('html_url') or row.get('details_url'),
        } for row in relevant],
        'basis': 'GitHub check runs on the exact Dependabot PR head SHA; graph refreshes are excluded.',
    }


def _priority(kind, severity='unknown', fix_available=False, direct_count=0, downstream_count=0):
    if kind in ('alerts_disabled', 'dependency_graph_unavailable', 'dependency_graph_partial', 'graph_refresh'):
        return {'score': 0, 'band': 'info', 'factors': {'direct_goal_count': 0, 'downstream_goal_count': 0}}
    base = {
        'security_alert': 100 + SEVERITY_ORDER.get(severity, 1) * 10,
        'project_ci_failure': 85,
        'project_ci_pending': 55,
        'dependency_update_pr': 40,
    }.get(kind, 10)
    score = base + (5 if fix_available else 0) + min(direct_count, 5) * 2 + min(downstream_count, 9)
    band = 'critical' if score >= 150 else 'high' if score >= 80 else 'medium' if score >= 45 else 'low' if score else 'info'
    return {'score': score, 'band': band, 'factors': {
        'severity': severity,
        'fix_available': bool(fix_available),
        'direct_goal_count': direct_count,
        'downstream_goal_count': downstream_count,
    }}


def planning_input(result, repository, goals, manifest_sha, source_sha, *, captured_at=None):
    """Rebuild links from local visible goals. Never import saved links, scores or gates."""
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Invalid goal repository')
    rows = [r for r in result['repositories'] if r['repository'] == repository]
    plan = dict(repository=repository, manifest_sha256=manifest_sha,
                source_manifest_sha256=source_sha, captured_at=captured_at,
                state='UNAVAILABLE', ranked=[], findings=[], coverage={}, graph_refreshes=0,
                basis='Advisory snapshot only. Missing findings do not establish health or approval.')
    if (len(rows) != 1 or repository.split('/')[0].casefold() != str(result.get('owner')).casefold()):
        return plan
    row = rows[0]
    plan['coverage'] = {k: row.get(k, {}).get('state', 'unknown') for k in
                        ('security_alerts', 'dependency_graph', 'project_ci')}
    signals = [s for s in result['signals'] if s['repository'] == repository]
    plan['graph_refreshes'] = len({s['id'] for s in signals if s['kind'] == 'graph_refresh'})
    if not source_sha or source_sha != manifest_sha:
        plan['state'] = 'STALE_GOAL_SOURCE'
        return plan
    plan['state'] = 'HISTORICAL' if captured_at else 'QUERY_SNAPSHOT'
    mapping = {repository: dict(goals=goals, source_url='', source_sha256=manifest_sha)}
    prs = row.get('dependency_update_prs', {}).get('items', [])
    seen, by_goal = set(), {}
    for signal in signals:
        kind, key = signal['kind'], signal['id']
        if kind not in ('security_alert', 'project_ci_failure') or key in seen:
            continue
        number = key.rsplit(':', 1)[-1]
        if not re.fullmatch('[1-9][0-9]*', number):
            continue
        head = None
        if kind == 'security_alert':
            url = f'https://github.com/{repository}/security/dependabot/{number}'
            if (key != f'alert:{repository}:{number}' or signal.get('state') != 'open'
                    or plan['coverage']['security_alerts'] != 'available'
                    or url not in signal.get('source_urls', [])):
                continue
            packages = [signal.get('package')]
        else:
            matches = [p for p in prs if str(p.get('number')) == number and p.get('state') == 'open']
            if len(matches) != 1 or key != f'project-ci:{repository}:{number}':
                continue
            pr = matches[0]
            head, ci = pr.get('head_sha'), pr.get('project_ci', {})
            url = ci.get('source_url') or ''
            if (not re.fullmatch('[0-9a-f]{40}', head or '')
                    or url.partition('?')[0] != f'{API}/repos/{repository}/commits/{head}/check-runs'
                    or signal.get('head_sha', head) != head
                    or ci.get('state') != 'failed' or signal.get('project_ci') != ci
                    or not any(c.get('status') == 'completed' and c.get('conclusion') in FAILED_CONCLUSIONS
                               and not str(c.get('name')).lower().startswith('graph update:')
                               and str(c.get('app')).lower() != 'dependabot' for c in ci.get('checks', []))
                    or url not in signal.get('source_urls', [])):
                continue
            packages = pr['packages']
        links = _goal_links(repository, packages, mapping)
        if not links['direct']:
            continue
        seen.add(key)
        score = _priority(kind, signal.get('severity', 'unknown'),
                          kind == 'security_alert' and signal.get('fix_available') is True,
                          len(links['direct']), len(links['downstream']))['score']
        plan['findings'].append(dict(id=key, kind=kind, source_url=url, head_sha=head,
                                     score=score, direct=links['direct'], downstream=links['downstream']))
        for goal in links['direct'] + links['downstream']:
            item = by_goal.setdefault(goal, dict(goal=goal, score=0, finding_ids=[]))
            item['score'] = max(item['score'], score)
            item['finding_ids'].append(key)
    plan['ranked'] = sorted(by_goal.values(), key=lambda g: (-g['score'], g['goal']))
    return plan


class GitHubDependencyObserver:
    """Optional built-in provider for a bounded, read-only GitHub dependency query."""
    def dependency_health(self, since, goal_repository=None, goal_map=None, local_goals=None):
        try:
            start = date.fromisoformat(since).isoformat() + 'T00:00:00Z'
        except (TypeError, ValueError):
            raise ValueError('since must be an ISO date such as 2026-11-01') from None
        if since != start[:10]:
            raise ValueError('since must be an ISO date such as 2026-11-01')
        try:
            client = GitHubClient()
        except GitHubAPIError as error:
            return {
                'owner': None,
                'since': since,
                'inventory': {'state': error.state, 'count': None, 'error': str(error), 'source_url': error.url},
                'repositories': [],
                'signals': [],
                'shared_dependencies': [],
                'goal_map_sha256': None,
                'basis': 'No repository findings were evaluated because GitHub credentials were unavailable.',
            }
        try:
            identity, identity_url = client.get('/user')
            owner = identity.get('login')
            if not isinstance(owner, str) or not owner:
                raise ValueError('GitHub returned no authenticated account identity')
            mapped = validate_goal_map(goal_map or {'schema_version': 1, 'repositories': {}})
            if goal_repository is not None:
                if (not isinstance(goal_repository, str)
                        or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', goal_repository)
                        or goal_repository.split('/', 1)[0].casefold() != owner.casefold()):
                    raise ValueError('goal_repository must be a repository owned by the authenticated account')
                if goal_repository in mapped['repositories']:
                    raise ValueError('Local and external GoalTree mappings collide')
                local = local_goals or {}
                mapped['repositories'][goal_repository] = {
                    'source_url': 'https://github.com/' + goal_repository,
                    'source_sha256': '',
                    'goals': local, 'local_manifest': True,
                }
            repos, repos_urls = client.items('/user/repos', {
                'affiliation': 'owner', 'sort': 'pushed', 'direction': 'desc',
            })
        except GitHubAPIError as error:
            return {
                'owner': None,
                'since': since,
                'inventory': {'state': error.state, 'count': None, 'error': str(error), 'source_url': error.url},
                'repositories': [],
                'signals': [],
                'shared_dependencies': [],
                'goal_map_sha256': digest(mapped) if 'mapped' in locals() else None,
                'basis': 'No repository findings were evaluated because GitHub identity or inventory was unavailable.',
            }
        repos = [
            repo for repo in repos
            if (repo.get('owner', {}).get('login', '').casefold() == owner.casefold()
                and isinstance(repo.get('pushed_at'), str)
                and repo['pushed_at'] >= start)
        ]
        repository_limit_hit = len(repos) > MAX_REPOSITORIES
        repos = repos[:MAX_REPOSITORIES]
        signals, signal_ids, all_packages = [], set(), []
        summaries = []
        for repo in repos:
            name = repo['full_name']
            api_repo = '/repos/' + quote(name, safe='/')
            html = repo.get('html_url', 'https://github.com/' + name)
            repo_map = mapped['repositories']
            summary = {
                'repository': name,
                'pushed_at': repo.get('pushed_at'),
                'default_branch': repo.get('default_branch'),
                'source_url': html,
            }

            try:
                alerts, alert_url = client.items(api_repo + '/dependabot/alerts', {'state': 'open'})
                alert_state = 'available' if alerts else 'no_findings'
                summary['security_alerts'] = {
                    'state': alert_state, 'count': len(alerts), 'source_url': alert_url[0] if alert_url else html,
                }
                for alert in alerts:
                    package = alert.get('dependency', {}).get('package', {})
                    ecosystem = str(package.get('ecosystem') or 'unknown').lower()
                    # GitHub Dependabot calls the Python ecosystem `pip`; the
                    # canonical package URL ecosystem is `pypi`.
                    ecosystem = {'pip': 'pypi'}.get(ecosystem, ecosystem)
                    key = package_key(package.get('purl')) or package_key(
                        'pkg:' + ecosystem + '/' + str(package.get('name') or 'unknown')
                    ) or 'pkg:unknown/unknown'
                    advisory = alert.get('security_advisory', {})
                    severity = str(advisory.get('severity', 'unknown')).lower()
                    vulnerability = alert.get('security_vulnerability') or {}
                    fix = vulnerability.get('first_patched_version') or {}
                    patched_version = fix.get('identifier') if isinstance(fix, dict) else None
                    links = _goal_links(name, [key], repo_map)
                    signal = {
                        'kind': 'security_alert',
                        'id': 'alert:' + name + ':' + str(alert.get('number')),
                        'repository': name,
                        'package': key,
                        'severity': severity,
                        'summary': advisory.get('summary', 'Dependabot security alert'),
                        'state': alert.get('state'),
                        'fix_available': bool(patched_version),
                        'patched_version': patched_version,
                        'goal_links': links,
                        'source_urls': [alert.get('html_url') or html],
                    }
                    _add_signal(signals, signal_ids, signal)
            except GitHubAPIError as error:
                summary['security_alerts'] = {
                    'state': error.state, 'count': None, 'source_url': error.url or html, 'error': str(error),
                }
                if error.state == 'disabled':
                    links = _goal_links(name, [], repo_map, repository_scope=True)
                    signal = {
                        'kind': 'alerts_disabled',
                        'id': 'alerts-disabled:' + name,
                        'repository': name,
                        'severity': 'not_assessed',
                        'fix_available': False,
                        'summary': 'Dependabot alerts are disabled; vulnerability coverage is unknown.',
                        'goal_links': links,
                        'source_urls': ['https://github.com/' + name + '/settings/security_analysis'],
                    }
                    _add_signal(signals, signal_ids, signal)

            try:
                pr_rows, pr_urls = client.items(api_repo + '/pulls', {'state': 'all'})
                prs = [
                    pr for pr in pr_rows
                    if pr.get('user', {}).get('login') == 'dependabot[bot]'
                    and isinstance(pr.get('updated_at'), str) and pr['updated_at'] >= start
                ]
                summary['dependency_update_prs'] = {
                    'state': 'available' if prs else 'no_findings',
                    'count': len(prs),
                    'source_url': pr_urls[0] if pr_urls else html + '/pulls',
                    'items': [],
                }
                for pr in prs:
                    head_sha = pr.get('head', {}).get('sha')
                    packages = _packages_from_title(pr.get('title', ''))
                    links = _goal_links(name, packages, repo_map)
                    pr_summary = {
                        'number': pr.get('number'),
                        'title': pr.get('title'),
                        'state': pr.get('state'),
                        'updated_at': pr.get('updated_at'),
                        'head_sha': head_sha,
                        'source_url': pr.get('html_url'),
                        'packages': packages,
                        'goal_links': links,
                    }
                    try:
                        if not isinstance(head_sha, str) or not re.fullmatch('[0-9a-f]{40}', head_sha):
                            raise ValueError('Dependabot PR has no valid head commit.')
                        checks, check_urls = client.check_runs(
                            api_repo + '/commits/' + quote(head_sha, safe='') + '/check-runs'
                        )
                        ci = _aggregate_ci(checks)
                        ci['source_url'] = check_urls[0] if check_urls else pr_summary['source_url']
                    except GitHubAPIError as error:
                        ci = {'state': error.state, 'checks': [], 'error': str(error), 'source_url': error.url}
                    pr_summary['project_ci'] = ci
                    summary['dependency_update_prs']['items'].append(pr_summary)
                    signal = {
                        'kind': 'dependency_update_pr',
                        'id': 'dependabot-pr:' + name + ':' + str(pr.get('number')),
                        'repository': name,
                        'packages': packages,
                        'severity': 'not_assessed',
                        'fix_available': pr.get('state') == 'open',
                        'summary': pr.get('title') or 'Dependabot dependency update',
                        'state': pr.get('state'),
                        'project_ci': ci,
                        'goal_links': links,
                        'source_urls': [pr_summary['source_url']] if pr_summary['source_url'] else [],
                    }
                    _add_signal(signals, signal_ids, signal)
                    if ci['state'] in ('failed', 'pending'):
                        kind = 'project_ci_failure' if ci['state'] == 'failed' else 'project_ci_pending'
                        _add_signal(signals, signal_ids, {
                            'kind': kind,
                            'head_sha': head_sha,
                            'id': 'project-ci:' + name + ':' + str(pr.get('number')),
                            'repository': name,
                            'packages': packages,
                            'severity': 'not_assessed',
                            'fix_available': pr.get('state') == 'open',
                            'summary': 'Project checks are ' + ci['state'] + ' for the Dependabot PR.',
                            'project_ci': ci,
                            'goal_links': links,
                            'source_urls': [u for u in [pr_summary['source_url'], ci.get('source_url')] if u],
                        })
            except GitHubAPIError as error:
                summary['dependency_update_prs'] = _source_error(error)
                summary['dependency_update_prs']['source_url'] = error.url or html + '/pulls'

            try:
                sbom, sbom_url = client.get(api_repo + '/dependency-graph/sbom')
                document = sbom.get('sbom', {})
                package_rows = document.get('packages', [])
                packages, edges = [], []
                unidentified_package_count = 0
                id_to_package = {}
                for row in package_rows:
                    keys, versions, purls = _purl_package(row)
                    if not keys:
                        unidentified_package_count += 1
                        continue
                    item = {
                        'key': keys[0],
                        'versions': versions,
                        'purls': purls,
                        'spdx_id': row.get('SPDXID'),
                    }
                    packages.append(item)
                    all_packages.extend((name, item['key'], version, html + '/network/dependencies')
                                        for version in versions or [None])
                    if row.get('SPDXID'):
                        id_to_package[row['SPDXID']] = item['key']
                for relationship in document.get('relationships', []):
                    parent = id_to_package.get(relationship.get('spdxElementId'))
                    child = id_to_package.get(relationship.get('relatedSpdxElement'))
                    if parent and child and relationship.get('relationshipType') == 'DEPENDS_ON':
                        edges.append({'from': parent, 'to': child})
                summary['dependency_graph'] = {
                    'state': (
                        'no_findings' if not package_rows
                        else 'partial' if unidentified_package_count
                        else 'available'
                    ),
                    'package_count': len(packages),
                    'sbom_package_count': len(package_rows),
                    'unidentified_package_count': unidentified_package_count,
                    'packages': packages,
                    'relationships': edges,
                    'source_url': 'https://github.com/' + name + '/network/dependencies',
                    'api_url': sbom_url,
                }
                for item in packages:
                    links = _goal_links(name, [item['key']], repo_map)
                    summary.setdefault('dependency_goal_links', {})[item['key']] = links
                if unidentified_package_count:
                    links = _goal_links(name, [], repo_map, repository_scope=True)
                    _add_signal(signals, signal_ids, {
                        'kind': 'dependency_graph_partial',
                        'id': 'dependency-graph-partial:' + name,
                        'repository': name,
                        'severity': 'not_assessed',
                        'fix_available': False,
                        'summary': (
                            str(unidentified_package_count)
                            + ' SBOM package entries lack a usable package URL; dependency matching is incomplete.'
                        ),
                        'unidentified_package_count': unidentified_package_count,
                        'goal_links': links,
                        'source_urls': ['https://github.com/' + name + '/network/dependencies'],
                    })
            except GitHubAPIError as error:
                summary['dependency_graph'] = {
                    'state': error.state,
                    'package_count': None,
                    'sbom_package_count': None,
                    'unidentified_package_count': None,
                    'packages': [],
                    'relationships': [],
                    'source_url': error.url or html + '/network/dependencies',
                    'error': str(error),
                }
                if error.state in ('unavailable', 'inaccessible'):
                    links = _goal_links(name, [], repo_map, repository_scope=True)
                    _add_signal(signals, signal_ids, {
                        'kind': 'dependency_graph_unavailable',
                        'id': 'dependency-graph-unavailable:' + name,
                        'repository': name,
                        'severity': 'not_assessed',
                        'fix_available': False,
                        'summary': 'Dependency graph export is ' + error.state + '; package coverage is unknown.',
                        'goal_links': links,
                        'source_urls': [error.url or html + '/network/dependencies'],
                    })

            graph_packages = [
                package['key']
                for package in summary.get('dependency_graph', {}).get('packages', [])
            ]
            for pr_summary in summary.get('dependency_update_prs', {}).get('items', []):
                resolved = _resolve_package_keys(pr_summary['packages'], graph_packages)
                if resolved == pr_summary['packages']:
                    continue
                links = _goal_links(name, resolved, repo_map)
                pr_summary.update(packages=resolved, goal_links=links)
                for signal in signals:
                    if signal['id'] in (
                        'dependabot-pr:' + name + ':' + str(pr_summary['number']),
                        'project-ci:' + name + ':' + str(pr_summary['number']),
                    ):
                        signal.update(packages=resolved, goal_links=links)

            try:
                runs, run_urls = client.workflow_runs(api_repo + '/actions/runs', start[:10])
                selected = [
                    run for run in runs
                    if (run.get('actor', {}).get('login') == 'dependabot[bot]'
                        or str(run.get('head_branch', '')).startswith('dependabot/')
                        or str(run.get('name', '')).startswith('Graph Update:'))
                ]
                refreshes, workflow_checks = [], []
                for run in selected:
                    is_graph = (run.get('event') == 'dynamic'
                                or str(run.get('name', '')).startswith('Graph Update:'))
                    row = {
                        'id': run.get('id'),
                        'name': run.get('name'),
                        'event': run.get('event'),
                        'status': run.get('status'),
                        'conclusion': run.get('conclusion'),
                        'created_at': run.get('created_at'),
                        'head_sha': run.get('head_sha'),
                        'source_url': run.get('html_url'),
                    }
                    if is_graph:
                        row['kind'] = 'graph_refresh'
                        row['goal_links'] = _goal_links(
                            name, [], repo_map, artifact_path=_graph_path(run.get('name', ''))
                        )
                        refreshes.append(row)
                        signal = {
                            'kind': 'graph_refresh',
                            'id': 'graph-refresh:' + name + ':' + str(run.get('id')),
                            'repository': name,
                            'severity': 'not_assessed',
                            'fix_available': False,
                            'summary': run.get('name'),
                            'run_status': run.get('status'),
                            'conclusion': run.get('conclusion'),
                            'goal_links': row['goal_links'],
                            'source_urls': [row['source_url']] if row['source_url'] else [],
                            'actionable': False,
                            'health_claim': 'Graph refresh only; not a vulnerability scan or project test result.',
                        }
                        _add_signal(signals, signal_ids, signal)
                    else:
                        row['kind'] = 'workflow_run'
                        workflow_checks.append(row)
                summary['graph_refreshes'] = {
                    'state': 'available' if refreshes else 'no_findings',
                    'count': len(refreshes),
                    'items': refreshes,
                    'source_url': run_urls[0] if run_urls else html + '/actions',
                }
                summary['dependency_pr_workflows'] = workflow_checks
            except GitHubAPIError as error:
                summary['graph_refreshes'] = {
                    'state': error.state, 'count': None, 'items': [],
                    'source_url': error.url or html + '/actions', 'error': str(error),
                }

            prs = summary.get('dependency_update_prs', {}).get('items', [])
            if not prs:
                summary['project_ci'] = {
                    'state': 'not_observed',
                    'checks': [],
                    'basis': 'No recent Dependabot update PR head was available for project CI attribution.',
                }
            elif all(pr['project_ci']['state'] == 'passed' for pr in prs):
                summary['project_ci'] = {'state': 'passed', 'checks': [pr['project_ci'] for pr in prs]}
            elif any(pr['project_ci']['state'] == 'failed' for pr in prs):
                summary['project_ci'] = {'state': 'failed', 'checks': [pr['project_ci'] for pr in prs]}
            elif any(pr['project_ci']['state'] == 'pending' for pr in prs):
                summary['project_ci'] = {'state': 'pending', 'checks': [pr['project_ci'] for pr in prs]}
            else:
                summary['project_ci'] = {'state': 'unknown', 'checks': [pr['project_ci'] for pr in prs]}

            alerts_state = summary['security_alerts']['state']
            graph_state = summary['dependency_graph']['state']
            ci_state = summary['project_ci']['state']
            if alerts_state == 'no_findings' and graph_state == 'available':
                summary['dependency_health_state'] = 'verified_healthy'
                summary['dependency_health_basis'] = (
                    'Dependabot returned no open security alerts and the dependency graph export was available. '
                    'This does not establish project CI success.'
                )
            elif alerts_state == 'available':
                summary['dependency_health_state'] = 'findings'
                summary['dependency_health_basis'] = 'Open Dependabot security alerts were returned.'
            else:
                summary['dependency_health_state'] = 'not_verified'
                summary['dependency_health_basis'] = (
                    'Security alert coverage or dependency graph evidence is disabled or unavailable.'
                )
            summary['health_state'] = (
                'findings' if alerts_state == 'available' or ci_state == 'failed'
                else 'not_verified' if summary['dependency_health_state'] != 'verified_healthy'
                or ci_state in ('pending', 'unknown')
                else 'verified_healthy' if ci_state == 'passed'
                else 'dependency_healthy_ci_not_observed'
            )
            summaries.append(summary)

        shared = {}
        for repository, key, version, source_url in all_packages:
            row = shared.setdefault(key, {'key': key, 'repositories': {}})
            repo_row = row['repositories'].setdefault(repository, {'versions': set(), 'source_url': source_url})
            if version:
                repo_row['versions'].add(version)
        shared_dependencies = []
        for key, row in shared.items():
            if len(row['repositories']) < 2:
                continue
            shared_dependencies.append({
                'key': key,
                'repositories': [{
                    'repository': repository,
                    'versions': sorted(details['versions']),
                    'source_url': details['source_url'],
                    'goal_links': _goal_links(repository, [key], mapped['repositories']),
                } for repository, details in sorted(row['repositories'].items())],
            })
        for signal in signals:
            goals = signal.get('goal_links', {})
            if goals.get('goal_source') == 'historical_unverified':
                goals = {}
            signal['priority'] = _priority(
                signal['kind'], signal.get('severity', 'unknown'), signal.get('fix_available', False),
                len(goals.get('direct', [])), len(goals.get('downstream', [])),
            )
        signals.sort(key=lambda row: (-row['priority']['score'], row['id']))
        return {
            'owner': owner,
            'since': since,
            'inventory': {
                'state': 'limit_reached' if repository_limit_hit else 'available' if repos else 'no_findings',
                'count': len(repos),
                'limit_reached': repository_limit_hit,
                'source_url': identity_url,
                'repositories_url': repos_urls[0] if repos_urls else None,
                'basis': 'Repositories owned by the authenticated account with pushed_at on or after since.',
            },
            'repositories': summaries,
            'signals': signals,
            'shared_dependencies': sorted(shared_dependencies, key=lambda row: row['key']),
            'goal_map_sha256': digest(mapped),
            'basis': (
                'Read-only GitHub API snapshot. Empty source results are distinct from disabled or inaccessible '
                'sources. Successful dependency-graph refreshes are not security findings or project CI.'
            ),
        }


def _packages_from_title(title):
    match = re.search(r'\bbump\s+(.+?)\s+from\s+\S+\s+to\s+\S+', title, re.IGNORECASE)
    if not match:
        return []
    package = match.group(1).strip().strip('`[]')
    ecosystem = 'npm' if package.startswith('@') else 'unknown'
    return ['pkg:' + ecosystem + '/' + package.lower()]


def _resolve_package_keys(packages, graph_packages):
    """Resolve title-only ecosystem ambiguity only when the SBOM has one exact name match."""
    resolved = []
    for package in packages:
        if package.startswith('pkg:unknown/'):
            name = package.split('/', 1)[1]
            matches = [
                key for key in graph_packages
                if key.split('/', 1)[1].casefold() == name.casefold()
            ]
            if len(matches) == 1:
                package = matches[0]
        resolved.append(package)
    return resolved


def _graph_path(name):
    match = re.search(r'\b in (.+?)\s+#\d+\s*$', name)
    if not match:
        return None
    path = match.group(1).strip().strip(',')
    return path if path.startswith('/') else '/' + path


def _add_signal(signals, ids, signal):
    if signal['id'] in ids:
        return
    ids.add(signal['id'])
    signals.append(signal)
