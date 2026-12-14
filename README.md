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
| GNU make / yasm | AOSP `ndk-r29` tag |

The upstream r29 Linux archive is `783549481` bytes with SHA-1 `87e2bb7e9be5d6a1c6cdf5ec40dd4e0c6d07c30b`. Build checkpoints are split across Actions jobs so no single LLVM job exceeds the hosted-runner limit. Intermediate artifacts are keyed by the locked LLVM revision and are reused when resuming a run.

If Google publishes an ARM64 host package, the workflow first routes it through the ARM64 package and smoke path. It is only suitable for direct repackaging if the Android/PRoot smoke succeeds. The r31 Beta 1 archive has been verified at `687475634` bytes with SHA-1 `be1d2d5505fcee614bb81e43b77abf06b8751be3`; its Clang currently reports `libc_musl.so` and `libjemalloc5.so` dependencies and has no `PT_INTERP`, so compatibility still depends on the actual smoke result.

## Runtime and package layout

The preferred runtime is AIDE+'s uProot. Host executables therefore need to be Android aarch64, dynamically linked to bionic, PIE, and use `/system/bin/linker64`; dependencies must be Android system libraries and the Android API note must not exceed API 28. The CI ELF audit rejects x86_64, glibc, static, non-PIE, unexpected interpreter, and over-API binaries. Functional smoke runs on an ARM64 Actions runner inside a pinned Termux bionic container. It checks Clang plus an actual link and run, GNU make, yasm, glslc, and a small `ndk-build` project.

The archive has one top-level directory named after the upstream NDK package, for example `android-ndk-r29/`. AIDE+ installs it at `android-sdk/ndk/<Pkg.Revision>`. The Android host directories are named `linux-aarch64`; `linux-x86_64` aliases are retained for NDK scripts that still probe that host name. LLVM, general prebuilt tools, and shader tools remain under their upstream parent directories.

Each `.tar.xz` archive is sorted and has normalized timestamps, ownership, and modes. The sidecar metadata records the SHA-256, byte size, expanded size, archive root, official input checksum, source revisions, and packager commit.

## Comparison with Homu's r29 package

The Homu r29 archive was inspected as a reference only; its scripts and output are not copied. Its SHA-256 is `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d` and its size is `160187360` bytes. Homu uses `linux-arm64` as the real host directory and keeps `linux-x86_64` as a compatibility alias; AIDE+ expects `linux-aarch64`, so this repository uses that spelling and supplies the x86_64 alias.

After normalizing `linux-arm64` to `linux-x86_64` in the path comparison and excluding Python bytecode caches plus `package.xml`, the Homu and Google r29 ZIP manifests contain 10,147 and 9,692 paths. They share 8,440 paths; Homu has 1,707 additional paths and the Google archive has 1,252 paths absent from Homu. Differences include host Python files/configuration, debugger and Python package files, and rebuilt host-tool support files. Final package differences will be recorded again against the published artifact.

## Index

The stable index URL is [`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json). Each entry uses `kind: ndk`, the official `Pkg.Revision`, the asset URL and SHA-256, `archiveRoot`, `minApi`, `expandedSize`, prerelease state, upstream checksum, and build provenance. AIDE+ installs the package under `android-sdk/ndk/<Pkg.Revision>`.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

The GitHub Actions workflow runs the unit tests and shell syntax checks. LLVM and host-tool builds are separate so an interrupted build can continue from its last successful artifact. See [`LICENSE`](LICENSE) for this repository's MIT license; packages retain upstream license notices and source references.
