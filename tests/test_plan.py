from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from packager.failures import diagnostic, reasons, sync, TITLE
from packager.plan import defaults, eligible, reconcile, scope, select
from packager.upstream import ROOT


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT / 'versions.json').read_bytes())
        self.catalog = {r['tag']: r for r in self.policy['initial']}
        self.catalog['r30-beta1'] = {'revision': '30.0.1'}

    def test_limit_skip_and_order(self):
        tags = select(self.catalog, self.policy, {'r29'}, {'r31-beta1': {'status': 'skip'}})
        self.assertEqual(tags, ['r30', 'r28c', 'r27d'])
        wanted = scope(self.catalog, self.policy['agpDefaults'])
        self.assertEqual(wanted, set(self.catalog) - {'r29-beta1', 'r30-beta1', 'r27b'})

    def test_new_upstream(self):
        published = set(self.catalog) - {'r30-beta1'}
        self.catalog.update({'r31-beta2': {'revision': '31.0.111'}, 'r31-rc1': {'revision': '31.0.122'},
                             'r32-beta1': {'revision': '32.0.1'}, 'r26e': {'revision': '26.4.116'}})
        self.assertEqual(select(self.catalog, self.policy, published, {}), ['r31-rc1', 'r26e'])
        self.catalog['r31'] = {'revision': '31.0.123'}
        self.assertEqual(select(self.catalog, self.policy, published, {}), ['r32-beta1', 'r31', 'r26e'])

    @patch('packager.plan.urllib.request.urlopen')
    def test_new_agp(self, get):
        get.side_effect = [BytesIO(b'<m><versioning><versions><version>10.1.0</version></versions></versioning></m>'),
                           BytesIO(b'<td>NDK</td><td>N/A</td><td>30.1.1234567</td>')]
        self.assertEqual(defaults(self.policy)['10.1'], '30.1.1234567')

    def test_manual_retry(self):
        for tag in ('r29', 'r28c'):
            self.assertEqual(select(self.catalog, self.policy, {'r29'}, {'r28c': {'status': 'manual'}}, tag), [tag])
        with self.assertRaises(ValueError):
            select(self.catalog, self.policy, {}, {}, 'r99')

    def test_failure_lifecycle(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        failed = {}
        for attempt in range(4):
            url = f'run/{attempt}'
            failed = reconcile(failed, ['r29', 'r30'], {'r29'}, url, {'r30': 'link failed'}, now)
            self.assertEqual(reconcile(failed, ['r30'], set(), url), failed)
            self.assertFalse(eligible(failed['r30'], now + timedelta(hours=23)))
            now += timedelta(days=1)
            self.assertEqual(eligible(failed['r30'], now), attempt < 3)
        self.assertEqual(failed['r30']['status'], 'manual')
        self.assertEqual(failed['r30']['reason'], 'link failed')
        self.assertEqual(reconcile(failed, ['r30'], {'r29', 'r30'}, 'success'), {})
        self.assertEqual(diagnostic('2026-01-01Z file.cpp:12: error: bad\n##[error]exit 1'), 'file.cpp:12: error: bad')
        self.assertIn('cannot stat', diagnostic("2026-12-15Z cp: cannot stat 'glslang/LICENSE*': No such file\n##[error]exit 1"))

    @patch('packager.failures.subprocess.run')
    @patch('packager.failures.gh_json')
    def test_failure_logs_cover_all_job_pages(self, rows, command):
        rows.return_value = [dict(jobs=[dict(conclusion='success')]), dict(jobs=[dict(
            id=42, name='package (r17c) / hosts / tools', conclusion='failure',
            steps=[dict(name='build binutils', conclusion='failure')])])]
        command.return_value.stdout = b'2026-12-15Z ld.lld: error: unable to find library -lpthread'
        self.assertIn('unable to find library -lpthread', reasons(123, ['r17c'])['r17c'])
        self.assertIn('--paginate', rows.call_args.args)
        self.assertIn('--slurp', rows.call_args.args)

    @patch('packager.failures.gh')
    @patch('packager.failures.gh_json')
    def test_issue_lifecycle(self, rows, gh):
        rows.return_value = []
        failed = {'r29': dict(status='manual', reason='reason', run='url')}
        sync(failed, set())
        self.assertEqual(gh.call_args.args[:2], ('issue', 'create'))
        rows.return_value = [dict(title=TITLE+'r29', body='previous', comments=[], number=4, state='OPEN')]
        sync(failed, set())
        self.assertEqual(gh.call_args.args[:3], ('issue', 'comment', '4'))
        rows.return_value[0]['comments'].append({'body': 'url'})
        gh.reset_mock()
        sync(failed, set())
        gh.assert_not_called()
        sync({}, {'r29'})
        self.assertEqual(gh.call_args.args[:3], ('issue', 'close', '4'))
