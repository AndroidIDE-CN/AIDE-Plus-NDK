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
| GNU make 4.3 | [GNU](https://ftp.gnu.org/gnu/make/make-4.3.tar.gz), SHA-256 `e05fdde47c5f7ca45cb697e973894ff4f5d79e13b750ed57d7b66d8defc78e19` |
| yasm 1.3.0 / shaderc v2022.3 / SPIRV-Tools v2022.4 | AOSP `ndk-r29` |

r29 官方 Linux 包大小为 `783549481` 字节，SHA-1 为 `87e2bb7e9be5d6a1c6cdf5ec40dd4e0c6d07c30b`。LLVM 构建拆成多个 Actions 阶段，避免单个托管运行器任务超过时限；接力时按 LLVM 修订复用成功的中间产物。

如果 Google 提供 ARM64 宿主包，工作流会先走官方 ARM64 包与冒烟测试路径；只有实际 PRoot/Android 冒烟通过后才可直接重打。r31 Beta 1 官方包已核对大小 `687475634` 字节和 SHA-1 `be1d2d5505fcee614bb81e43b77abf06b8751be3`。当前已观察到其中 Clang 依赖 `libc_musl.so`、`libjemalloc5.so` 且没有 `PT_INTERP`。此包不符合动态 bionic 要求，工作流从校验过的 x86_64 包自建。[通用 PRoot 探测](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49298450785)在打印 shell 标记前收到信号 11，未验证 AIDE+ 真机 PRoot。

## 运行要求与目录

首选 AIDE+ uProot。宿主程序需要是 Android aarch64 动态 bionic PIE，解释器为 `/system/bin/linker64`；依赖必须是 Android 系统库，Android API note 不得高于 API 28。CI 的 ELF 检查会拒绝 x86_64、glibc、静态、非 PIE、解释器不符及 API 超限程序。ARM64 Actions runner 会在固定版本 Termux bionic 容器中执行实际冒烟：Clang 编译、启动 `ld.lld` 并运行产物，GNU make、yasm、glslc，以及一个小型 `ndk-build` 项目。

归档只有一个上游 NDK 名称作为顶层目录，例如 `android-ndk-r29/`。AIDE+ 安装位置为 `android-sdk/ndk/<Pkg.Revision>`。Android 宿主目录使用 `linux-aarch64`；同时保留 `linux-x86_64` 别名，供仍按该名字探测宿主平台的 NDK 脚本使用。LLVM、普通预构建工具和 shader 工具仍放在上游对应父目录下。

每个 `.tar.xz` 都会排序条目并统一时间、属主与权限。旁置的 JSON 元数据记录 SHA-256、文件大小、展开大小、归档根目录、官方输入校验值、源码修订和打包提交。

## 与 Homu r29 包的比较

这里只把 Homu r29 包作为目录结构参考，没有复制其脚本或产物。该包 SHA-256 为 `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d`，大小为 `160187360` 字节。Homu 使用真实目录 `linux-arm64`，并保留 `linux-x86_64` 兼容别名；AIDE+ 期望 `linux-aarch64`，本仓库采用该名称并提供 x86_64 别名。

对下载的 [r29 成品](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/releases/tag/r29) 与 [Homu](https://github.com/HomuHomu833/android-ndk-custom) 逐项比较。两者都重建宿主 LLVM、make、yasm 和 shader 工具。将 `linux-arm64/` 归一为 `linux-aarch64/`，忽略目录、Python 字节码缓存和 `package.xml`，本包有 7,924 个路径，Homu 有 10,147 个，共有 7,773 个。本包独有 151 个，包括 LLDB、许可证和源码记录。Homu 独有 2,374 个，主要是 LLVM 目录里的 Python 文件。本包移除桌面版 simpleperf 程序和宿主 Python，LLDB 不带 Python 支持。`ndk-gdb` 和 `ndk-stack` 的 Python 启动器未验证。三个宿主目录均为 `linux-aarch64`，各有 `linux-arm64`、`linux-x86_64` 两个相对链接。

## 索引

固定索引地址：[`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json)。每项包含 `kind: ndk`、官方 `Pkg.Revision`、资产 URL 与 SHA-256、`archiveRoot`、`minApi`、`expandedSize`、预发布标记、上游校验值和构建来源。AIDE+ 将其安装到 `android-sdk/ndk/<Pkg.Revision>`。

## 发布与验收

[Google r29](https://github.com/android/ndk/releases/tag/r29) 于 2025-10-06 发布。本仓库的 [ARM64 验收](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49327439934) 完成 Clang 编译、子进程调用 `ld.lld`、运行 hello、着色器编译和 `ndk-build` 生成 `libsmoke.so`。新包为 327,608,984 字节，下载 SHA-256 为 `78cf99d89c833ce79f154702ccb8ec0532904e3f15a57876f83d62ba408e0bbf`。

`release.yml` 每天 UTC 03:27 从 Google XML 发现新版本及首批缺项，每次最多三个版本，并行两个。手动指定 `tag` 可以重打原版本。成功的冒烟摘要与待发布文件匹配后才能发布。失败记录见 [failed.json](failed.json)，待人工修复后按标签重试。预发布标记由官方 beta 或 rc 标签决定。实际可用的版本以公开索引为准。

## 开发

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

GitHub Actions 会运行单测和 shell 语法检查。LLVM 与宿主工具分开构建，成功阶段会作为后续接力输入。仓库脚本采用 MIT 许可，见 [`LICENSE`](LICENSE)；归档保留上游许可证和源码来源。
