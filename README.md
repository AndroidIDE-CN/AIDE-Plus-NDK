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

The preferred runtime is AIDE+'s uProot. Host executables therefore need to be Android aarch64, dynamically linked to bionic, PIE, and use `/system/bin/linker64`; dependencies must be Android system libraries and the Android API note must not exceed API 28. The CI ELF audit rejects x86_64, glibc, static, non-PIE, unexpected interpreter, and over-API binaries. Functional smoke runs on an ARM64 Actions runner inside a pinned Termux bionic container. It checks Clang plus an actual link and run, GNU make, yasm, glslc, and a small `ndk-build` project.

The archive has one top-level directory named after the upstream NDK package, for example `android-ndk-r29/`. AIDE+ installs it at `android-sdk/ndk/<Pkg.Revision>`. The Android host directories are named `linux-aarch64`; `linux-x86_64` aliases are retained for NDK scripts that still probe that host name. LLVM, general prebuilt tools, and shader tools remain under their upstream parent directories.

Each `.tar.xz` archive is sorted and has normalized timestamps, ownership, and modes. The sidecar metadata records the SHA-256, byte size, expanded size, archive root, official input checksum, source revisions, and packager commit.

## Comparison with Homu's r29 package

The Homu r29 archive was inspected as a reference only; its scripts and output are not copied. Its SHA-256 is `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d` and its size is `160187360` bytes. Homu uses `linux-arm64` as the real host directory and keeps `linux-x86_64` as a compatibility alias; AIDE+ expects `linux-aarch64`, so this repository uses that spelling and supplies the x86_64 alias.

Both the [published r29](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/releases/tag/r29) and [Homu](https://github.com/HomuHomu833/android-ndk-custom) rebuild LLVM, make, yasm and shader tools. After mapping `linux-arm64/` to `linux-aarch64/` and excluding directories, Python bytecode caches and `package.xml`, we counted 7,924 paths here and 10,147 in Homu, with 7,773 in common. Our 151 additional paths include LLDB, licenses and source records. Most of the 2,374 paths unique to Homu are Python files in the LLVM tree. Desktop simpleperf executables and host Python are omitted. LLDB has no Python support. The Python launchers for `ndk-gdb` and `ndk-stack` remain unverified. Each of the three `linux-aarch64` directories has relative aliases for `linux-arm64` and `linux-x86_64`.

## Index

The stable index URL is [`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json). Each entry uses `kind: ndk`, the official `Pkg.Revision`, the asset URL and SHA-256, `archiveRoot`, `minApi`, `expandedSize`, prerelease state, upstream checksum, and build provenance. AIDE+ installs the package under `android-sdk/ndk/<Pkg.Revision>`.

## Release and verification

[Google r29](https://github.com/android/ndk/releases/tag/r29) was released on 2025-10-06. The [ARM64 run](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49327439934) compiled, linked via an `ld.lld` child, ran hello, compiled a shader and built `libsmoke.so` using `ndk-build`. The downloaded asset measured 327,608,984 bytes with SHA-256 `78cf99d89c833ce79f154702ccb8ec0532904e3f15a57876f83d62ba408e0bbf`.

At 03:27 UTC daily, `release.yml` scans Google XML for new releases and missing initial tags. Each batch selects up to three tags with two concurrent builds. A manual `tag` rebuilds the same release. The archive must match its successful smoke digest. Entries in [failed.json](failed.json) await manual retry after a fix. Official beta and rc tags carry the prerelease flag. See the public index for availability.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

The GitHub Actions workflow runs the unit tests and shell syntax checks. LLVM and host-tool builds are separate so an interrupted build can continue from its last successful artifact. See [`LICENSE`](LICENSE) for this repository's MIT license; packages retain upstream license notices and source references.
