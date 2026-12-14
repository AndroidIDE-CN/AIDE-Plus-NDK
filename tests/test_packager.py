import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile

from packager.archive import create
from packager.elf import audit_output
from packager.package import safe_extract_ndk


class ArchiveTests(unittest.TestCase):
    def test_reproducible_single_root_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / 'tree'
            source.mkdir()
            executable = source / 'bin'
            executable.write_bytes(b'hello')
            executable.chmod(0o755)
            (source / 'data').write_text('asset')
            one, two = base / 'one.tar.xz', base / 'two.tar.xz'
            first = create(source, one, 'android-ndk-r29')
            executable.touch()
            second = create(source, two, 'android-ndk-r29')
            self.assertEqual(first, second)
            self.assertEqual(hashlib.sha256(one.read_bytes()).hexdigest(), first['sha256'])
            self.assertEqual(first['expandedSize'], 10)
            self.assertEqual(one.read_bytes(), two.read_bytes())


class ElfTests(unittest.TestCase):
    def output(self, extra=''):
        return '''
  Class:                             ELF64
  Type:                              DYN (Position-Independent Executable file)
  Machine:                           AArch64
  INTERP         0x0000000000000238
      [Requesting program interpreter: /system/bin/linker64]
  DYNAMIC        0x0000000000010000
   0x0000000000000001 (NEEDED)             Shared library: [libc.so]
   Android 0x00000008 NT_VERSION (version)
     API: 28
''' + extra

    def test_accepts_dynamic_android_pie(self):
        result = audit_output('clang', self.output())
        self.assertEqual(result['api'], 28)
        self.assertEqual(result['interpreter'], '/system/bin/linker64')

    def test_rejects_wrong_interpreter_api_and_glibc(self):
        with self.assertRaisesRegex(ValueError, 'PT_INTERP'):
            audit_output('clang', self.output().replace('/system/bin/linker64', '/lib64/ld-linux.so.2'))
        with self.assertRaisesRegex(ValueError, 'exceeds minApi'):
            audit_output('clang', self.output().replace('API: 28', 'API: 29'))
        with self.assertRaisesRegex(ValueError, 'disallowed DT_NEEDED'):
            audit_output('clang', self.output() +
                         '   0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n')
        with self.assertRaisesRegex(ValueError, 'missing PT_INTERP'):
            audit_output('clang', self.output().replace(
                '  INTERP         0x0000000000000238\n      [Requesting program interpreter: /system/bin/linker64]\n', ''))


class PackageTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'Windows symlink privilege is not guaranteed')
    def test_ndk_zip_symlinks_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / 'ndk.zip'
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('android-ndk-r29/bin/clang-21', b'ELF')
                link = zipfile.ZipInfo('android-ndk-r29/bin/clang')
                link.create_system = 3
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                output.writestr(link, 'clang-21')
            safe_extract_ndk(archive, base / 'out', 'android-ndk-r29')
            clang = base / 'out/android-ndk-r29/bin/clang'
            self.assertTrue(clang.is_symlink())
            self.assertEqual(os.readlink(clang), 'clang-21')
            self.assertEqual(clang.read_bytes(), b'ELF')

    def test_ndk_zip_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('android-ndk-r29/../../outside', b'bad')
            with self.assertRaisesRegex(ValueError, 'untrusted'):
                safe_extract_ndk(archive, Path(tmp) / 'out', 'android-ndk-r29')


if __name__ == '__main__':
    unittest.main()
