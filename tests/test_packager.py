import hashlib
import os
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile

from packager.archive import create
from packager.elf import audit_output, symbols
from packager.package import _normalize_ndk_symlink, safe_extract_ndk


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

    def test_gnu_readelf_android_description(self):
        raw = self.output().replace('API: 28', 'description data: 1c 00 00 00 72 32 39')
        self.assertEqual(audit_output('make', raw)['api'], 28)
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            audit_output('make', raw.replace('1c 00', '1e 00'))

    def test_versioned_imports(self):
        required = symbols('1: 0 0 FUNC GLOBAL DEFAULT UND read@LIBC (2)', True)
        offered = symbols('2: 0 1 FUNC GLOBAL DEFAULT 12 read@@LIBC', False)
        self.assertEqual(required, {'read@LIBC'})
        self.assertTrue(required <= offered)
        self.assertNotIn('read@LIBC_Q', offered)
        weak = '3: 0 0 NOTYPE WEAK DEFAULT UND _ZTHN4llvm8parallel11threadIndexE\n'
        self.assertEqual(symbols(weak + '4: 0 0 FUNC WEAK DEFAULT UND read@LIBC_Q', True), {'read@LIBC_Q'})

    def test_lldb_needs_library_and_runpath(self):
        text = self.output() + '(NEEDED) Shared library: [liblldb.so]\n'
        with self.assertRaisesRegex(ValueError, 'disallowed'):
            audit_output('lldb', text)
        with self.assertRaisesRegex(ValueError, 'RUNPATH'):
            audit_output('lldb', text, bundled=['liblldb.so'])
        audit_output('lldb', text + '(RUNPATH) Library runpath: [$ORIGIN/../lib]', bundled=['liblldb.so'])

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
    def test_legacy_lldb_open_patch_covers_all_host_sources(self):
        script = (Path(__file__).parents[1] / 'scripts' / 'llvm.sh').read_text()
        self.assertIn("grep -rl --include='*.cpp' 'RetryAfterSignal(-1, ::open,'", script)
        self.assertIn("perl -0pi -e", script)
        self.assertIn("std::basic_string<uint8_t> zeros", script)
        self.assertIn("reinterpret_cast<const uint8_t *>(zeros.data())", script)
        self.assertIn("void Serialize(FILE *t)", script)
        self.assertIn("missing Serializer private marker", script)
        self.assertIn("createOrDie({std::string(ClBlacklist)}", script)
        self.assertIn("createOrDie({std::string(ClIgnorelist)}", script)
        self.assertIn('auto... mode', script)
        self.assertIn('if ((major >= 6 && major <= 17)); then', script)
        self.assertIn("--include='*.inc'", script)

    def test_old_gnu_linker_build_repairs_are_applied(self):
        script = (Path(__file__).parents[1] / 'scripts' / 'binutils.sh').read_text()
        self.assertIn('std::make_pair<int, std::string>(dirindex, path)', script)
        self.assertIn('std::pair<int, std::string>(dirindex, path)', script)
        self.assertIn('THREADSLIB=', script)
        self.assertIn('s/THREADSLIB = -lpthread/THREADSLIB =/', script)

    def test_r23b_absolute_assembler_link_is_normalized_narrowly(self):
        top = 'android-ndk-r23b'
        for triple in ('aarch64-linux-android', 'arm-linux-androideabi',
                       'i686-linux-android', 'x86_64-linux-android'):
            link = top + '/toolchains/llvm/prebuilt/linux-x86_64/' + triple + '/bin/as'
            counterpart = top + '/toolchains/llvm/prebuilt/linux-x86_64/bin/' + triple + '-as'
            original = '/buildbot/src/android/ndk-release-r23/out/linux/' + counterpart
            self.assertEqual(_normalize_ndk_symlink(top, link, original, {counterpart}),
                             '../../bin/' + triple + '-as')
            self.assertEqual(_normalize_ndk_symlink(top, link, '/tmp/attacker', {counterpart}),
                             '/tmp/attacker')
            with self.assertRaisesRegex(ValueError, 'absent'):
                _normalize_ndk_symlink(top, link, original, set())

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

    def test_ndk_zip_escaping_symlinks_are_rejected(self):
        for target in ('../../outside', '/tmp/outside'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp) / 'bad.zip'
                with zipfile.ZipFile(archive, 'w') as output:
                    link = zipfile.ZipInfo('android-ndk-r23b/link')
                    link.external_attr = (stat.S_IFLNK | 0o777) << 16
                    output.writestr(link, target)
                with self.assertRaisesRegex(ValueError, 'escapes'):
                    safe_extract_ndk(archive, Path(tmp) / 'out', 'android-ndk-r23b')

    @unittest.skipIf(os.name == 'nt', 'Windows symlink privilege is not guaranteed')
    def test_r23b_zip_assembler_links_resolve_inside_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'ndk.zip'
            prefix = 'android-ndk-r23b/toolchains/llvm/prebuilt/linux-x86_64/'
            triples = ('aarch64-linux-android', 'arm-linux-androideabi',
                       'i686-linux-android', 'x86_64-linux-android')
            with zipfile.ZipFile(archive, 'w') as output:
                for triple in triples:
                    counterpart = prefix + 'bin/' + triple + '-as'
                    output.writestr(counterpart, triple.encode())
                    link = zipfile.ZipInfo(prefix + triple + '/bin/as')
                    link.external_attr = (stat.S_IFLNK | 0o777) << 16
                    output.writestr(link, '/buildbot/src/android/ndk-release-r23/out/linux/' + counterpart)
            safe_extract_ndk(archive, Path(tmp) / 'out', 'android-ndk-r23b')
            for triple in triples:
                link = Path(tmp) / 'out' / prefix / triple / 'bin/as'
                self.assertEqual(link.read_bytes(), triple.encode())
                self.assertEqual(os.readlink(link), '../../bin/' + triple + '-as')


if __name__ == '__main__':
    unittest.main()
