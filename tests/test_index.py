import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from packager.index import REPOSITORY, generate, release_tags, validate, verify_assets, version_key
from packager.upstream import ROOT


def metadata(tag):
    row = next(r for r in json.loads((ROOT / 'versions.json').read_bytes())['initial'] if r['tag'] == tag)
    return dict(version=row['revision'] + tag[len(tag.split('-')[0]):], asset=f'ndk-{tag}-aarch64-linux-android.tar.xz',
                label=f'NDK {tag}', archiveRoot=f'android-ndk-{tag}', source='Google NDK', sha256='a' * 64,
                size=100, minApi=28, expandedSize=200, prerelease=row['prerelease'], upstream=row['x86_64'],
                build={'packager': 'b' * 40, 'date': '2026-12-14'})


class IndexTests(unittest.TestCase):
    def index(self):
        with patch('packager.index.release_tags', return_value=[{'tagName': 'r29'}, {'tagName': 'r31-beta1'}]), \
             patch('packager.index.load_metadata', side_effect=lambda tag, *_: metadata(tag)):
            return generate()

    def test_catalog_id_and_order(self):
        index = self.index()
        self.assertEqual(index['repository'], REPOSITORY)
        self.assertEqual([r['id'] for r in index['packages']], ['ndk-r31-beta1', 'ndk-r29'])
        index['packages'].reverse()
        with self.assertRaisesRegex(ValueError, 'descending'):
            validate(index)
        index['packages'][1] = index['packages'][0]
        with self.assertRaisesRegex(ValueError, 'unique|duplicate'):
            validate(index)

    def test_invalid_entries(self):
        for field, bad in dict(id='ndk-r30', prerelease=False, sha256='a', size=True, minApi=29,
                               url='https://example.org/a', expandedSize=0, version='31.0.16996043',
                               build={'packager': 'f' * 40, 'date': '2026-02-29'}).items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                index = self.index()
                index['packages'][0][field] = bad
                validate(index)

    def test_app_contract(self):
        validate(json.loads((ROOT / 'index.json').read_bytes()))
        for key, value in dict(directoryName=None, nestedZip=False, repairTextLinks=[], ollvm={},
                               companions=['ndk-r29'], source=' ', label='', prerelease=1, kind='cmake',
                               size=16*1024**3+1, expandedSize=16*1024**3+1, minApi=25, sha256='A'*64,
                               archiveRoot='ndk-r31-beta1', upstream={'url': 'http://example.org'}, build={}).items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                idx = self.index()
                idx['packages'][0][key] = value
                validate(idx)
        idx = self.index()
        idx['packages'][0].update(minApi=27, expandedSize=16*1024**3)
        validate(idx)
        del idx['packages'][0]['companions']
        with self.assertRaises(ValueError):
            validate(idx)

    def test_rejects_asset_drift(self):
        meta = metadata('r29')
        with tempfile.TemporaryDirectory() as tmp:
            sidecar = Path(tmp) / (meta['asset'] + '.json')
            sidecar.write_bytes(json.dumps(meta).encode())
            assets = [dict(name=meta['asset'], state='uploaded', size=100, digest='sha256:' + meta['sha256']),
                      dict(name=sidecar.name, state='uploaded', size=sidecar.stat().st_size,
                           digest='sha256:' + hashlib.sha256(sidecar.read_bytes()).hexdigest())]
            verify_assets('r29', meta, sidecar, assets)
            for row in assets:
                for field, value in [('size', 1), ('digest', None), ('state', 'new')]:
                    with patch.dict(row, {field: value}), self.assertRaisesRegex(ValueError, 'mismatch'):
                        verify_assets('r29', meta, sidecar, assets)

    def test_drafts_excluded(self):
        rows = [dict(tagName='r29', isDraft=True), dict(tagName='r30', isDraft=False)]
        with patch('packager.index.gh_json', return_value=rows):
            self.assertEqual(release_tags(), rows[1:])

    def test_semver_order_places_stable_after_previews(self):
        beta = version_key('31.0.16996043-beta1')
        rc = version_key('31.0.16996043-rc1')
        stable = version_key('31.0.16996043')
        self.assertLess(beta, rc)
        self.assertLess(rc, stable)
        self.assertLess(stable, version_key('31.0.16996044-beta1'))

    def test_rejects_malformed_ndk_revision(self):
        with self.assertRaisesRegex(ValueError, 'invalid NDK version'):
            version_key('29.0.14206865-custom')


if __name__ == '__main__':
    unittest.main()
