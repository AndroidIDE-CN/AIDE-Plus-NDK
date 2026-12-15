import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import hashlib
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch

from packager.sources import resolve, ordered, host_arch, legacy_patches
from packager.upstream import ROOT, parse, verify, revision


class Sources(unittest.TestCase):
    @patch('packager.sources.time.sleep')
    @patch('packager.sources.urllib.request.urlopen')
    def test_legacy_patch_download_retries(self, fetch, sleep):
        transient = HTTPError('url', 503, 'unavailable', {}, None)
        fetch.side_effect = [transient, BytesIO(b'W10=')]
        self.assertEqual(legacy_patches('a' * 40), [])
        sleep.assert_called_once_with(3)
        for code, attempts in ((404, 1), (503, 3)):
            fetch.reset_mock()
            fetch.side_effect = HTTPError('url', code, 'failure', {}, None)
            with self.assertRaises(HTTPError):
                legacy_patches('a' * 40)
            self.assertEqual(fetch.call_count, attempts)

    def test_initial(self):
        locks = json.loads((ROOT / 'versions.json').read_bytes())
        items = {r['tag']: r for r in locks['initial']}
        self.assertEqual(len(items), len(locks['initial']))
        self.assertEqual(items['r26b']['revision'], '26.1.10909125')
        self.assertTrue(set(locks['agpDefaults'].values()) <= {i['revision'] for i in items.values()})
        self.assertEqual(items['r29']['x86_64']['sha1'], '87e2bb7e9be5d6a1c6cdf5ec40dd4e0c6d07c30b')
        self.assertEqual(host_arch(items['r31-beta1']), 'x86_64')
        self.assertEqual(host_arch({'arm64': {'sha1': '1'*40}}), 'arm64')
        self.assertEqual(host_arch(items['r29']), 'x86_64')

    def test_preview(self):
        def archive(arch, name):
            return (f'<archive><host-os>linux</host-os><host-arch>{arch}</host-arch><complete>'
                    f'<url>android-ndk-r31-beta1-linux-{name}.zip</url><size>44</size>'
                    f'<checksum>{"a"*40}</checksum></complete></archive>')
        xml = ('<repo><remotePackage path="ndk;31.0.1234"><archives>' + archive('x64', 'x86_64') +
               archive('aarch64', 'arm64') + '</archives></remotePackage></repo>')
        item = parse(xml)['r31-beta1']
        self.assertIn('arm64', item)
        self.assertTrue(item['prerelease'])
        self.assertEqual(revision('Pkg.Revision = 31.0.1234-beta1', item), '31.0.1234-beta1')
        with self.assertRaises(ValueError):
            revision('Pkg.Revision = 31.0.1234', item)
        with self.assertRaisesRegex(ValueError, 'Duplicate property'):
            revision('Pkg.Revision = 31.0.0\nPkg.Revision = 31.0.1234-beta1', item)
        with self.assertRaises(ValueError):
            parse(xml.replace('a' * 40, 'bad'))

    def test_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'ndk.zip'
            with zipfile.ZipFile(f, 'w') as z:
                z.writestr('android-ndk-r29/source.properties', 'Pkg.Revision = 29.0.1')
            data = f.read_bytes()
            item = dict(tag='r29', revision='29.0.1', x86_64=dict(size=len(data), sha1=hashlib.sha1(data).hexdigest()))
            self.assertEqual(verify(f, item), '29.0.1')
            f.write_bytes(b'x' + data[1:])
            with self.assertRaisesRegex(ValueError, 'SHA-1'):
                verify(f, item)

    def test_patch_order(self):
        a, b = 'a' * 40, 'b' * 40
        xml = (f'<manifest><project name="toolchain/llvm-project" revision="{a}"/>'
               f'<project name="toolchain/llvm_android" revision="{b}"/></manifest>')
        info = f'Base revision: [{a}]\n' + ''.join(
            f'[x](https://android.googlesource.com/toolchain/llvm_android/+/{b}/patches/{p}.patch)\n' for p in 'az')
        version = '21.0.0\nbased on r563880c'
        lock = resolve(version, info, xml)
        meta = [dict(platforms=['android'], version_range={'from': 563880}, rel_patch_path=p + '.patch') for p in 'za']
        self.assertEqual(ordered(lock, meta), ['z.patch', 'a.patch'])
        with self.assertRaises(ValueError):
            ordered(lock, meta[:1])
        with self.assertRaises(ValueError):
            resolve(version, info.replace(b, a), xml)

    def test_legacy_patches(self):
        lock = dict(revision='r416183c2', patches=['revert.patch'])
        meta = [dict(start_version=416183, end_version=None, rel_patch_path='cherry/revert.patch')]
        self.assertEqual(ordered(lock, meta), ['cherry/revert.patch'])
        with self.assertRaises(ValueError):
            ordered(lock, meta + meta)
        with self.assertRaises(ValueError):
            ordered(lock, [dict(meta[0], rel_patch_path='../revert.patch')])
