import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from packager.archive import create
from packager.package import android_scripts, api_stubs, audit_hosts, install_binutils, rename_host_dirs, trim_desktop
from packager.smoke import smoke
from packager.sources import resolve


class LegacyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / 'ndk'
        self.tc = self.root / 'toolchains/llvm/prebuilt/linux-x86_64'
        (self.tc / 'bin').mkdir(parents=True)

    def test_pre_patch_manifest(self):
        def manifest(*names):
            projects = ''.join(f'<project name="toolchain/{n}" revision="{"a" * 40}"/>' for n in names)
            return '<manifest>' + projects + '</manifest>'

        split = manifest('llvm', 'clang', 'lld', 'llvm_android')
        lock = resolve('6.0.2\nbased on r316199', '', split)
        self.assertEqual(set(lock['components']), {'llvm', 'clang', 'lld'})
        with self.assertRaisesRegex(ValueError, 'Unpinned'):
            resolve('6.0.2\nbased on r316199', '', split.replace('toolchain/clang', 'missing'))
        mono = manifest('llvm-project', 'llvm_android')
        self.assertEqual(resolve('9.0.9\nbased on r365631c3', '', mono)['patches'], [])
        with self.assertRaises(ValueError):
            resolve('17.0.2\nbased on r487747e', '', mono)

    def test_scripts_and_abi_table(self):
        (self.root / 'meta').mkdir()
        (self.root / 'meta/abis.json').write_text(json.dumps({
            'arm64-v8a': dict(default=True, deprecated=False, bitness=64),
            'armeabi': dict(default=False, deprecated=True, bitness=32)}))
        init = self.root / 'build/core/init.mk'
        init.parent.mkdir(parents=True)
        init.write_text('$(eval $(subst %NEWLINE%,$(newline),$(shell $(HOST_PYTHON) \\\n'
                        '    $(BUILD_PY)/import_abi_metadata.py $(NDK_ROOT)/meta/abis.json)))')
        sanitizers = init.parent / 'sanitizers.mk'
        sanitizers.write_text('NDK_SANITIZERS := $(strip \\\n'
                              '    $(shell $(HOST_PYTHON) $(BUILD_PY)/ldflags_to_sanitizers.py \\\n'
                              '    $(NDK_APP_LDFLAGS) $(NDK_MODULES_LDFLAGS)))')
        script = self.root / 'build/ndk-build'
        script.write_bytes(b'#!/bin/bash\ncase $HOST_ARCH in\n  i?86) HOST_ARCH=x86;;\nesac\n')
        cmake = self.root / 'build/cmake/android-legacy.toolchain.cmake'
        cmake.parent.mkdir()
        cmake.write_text('if(CMAKE_HOST_SYSTEM_NAME STREQUAL Linux)\n  set(ANDROID_HOST_TAG linux-x86_64)\nendif()')
        android_scripts(self.root)
        self.assertIn('NDK_DEFAULT_ABIS := arm64-v8a', init.read_text())
        self.assertIn('NDK_KNOWN_DEVICE_ABI32S := armeabi', init.read_text())
        self.assertNotIn('HOST_PYTHON', init.read_text())
        self.assertTrue(init.read_text().startswith('SHELL := /system/bin/sh\n'))
        self.assertIn('ifneq (,$(filter -fsanitize=% -fno-sanitize=%', sanitizers.read_text())
        self.assertIn('arm64|aarch64)', script.read_text())
        self.assertIn('set(ANDROID_HOST_TAG linux-aarch64)', cmake.read_text())

    def test_legacy_make_shell_patch_matches_scalar_and_array(self):
        script = (Path(__file__).parents[1] / 'scripts' / 'hosts.sh').read_text()
        self.assertIn('default_shell\\(\\[\\]\\)\\? = "/bin/sh"|default_shell\\1 = "/system/bin/sh"', script)
        for source in ('char *default_shell = "/bin/sh";',
                       'char default_shell[] = "/bin/sh";'):
            patched = re.sub(r'default_shell(\[\])? = "/bin/sh"',
                             lambda match: 'default_shell' + (match[1] or '') + ' = "/system/bin/sh"',
                             source)
            self.assertIn('default_shell', patched)
            self.assertIn(' = "/system/bin/sh";', patched)
            self.assertNotIn(' = "/bin/sh";', patched)

    def test_host_cleanup(self):
        pre = self.root / 'prebuilt/linux-x86_64/bin'
        shader = self.root / 'shader-tools/linux-x86_64'
        pre.mkdir(parents=True)
        shader.mkdir(parents=True)
        (pre / 'gdb').touch()
        (pre.parent / 'lib/python2.7/config').mkdir(parents=True)
        (pre.parent / 'lib/python2.7/config/python.o').touch()
        (shader / 'libc++.so.1').touch()
        self.assertIn('host GDB', trim_desktop(self.root, pre, shader))
        self.assertFalse((pre.parent / 'lib/python2.7').exists())
        self.assertFalse((shader / 'libc++.so.1').exists())
        self.assertIn('platforms', api_stubs(self.root, self.tc).parts)
        stubs = self.tc / 'sysroot/usr/lib/aarch64-linux-android/28'
        stubs.mkdir(parents=True)
        self.assertEqual(api_stubs(self.root, self.tc), stubs)

    @patch('packager.package.audit_file')
    def test_vulkan_target_layers_do_not_bypass_host_audit(self, audit):
        def check(path, **kwargs):
            if path.read_bytes() == b'desktop':
                raise ValueError('unexpected desktop host')
            return {'path': str(path)}
        audit.side_effect = check
        for rel in ('toolchains/llvm/prebuilt/linux-aarch64/bin/clang',
                    'toolchains/llvm/prebuilt/linux-aarch64/bin/ld.lld',
                    'toolchains/llvm/prebuilt/linux-aarch64/bin/lldb',
                    'prebuilt/linux-aarch64/bin/make'):
            host = self.root / rel
            host.parent.mkdir(parents=True, exist_ok=True)
            host.write_bytes(b'bionic')
            host.chmod(0o755)
        vulkan = self.root / 'sources/third_party/vulkan/src/build-android'
        for abi in ('armeabi-v7a', 'arm64-v8a', 'x86', 'x86_64', 'mips', 'mips64'):
            layer = vulkan / 'jniLibs' / abi / 'libVkLayer_core_validation.so'
            layer.parent.mkdir(parents=True)
            layer.write_bytes(b'desktop')
        audit_hosts(self.root, yasm=False, glslc=False)
        helper = vulkan / 'helper'
        helper.write_bytes(b'desktop')
        with self.assertRaisesRegex(ValueError, 'unexpected desktop host'):
            audit_hosts(self.root, yasm=False, glslc=False)

    @unittest.skipIf(os.name == 'nt', 'Windows symlink privilege is not guaranteed')
    def test_binutils_layout_and_aliases(self):
        triple = 'aarch64-linux-android'
        gcc = self.root / f'toolchains/{triple}-4.9/prebuilt/linux-x86_64'
        (gcc / 'bin').mkdir(parents=True)
        hosts = self.tmp / 'hosts'
        (hosts / 'binutils').mkdir(parents=True)
        for folder in (gcc, self.tc):
            (folder / 'bin' / (triple + '-as')).write_bytes(b'desktop')
            duplicate = folder / triple / 'lib64/libc++.so.1'
            duplicate.parent.mkdir(parents=True)
            duplicate.write_bytes(b'desktop')
        (gcc / 'bin' / (triple + '-gcc')).touch()
        desktop = gcc / 'lib/lib64/libc++.so.1'
        desktop.parent.mkdir(parents=True)
        desktop.write_bytes(b'desktop')
        target = gcc / 'lib/gcc' / triple / '4.9/libgcc.a'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'target archive')
        for name in ('as', 'ld.bfd', 'ld.gold'):
            (hosts / 'binutils' / (triple + '-' + name)).write_bytes(b'bionic')
        (hosts / 'binutils' / (triple + '-ld')).symlink_to(triple + '-ld.bfd')
        omitted = []
        install_binutils(self.root, self.tc, hosts, omitted)
        self.assertIn('GCC host drivers', omitted)
        self.assertIn('desktop GNU C++ runtime and plugins', omitted)
        self.assertFalse(desktop.exists())
        self.assertEqual(target.read_bytes(), b'target archive')
        rename_host_dirs(self.root, 'linux-x86_64', 'linux-aarch64')
        for folder in (gcc, self.tc):
            self.assertFalse((folder / triple / 'lib64/libc++.so.1').exists())
            self.assertEqual((folder / triple / 'bin/ld').read_bytes(), b'bionic')
            self.assertEqual((folder / 'bin' / (triple + '-as')).read_bytes(), b'bionic')
            self.assertEqual(folder.resolve().name, 'linux-aarch64')

    @patch('packager.smoke.subprocess.run')
    def test_smoke_script_legacy_and_modern(self, run):
        for major in (17, 18, 21, 22, 23, 26):
            archive = self.tmp / 'test.tar.xz'
            create(self.root, archive, f'android-ndk-r{major}')
            smoke(archive, self.tmp)
            script = run.call_args.args[0][-1]
            self.assertIn(f'if [ {major} -le 21 ]', script)
            self.assertIn("linkers='default bfd gold'", script)
            self.assertIn('cmake --build', script)
            self.assertIn('NDK_PROJECT_PATH=null', script)
