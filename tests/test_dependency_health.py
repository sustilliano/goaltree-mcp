import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goaltree_mcp import dependency_health


class FakeClient:
    def __init__(self):
        self.owner = {'login': 'example-owner'}
        self.repositories = [
            {'full_name': 'example-owner/noalerts', 'owner': self.owner,
             'pushed_at': '2026-11-03T00:00:00Z', 'html_url': 'https://github.com/example-owner/noalerts'},
            {'full_name': 'example-owner/updates', 'owner': self.owner,
             'pushed_at': '2026-11-04T00:00:00Z', 'html_url': 'https://github.com/example-owner/updates'},
            {'full_name': 'example-owner/nofindings', 'owner': self.owner,
             'pushed_at': '2026-11-05T00:00:00Z', 'html_url': 'https://github.com/example-owner/nofindings'},
            {'full_name': 'example-owner/inaccessible', 'owner': self.owner,
             'pushed_at': '2026-11-06T00:00:00Z', 'html_url': 'https://github.com/example-owner/inaccessible'},
            {'full_name': 'example-owner/graphunavailable', 'owner': self.owner,
             'pushed_at': '2026-11-07T00:00:00Z', 'html_url': 'https://github.com/example-owner/graphunavailable'},
        ]

    def get(self, path, params=None):
        if path == '/user':
            return self.owner, 'https://api.github.com/user'
        repository = path.split('/')[3]
        if repository == 'graphunavailable':
            raise dependency_health.GitHubAPIError(
                'unavailable', 'Dependency graph export unavailable', 404, 'https://api.github.com' + path
            )
        packages = {
            'noalerts': ['pkg:pypi/numpy@2.0'],
            'updates': ['pkg:pypi/numpy@2.0'],
            'nofindings': ['pkg:pypi/numpy@1.0'],
            'inaccessible': ['pkg:pypi/numpy@2.0'],
        }[repository]
        package_rows = [{
            'SPDXID': 'SPDXRef-' + str(index),
            'versionInfo': '1.0',
            'externalRefs': [{'referenceType': 'purl', 'referenceLocator': purl}],
        } for index, purl in enumerate(packages)]
        if repository == 'noalerts':
            package_rows.append({'SPDXID': 'SPDXRef-unidentified'})
        return {
            'sbom': {
                'packages': package_rows,
                'relationships': [],
            },
        }, 'https://api.github.com' + path

    def items(self, path, params=None):
        if path == '/user/repos':
            return self.repositories, ['https://api.github.com/user/repos']
        repository = path.split('/')[3]
        if path.endswith('/dependabot/alerts'):
            if repository == 'noalerts':
                raise dependency_health.GitHubAPIError(
                    'disabled', 'Dependabot alerts are disabled', 403, 'https://api.github.com' + path
                )
            if repository == 'inaccessible':
                raise dependency_health.GitHubAPIError(
                    'inaccessible', 'Dependabot alerts access denied', 403, 'https://api.github.com' + path
                )
            return [], ['https://api.github.com' + path]
        if path.endswith('/pulls'):
            if repository != 'updates':
                return [], ['https://api.github.com' + path]
            return [{
                'number': 7,
                'title': 'Bump numpy from 1.0 to 2.0',
                'state': 'open',
                'updated_at': '2026-11-04T00:00:00Z',
                'user': {'login': 'dependabot[bot]'},
                'head': {'sha': 'a' * 40},
                'html_url': 'https://github.com/example-owner/updates/pull/7',
            }], ['https://api.github.com' + path]
        raise AssertionError(path)

    def check_runs(self, path):
        assert path.endswith('/commits/' + 'a' * 40 + '/check-runs')
        return [
            {'name': 'Graph Update: pip', 'status': 'completed', 'conclusion': 'success',
             'app': {'slug': 'dependabot'}},
            {'name': 'unit tests', 'status': 'completed', 'conclusion': 'success',
             'app': {'slug': 'github-actions'}, 'html_url': 'https://github.com/example-owner/updates/actions/runs/1'},
        ], ['https://api.github.com' + path]

    def workflow_runs(self, path, since):
        if '/noalerts/' in path:
            return [{
                'id': 10, 'name': 'Graph Update: pip', 'event': 'dynamic',
                'status': 'completed', 'conclusion': 'success',
                'created_at': '2026-11-03T00:00:00Z',
                'actor': {'login': 'dependabot[bot]'},
                'html_url': 'https://github.com/example-owner/noalerts/actions/runs/10',
            }], ['https://api.github.com' + path]
        return [], ['https://api.github.com' + path]


def goal_map():
    return {
        'schema_version': 1,
        'repositories': {
            'example-owner/noalerts': {
                'source_url': 'https://github.com/example-owner/noalerts/project.toml',
                'source_sha256': 'b' * 64,
                'goals': {
                    'terrain': {'dependency_packages': ['pkg:pypi/numpy']},
                    'model': {'requires': ['terrain']},
                },
            },
            'example-owner/updates': {
                'source_url': 'https://github.com/example-owner/updates/project.toml',
                'source_sha256': 'c' * 64,
                'goals': {
                    'runtime': {'dependency_packages': ['pkg:pypi/numpy']},
                    'release': {'requires': ['runtime']},
                },
            },
        },
    }


def run():
    original = dependency_health.GitHubClient
    dependency_health.GitHubClient = FakeClient
    try:
        result = dependency_health.GitHubDependencyObserver().dependency_health(
            '2026-11-01', goal_map=goal_map()
        )
    finally:
        dependency_health.GitHubClient = original

    by_repo = {row['repository']: row for row in result['repositories']}
    disabled = by_repo['example-owner/noalerts']
    assert disabled['security_alerts']['state'] == 'disabled'
    assert disabled['project_ci']['state'] == 'not_observed'
    assert disabled['health_state'] == 'not_verified'
    assert disabled['dependency_graph']['state'] == 'partial'
    assert disabled['dependency_graph']['unidentified_package_count'] == 1
    assert any(row['kind'] == 'dependency_graph_partial' for row in result['signals'])
    refresh = disabled['graph_refreshes']['items'][0]
    assert refresh['kind'] == 'graph_refresh' and refresh['conclusion'] == 'success'
    assert 'not a vulnerability scan' in next(
        row for row in result['signals'] if row['kind'] == 'graph_refresh'
    )['health_claim']
    assert next(row for row in result['signals'] if row['kind'] == 'alerts_disabled')['priority']['score'] == 74

    updated = by_repo['example-owner/updates']
    pr = updated['dependency_update_prs']['items'][0]
    assert pr['packages'] == ['pkg:pypi/numpy']
    assert pr['project_ci']['state'] == 'passed'
    assert [row['name'] for row in pr['project_ci']['checks']] == ['unit tests']
    assert pr['goal_links']['direct'] == ['runtime']
    assert pr['goal_links']['downstream'] == ['release']

    empty = by_repo['example-owner/nofindings']
    assert empty['security_alerts']['state'] == 'no_findings'
    assert empty['dependency_update_prs']['state'] == 'no_findings'
    assert empty['project_ci']['state'] == 'not_observed'
    assert empty['dependency_health_state'] == 'verified_healthy'
    assert empty['health_state'] == 'dependency_healthy_ci_not_observed'
    inaccessible = by_repo['example-owner/inaccessible']
    assert inaccessible['security_alerts']['state'] == 'inaccessible'
    assert not any(row['repository'] == 'example-owner/inaccessible' and row['kind'] == 'alerts_disabled'
                   for row in result['signals'])
    graph_error = by_repo['example-owner/graphunavailable']
    assert graph_error['dependency_graph']['state'] == 'unavailable'
    assert graph_error['dependency_health_state'] == 'not_verified'
    shared_numpy = next(row for row in result['shared_dependencies'] if row['key'] == 'pkg:pypi/numpy')
    assert len(shared_numpy['repositories']) == 4
    assert dependency_health._aggregate_ci([])['state'] == 'not_observed'
    assert dependency_health._aggregate_ci([
        {'name': 'conditional tests', 'status': 'completed', 'conclusion': 'skipped', 'app': None},
    ])['state'] == 'unknown'
    assert dependency_health._packages_from_title('Bump @acme/pkg from 1 to 2') == ['pkg:npm/@acme/pkg']
    assert dependency_health.package_key('pkg:pypi/Numpy@1.2.3') == 'pkg:pypi/numpy'
    print('Dependency source states, graph/CI distinction, goal links and shared packages passed.')


def test_mcp_query_registration():
    from goaltree_mcp.project import ProjectContext

    root = Path(__file__).resolve().parents[1]
    context = ProjectContext(root / 'project.toml', 'maintainer', provider='github')
    assert 'dependency_health_query' in context.tools
    assert 'dependency_health_query' in context.read_only_tools
    assert 'dependency_health_query' in context.dependency_tools
    assert context.local_dependency_goal_map['terrain']['dependency_packages'] == ['pkg:pypi/numpy']
    print('GoalTree Loom registers the read-only dependency query and explicit package links.')


def test_observer_query_registration():
    from goaltree_mcp.observer import register

    class Context:
        visible_goals = set()
        goals = {}

        def __init__(self):
            self.tools = {}

        def add(self, name, description, schema, function):
            self.tools[name] = (schema, function)

        def project_state(self):
            return {'project': 'fixture'}

    context = Context()
    original = dependency_health.GitHubClient
    dependency_health.GitHubClient = FakeClient
    try:
        register(context, 'github')
        schema, query = context.tools['dependency_health_query']
        result = query('2026-11-01')
    finally:
        dependency_health.GitHubClient = original
    assert schema['required'] == ['since']
    assert result['owner'] == 'example-owner'
    print('The existing observer registers and invokes the read-only query.')

def test_security_alert_without_fix():
    class AlertClient(FakeClient):
        def items(self, path, params=None):
            if path.endswith('/updates/dependabot/alerts'):
                return [
                    {
                        'number': number, 'state': 'open',
                        'dependency': {'package': {'ecosystem': 'pip', 'name': 'NuMpY'}},
                        'security_advisory': {'severity': 'high', 'summary': 'Synthetic alert'},
                        'security_vulnerability': {'first_patched_version': fix},
                        'html_url': f'https://github.com/example-owner/updates/security/dependabot/{number}',
                    }
                    for number, fix in [(1, None), (2, {'identifier': '2.4.0'})]
                ], ['https://api.github.com' + path]
            return super().items(path, params)

    original = dependency_health.GitHubClient
    dependency_health.GitHubClient = AlertClient
    try:
        result = dependency_health.GitHubDependencyObserver().dependency_health(
            '2026-11-01', goal_map=goal_map()
        )
    finally:
        dependency_health.GitHubClient = original
    alerts = sorted((row for row in result['signals'] if row['kind'] == 'security_alert'),
                    key=lambda row: row['id'])
    assert len(alerts) == 2
    for alert in alerts:
        assert alert['package'] == 'pkg:pypi/numpy'
        assert alert['goal_links']['direct'] == ['runtime']
        assert alert['goal_links']['downstream'] == ['release']
    assert alerts[0]['patched_version'] is None and not alerts[0]['fix_available']
    assert alerts[1]['patched_version'] == '2.4.0' and alerts[1]['fix_available']
    assert dependency_health.package_key('pkg:pypi/My_Package@1.2') == 'pkg:pypi/my-package'
    assert len(result['repositories']) == 5
    print('Nullable patched version and canonical Python security-alert goal links passed.')


if __name__ == '__main__':
    run()
    test_observer_query_registration()
    test_mcp_query_registration()
    test_security_alert_without_fix()
