import json
import unittest

from packager.plan import LIMIT, reconcile, select
from packager.upstream import ROOT


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT / 'versions.json').read_bytes())
        self.catalog = {r['tag']: r for r in self.policy['initial']}
        self.catalog['r30-beta1'] = {'revision': '30.0.1'}

    def test_limit_skip_and_order(self):
        tags = select(self.catalog, self.policy, {'r29'}, {'r31-beta1'})
        self.assertEqual(len(tags), LIMIT)
        self.assertEqual(tags, ['r30', 'r29-beta1', 'r28c'])

    def test_new_upstream_includes_previews(self):
        published = set(self.catalog) - {'r30-beta1'}
        self.catalog.update({'r31': {'revision': '31.0.123'}, 'r31-rc1': {'revision': '31.0.122'}})
        self.assertEqual(select(self.catalog, self.policy, published, {}), ['r31', 'r31-rc1'])

    def test_manual_retry(self):
        for tag in ('r29', 'r28c'):
            self.assertEqual(select(self.catalog, self.policy, {'r29'}, {'r28c'}, tag), [tag])
        with self.assertRaises(ValueError):
            select(self.catalog, self.policy, {}, {}, 'r99')

    def test_failed_batch_does_not_block_next_batch(self):
        failed = reconcile({}, ['r29', 'r30'], {'r29'}, 'test-url')
        self.assertEqual(failed['r30']['run'], 'test-url')
        self.assertNotIn('r30', select(self.catalog, self.policy, {'r29'}, failed))
        self.assertEqual(reconcile(failed, ['r30'], {'r29', 'r30'}, 'retry-url'), {})
