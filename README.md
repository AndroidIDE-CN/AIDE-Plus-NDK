# AIDE-Plus-NDK

[简体中文](README.zh-CN.md)

This repository packages Android NDK releases for AIDE+ on aarch64 Android. It keeps the Google NDK payload and replaces Linux host tools with Android host tools built for bionic. Packages are published as reproducible `.tar.xz` GitHub Release assets and indexed in [`index.json`](index.json).

## Source verification

`packager.upstream` reads Google's `repository2-3.xml` and checks the official archive URL, byte size, SHA-1, and `source.properties` revision before extraction. Pinned first-batch inputs are recorded in [`versions.json`](versions.json). A partial or changed download is rejected.

For custom packages, `packager.sources` reads `AndroidVersion.txt`, `clang_source_info.md`, the NDK manifest, and `PATCHES.json`. It pins the AOSP `toolchain/llvm-project` and `toolchain/llvm_android` commits, checks the Clang patch list, and applies those patches in order. Other host tools are built from their matching AOSP NDK tags. r29 currently resolves to:

| Input | Revision |
|---|---|
| LLVM source base | `386af4a5c64ab75eaee2448dc38f2e34a40bfed0` |
| `toolchain/llvm-project` | `5e96669f06077099aa41290cdb4c5e6fa0f59349` |
| `toolchain/llvm_android` | `1dab3288f660d43a6cb2479107e2b54b3ab0a2a1` |
| Clang patch set | 46 patches, checked against the NDK metadata |
| GNU make 4.3 | [GNU](https://ftp.gnu.org/gnu/make/make-4.3.tar.gz), SHA-256 `e05fdde47c5f7ca45cb697e973894ff4f5d79e13b750ed57d7b66d8defc78e19` |
| yasm 1.3.0 / shaderc v2022.3 / SPIRV-Tools v2022.4 | AOSP `ndk-r29` |

The upstream r29 Linux archive is `783549481` bytes with SHA-1 `87e2bb7e9be5d6a1c6cdf5ec40dd4e0c6d07c30b`. Build checkpoints are split across Actions jobs so no single LLVM job exceeds the hosted-runner limit. Intermediate artifacts are keyed by the locked LLVM revision and are reused when resuming a run.

If Google publishes an ARM64 host package, the workflow first routes it through the ARM64 package and smoke path. It is only suitable for direct repackaging if the Android/PRoot smoke succeeds. The r31 Beta 1 archive has been verified at `687475634` bytes with SHA-1 `be1d2d5505fcee614bb81e43b77abf06b8751be3`; its Clang currently reports `libc_musl.so` and `libjemalloc5.so` dependencies and has no `PT_INTERP`. This disqualifies that archive for bionic. We rebuild from the verified x86_64 ZIP. The [generic PRoot probe](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49298450785) received signal 11 before the shell marker. AIDE+ device PRoot remains unverified.

## Runtime and package layout

The preferred runtime is AIDE+'s uProot. Host executables therefore need to be Android aarch64, dynamically linked to bionic, PIE, and use `/system/bin/linker64`; dependencies must be Android system libraries and the Android API note must not exceed API 28. The CI ELF audit rejects x86_64, glibc, static, non-PIE, unexpected interpreter, and over-API binaries. Functional smoke runs on an ARM64 Actions runner inside a pinned Termux bionic container. It checks Clang with that revision's actual linker and runs the result, GNU make, yasm/glslc when present, and small `ndk-build` and CMake projects. Legacy releases separately exercise GNU BFD and gold; passing LLD does not replace GNU validation.

The archive has one top-level directory named after the upstream NDK package, for example `android-ndk-r29/`. AIDE+ installs it at `android-sdk/ndk/<Pkg.Revision>`. The Android host directories are named `linux-aarch64`; `linux-x86_64` aliases are retained for NDK scripts that still probe that host name. LLVM, general prebuilt tools, and shader tools remain under their upstream parent directories.

Each `.tar.xz` archive is sorted and has normalized timestamps, ownership, and modes. The sidecar metadata records the SHA-256, byte size, expanded size, archive root, official input checksum, source revisions, and packager commit.

## Comparison with Homu's r29 package

The Homu r29 archive was inspected as a reference only; its scripts and output are not copied. Its SHA-256 is `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d` and its size is `160187360` bytes. Homu uses `linux-arm64` as the real host directory and keeps `linux-x86_64` as a compatibility alias; AIDE+ expects `linux-aarch64`, so this repository uses that spelling and supplies the x86_64 alias.

Both the [published r29](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/releases/tag/r29) and [Homu](https://github.com/HomuHomu833/android-ndk-custom) rebuild LLVM, make, yasm and shader tools. After mapping `linux-arm64/` to `linux-aarch64/` and excluding directories, Python bytecode caches and `package.xml`, we counted 7,924 paths here and 10,147 in Homu, with 7,773 in common. Our 151 additional paths include LLDB, licenses and source records. Most of the 2,374 paths unique to Homu are Python files in the LLVM tree. Desktop simpleperf executables and host Python are omitted. LLDB has no Python support. The Python launchers for `ndk-gdb` and `ndk-stack` remain unverified. Each of the three `linux-aarch64` directories has relative aliases for `linux-arm64` and `linux-x86_64`.

## Index

The stable index URL is [`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json). Each entry uses `kind: ndk`, the official `Pkg.Revision`, the asset URL and SHA-256, `archiveRoot`, `minApi`, `expandedSize`, prerelease state, upstream checksum, and build provenance. AIDE+ installs the package under `android-sdk/ndk/<Pkg.Revision>`.

## Release and verification

[Google r29](https://github.com/android/ndk/releases/tag/r29) was released on 2025-10-06. The [ARM64 run](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49327439934) compiled, linked via an `ld.lld` child, ran hello, compiled a shader and built `libsmoke.so` using `ndk-build`. The downloaded asset measured 327,608,984 bytes with SHA-256 `78cf99d89c833ce79f154702ccb8ec0532904e3f15a57876f83d62ba408e0bbf`.

## Discovery and backfill

When run manually (there is no schedule), `release.yml` reads [Google SDK XML](https://dl.google.com/android/repository/repository2-3.xml). It selects the latest stable revision of every major from r17 onward, plus fixed AGP defaults. Current stable tips are r17c, r18b, r19c, r20b, r21e, r22b, r23c, r24, r25c, r26d, r27d, r28c, r29 and r30. Only the newest beta or RC of the next major is queued, with RC taking precedence. Stable release ends preview discovery for that major. Existing public revisions and previews stay in the index.

The first two links below point to the Google Maven source JARs containing `ANDROID_GRADLE_PLUGIN_FIXED_DEFAULT_NDK_VERSION` in `NdkLocator.kt`. Later links point to Google's Compatibility tables. [versions.json](versions.json) pins historical defaults and verified downloads. Discovery checks [Google Maven metadata](https://dl.google.com/dl/android/maven2/com/android/tools/build/gradle/maven-metadata.xml) and release notes for new stable AGP series, logging warnings and retrying on the next scan if parsing fails.

| AGP | ndkVersion | NDK |
|---|---|---|
| [3.6](https://dl.google.com/dl/android/maven2/com/android/tools/build/gradle/3.6.0/gradle-3.6.0-sources.jar) | 20.0.5594570 | r20 |
| [4.0](https://dl.google.com/dl/android/maven2/com/android/tools/build/gradle/4.0.0/gradle-4.0.0-sources.jar) | 21.0.6113669 | r21 |
| [4.1](https://developer.android.com/build/releases/agp-4-1-0-release-notes) | 21.1.6352462 | r21b |
| [4.2](https://developer.android.com/build/releases/agp-4-2-0-release-notes) – [7.2](https://developer.android.com/build/releases/agp-7-2-0-release-notes) | 21.4.7075529 | r21e |
| [7.3](https://developer.android.com/build/releases/agp-7-3-0-release-notes) – [7.4](https://developer.android.com/build/releases/agp-7-4-0-release-notes) | 23.1.7779620 | r23b |
| [8.0](https://developer.android.com/build/releases/agp-8-0-0-release-notes) – [8.3](https://developer.android.com/build/releases/agp-8-3-0-release-notes) | 25.1.8937393 | r25b |
| [8.4](https://developer.android.com/build/releases/agp-8-4-0-release-notes) – [8.6](https://developer.android.com/build/releases/agp-8-6-0-release-notes) | 26.1.10909125 | r26b |
| [8.7](https://developer.android.com/build/releases/agp-8-7-0-release-notes) – [8.13](https://developer.android.com/build/releases/agp-8-13-0-release-notes) | 27.0.12077973 | r27 |
| [9.0](https://developer.android.com/build/releases/agp-9-0-0-release-notes) – [9.5](https://developer.android.com/build/releases/agp-9-5-0-release-notes) | 28.2.13676358 | r28c |

Each batch skips public releases, permanent `skip` records and `manual` holds. It takes up to three tags newest first with two parallel builds. [failed.json](failed.json) tracks the stage, reason, run and timestamp. Three retries are allowed after the first failure, at least 24 hours apart. Automated retries of a failed official ARM64 package prefer rebuilding from the same revision's verified x86_64 input. After four failures a separate job synchronizes one [build-failure issue](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/issues?q=label%3Abuild-failure) per `manual` tag. Further failures append comments and publication closes it. After pushing a fix, run `gh workflow run release.yml --ref main -f tag=r26d` to override a hold or cooldown. Omit the tag for the next batch. Reuse successful same-tag artifacts with `-f reuse_llvm_run_id=...` or `-f reuse_hosts_run_id=...`. Publication checks the smoke digest. Index regeneration checks all public releases and runs `python3 -m packager.index --check` before pushing.

## Legacy layout and limitations

See [index.json](index.json) for availability. The recipes use `H=linux-aarch64` with `linux-arm64` and `linux-x86_64` links. `L=toolchains/llvm/prebuilt/H` and `G=toolchains/<name>-4.9/prebuilt/H`. General tools live in `prebuilt/H/bin`, shaders under `shader-tools/H`. GNU prefixes are `aarch64-linux-android-`, `arm-linux-androideabi-`, `i686-linux-android-` and `x86_64-linux-android-`. G names are respectively `aarch64-linux-android`, `arm-linux-androideabi`, `x86` and `x86_64`.

| NDK | Default / LLD available | GNU tools | Headers and libraries |
|---|---|---|---|
| r17c | GNU / no | G/bin | root sysroot + platforms |
| r18b | GNU / yes | G/bin | root sysroot + platforms |
| r19c, r20, r20b, r21, r21b, r21e | GNU / yes | G/bin and L/bin | L/sysroot plus root sysroot and platforms |
| r22b | LLD | G/bin and L/bin | L/sysroot |
| r23b, r23c | LLD | L/bin, as only | L/sysroot |
| r24 onward | LLD | none | L/sysroot |

The manifest pins split LLVM/Clang/LLD trees for r17–20 and the monorepo for r21. AOSP has no separate binutils tags for r17c and r22b. The recipes use `ndk-r17b` and `ndk-r22` respectively and record actual commits. Binutils 2.27 builds per target and matches upstream `ld` bytes to BFD or gold. Desktop C++ runtimes and plugins under the GNU host directories are removed and recorded; target libgcc and CRT remain. The smoke test exercises the GNU default for r17–21 plus both BFD and gold through r22. New packages must pass API 28 ELF checks, compile/link/run, ndk-build and a pinned CMake 3.22.1 + Ninja project on arm64 bionic.

New archives record `layout` and `omitted` in `aide-package.json` and the sidecar. Custom builds omit host GCC, GDB, Python, desktop simpleperf and RenderScript compilers. Early minimal LLVM builds omit host LLDB and clang-tools-extra. When legacy glslang has no root LICENSE, the package keeps its source archive and the full text of source files carrying copyright notices. Debug scripts requiring Python may not work. For r17 the ABI table is generated from `meta/abis.json` at package time. Smoke sets APP_PLATFORM, NDK_DEBUG, NDK_PROJECT_PATH=null and explicit output directories. Some releases still use Python to infer platforms from project.properties, read minSdkVersion or debuggable from AndroidManifest.xml, or generate compile_commands.json. Supply a compatible `NDK_HOST_PYTHON` for those paths.

The Android API ELF check requires strong undefined imports to be provided by API 28. Undefined weak imports represent optional runtime capabilities that bionic resolves to null when unavailable; older Clang weakly references API 30 memfd_create for CPU feature detection, so this must not be mistaken for an API 28 incompatibility.

Legacy `sources/third_party/vulkan/src/build-android/jniLibs/<ABI>/libVkLayer_*.so` files are application target Vulkan validation layers. Their official bytes remain intact and do not use the host API 28 audit. This exemption covers only layer libraries under the six historical target ABI directories; other programs in the Vulkan tree still receive the full host audit.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

The GitHub Actions workflow runs the unit tests and shell syntax checks. LLVM and host-tool builds are separate so an interrupted build can continue from its last successful artifact. See [`LICENSE`](LICENSE) for this repository's MIT license; packages retain upstream license notices and source references.
