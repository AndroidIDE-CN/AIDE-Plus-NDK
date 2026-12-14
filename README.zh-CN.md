# AIDE-Plus-NDK

[English](README.md)

本仓库为 AIDE+ 打包 aarch64 Android 可用的 Android NDK。保留 Google NDK 内容，把 Linux 宿主程序换成面向 Android bionic 构建的工具。成品以可复现的 `.tar.xz` 发布到 GitHub Release，并登记在 [`index.json`](index.json)。

## 上游校验

`packager.upstream` 读取 Google 的 `repository2-3.xml`，在解包前核对官方 URL、字节数、SHA-1 与 `source.properties` 版本。首批输入锁定在 [`versions.json`](versions.json)；不完整或校验不符的下载会被拒绝。

自建包由 `packager.sources` 读取 `AndroidVersion.txt`、`clang_source_info.md`、NDK manifest 与 `PATCHES.json`。脚本固定 AOSP `toolchain/llvm-project` 和 `toolchain/llvm_android` 提交，核对 Clang 补丁列表并按序应用。其他宿主工具从对应 NDK 的 AOSP 标签构建。r29 的来源锁定如下：

| 输入 | 修订 |
|---|---|
| LLVM 基础源码 | `386af4a5c64ab75eaee2448dc38f2e34a40bfed0` |
| `toolchain/llvm-project` | `5e96669f06077099aa41290cdb4c5e6fa0f59349` |
| `toolchain/llvm_android` | `1dab3288f660d43a6cb2479107e2b54b3ab0a2a1` |
| Clang 补丁集 | 46 个补丁，与 NDK 元数据核对 |
| GNU make / yasm | AOSP `ndk-r29` 标签 |

r29 官方 Linux 包大小为 `783549481` 字节，SHA-1 为 `87e2bb7e9be5d6a1c6cdf5ec40dd4e0c6d07c30b`。LLVM 构建拆成多个 Actions 阶段，避免单个托管运行器任务超过时限；接力时按 LLVM 修订复用成功的中间产物。

如果 Google 提供 ARM64 宿主包，工作流会先走官方 ARM64 包与冒烟测试路径；只有实际 PRoot/Android 冒烟通过后才可直接重打。r31 Beta 1 官方包已核对大小 `687475634` 字节和 SHA-1 `be1d2d5505fcee614bb81e43b77abf06b8751be3`。当前已观察到其中 Clang 依赖 `libc_musl.so`、`libjemalloc5.so` 且没有 `PT_INTERP`，所以仍需以实际运行测试判断兼容性。

## 运行要求与目录

首选 AIDE+ uProot。宿主程序需要是 Android aarch64 动态 bionic PIE，解释器为 `/system/bin/linker64`；依赖必须是 Android 系统库，Android API note 不得高于 API 28。CI 的 ELF 检查会拒绝 x86_64、glibc、静态、非 PIE、解释器不符及 API 超限程序。ARM64 Actions runner 会在固定版本 Termux bionic 容器中执行实际冒烟：Clang 编译、启动 `ld.lld` 并运行产物，GNU make、yasm、glslc，以及一个小型 `ndk-build` 项目。

归档只有一个上游 NDK 名称作为顶层目录，例如 `android-ndk-r29/`。AIDE+ 安装位置为 `android-sdk/ndk/<Pkg.Revision>`。Android 宿主目录使用 `linux-aarch64`；同时保留 `linux-x86_64` 别名，供仍按该名字探测宿主平台的 NDK 脚本使用。LLVM、普通预构建工具和 shader 工具仍放在上游对应父目录下。

每个 `.tar.xz` 都会排序条目并统一时间、属主与权限。旁置的 JSON 元数据记录 SHA-256、文件大小、展开大小、归档根目录、官方输入校验值、源码修订和打包提交。

## 与 Homu r29 包的比较

这里只把 Homu r29 包作为目录结构参考，没有复制其脚本或产物。该包 SHA-256 为 `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d`，大小为 `160187360` 字节。Homu 使用真实目录 `linux-arm64`，并保留 `linux-x86_64` 兼容别名；AIDE+ 期望 `linux-aarch64`，本仓库采用该名称并提供 x86_64 别名。

把 `linux-arm64` 归一化成 `linux-x86_64`，并排除 Python 字节码缓存和 `package.xml` 后，Homu 与 Google r29 ZIP 文件清单分别有 10,147 和 9,692 个路径，共有 8,440 个路径；Homu 多出 1,707 个，Google 包有 1,252 个未出现在 Homu 清单中的路径。差异包括宿主 Python 文件与配置、调试器和 Python 包文件，以及重建宿主工具的支持文件。首个正式成品发布后，会再对成品清单做一次比较并记录结果。

## 索引

固定索引地址：[`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json)。每项包含 `kind: ndk`、官方 `Pkg.Revision`、资产 URL 与 SHA-256、`archiveRoot`、`minApi`、`expandedSize`、预发布标记、上游校验值和构建来源。AIDE+ 将其安装到 `android-sdk/ndk/<Pkg.Revision>`。

## 开发

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

GitHub Actions 会运行单测和 shell 语法检查。LLVM 与宿主工具分开构建，成功阶段会作为后续接力输入。仓库脚本采用 MIT 许可，见 [`LICENSE`](LICENSE)；归档保留上游许可证和源码来源。
