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

首选 AIDE+ uProot。宿主程序需要是 Android aarch64 动态 bionic PIE，解释器为 `/system/bin/linker64`；依赖必须是 Android 系统库，Android API note 不得高于 API 28。CI 的 ELF 检查会拒绝 x86_64、glibc、静态、非 PIE、解释器不符及 API 超限程序。ARM64 Actions runner 会在固定版本 Termux bionic 容器中执行实际冒烟：Clang 编译、启动该版实际链接器并运行产物，GNU make、存在时的 yasm/glslc，以及小型 `ndk-build` 和 CMake 项目。旧版还分别执行 GNU BFD 和 gold 链接，不能用 LLD 的成功代替 GNU 验收。

归档只有一个上游 NDK 名称作为顶层目录，例如 `android-ndk-r29/`。AIDE+ 安装位置为 `android-sdk/ndk/<Pkg.Revision>`。Android 宿主目录使用 `linux-aarch64`；同时保留 `linux-x86_64` 别名，供仍按该名字探测宿主平台的 NDK 脚本使用。LLVM、普通预构建工具和 shader 工具仍放在上游对应父目录下。

每个 `.tar.xz` 都会排序条目并统一时间、属主与权限。旁置的 JSON 元数据记录 SHA-256、文件大小、展开大小、归档根目录、官方输入校验值、源码修订和打包提交。

## 与 Homu r29 包的比较

这里只把 Homu r29 包作为目录结构参考，没有复制其脚本或产物。该包 SHA-256 为 `9c42546e3ad2c65ba7e3cac8d9a952944534242e176bbf037703e83a2ac8c18d`，大小为 `160187360` 字节。Homu 使用真实目录 `linux-arm64`，并保留 `linux-x86_64` 兼容别名；AIDE+ 期望 `linux-aarch64`，本仓库采用该名称并提供 x86_64 别名。

对下载的 [r29 成品](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/releases/tag/r29) 与 [Homu](https://github.com/HomuHomu833/android-ndk-custom) 逐项比较。两者都重建宿主 LLVM、make、yasm 和 shader 工具。将 `linux-arm64/` 归一为 `linux-aarch64/`，忽略目录、Python 字节码缓存和 `package.xml`，本包有 7,924 个路径，Homu 有 10,147 个，共有 7,773 个。本包独有 151 个，包括 LLDB、许可证和源码记录。Homu 独有 2,374 个，主要是 LLVM 目录里的 Python 文件。本包移除桌面版 simpleperf 程序和宿主 Python，LLDB 不带 Python 支持。`ndk-gdb` 和 `ndk-stack` 的 Python 启动器未验证。三个宿主目录均为 `linux-aarch64`，各有 `linux-arm64`、`linux-x86_64` 两个相对链接。

## 索引

固定索引地址：[`https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json`](https://raw.githubusercontent.com/AndroidIDE-CN/AIDE-Plus-NDK/main/index.json)。每项包含 `kind: ndk`、官方 `Pkg.Revision`、资产 URL 与 SHA-256、`archiveRoot`、`minApi`、`expandedSize`、预发布标记、上游校验值和构建来源。AIDE+ 将其安装到 `android-sdk/ndk/<Pkg.Revision>`。

## 发布与验收

[Google r29](https://github.com/android/ndk/releases/tag/r29) 于 2025-10-06 发布。本仓库的 [ARM64 验收](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/actions/runs/49327439934) 完成 Clang 编译、子进程调用 `ld.lld`、运行 hello、着色器编译和 `ndk-build` 生成 `libsmoke.so`。新包为 327,608,984 字节，下载 SHA-256 为 `78cf99d89c833ce79f154702ccb8ec0532904e3f15a57876f83d62ba408e0bbf`。

## 自动发现与回填

手动运行时（不设定时任务），`release.yml` 读取 [Google SDK XML](https://dl.google.com/android/repository/repository2-3.xml)，从 r17 起每个大版本取最新正式修订，另取 AGP 的固定默认 NDK。当前正式修订为 r17c、r18b、r19c、r20b、r21e、r22b、r23c、r24、r25c、r26d、r27d、r28c、r29、r30。只追最高正式版的下一个大版本的最新 beta 或 RC，RC 优先。转正后停止追该系列预发布版。已经公开的旧修订和预发布版仍保留在索引中。

AGP 3.6 和 4.0 取 Google Maven 源码包 `NdkLocator.kt` 中的 `ANDROID_GRADLE_PLUGIN_FIXED_DEFAULT_NDK_VERSION`，其后按发布说明 Compatibility 表核实。[versions.json](versions.json) 保存历史默认值和已核对的下载锁。新 AGP 系列通过 [Maven 元数据](https://dl.google.com/dl/android/maven2/com/android/tools/build/gradle/maven-metadata.xml) 和发布说明自动补充，无法解析时在计划日志告警，下次再试。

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

去掉公开 Release、永久跳过的 `skip` 和待人工处理的 `manual`，按新到旧每批最多 3 个，并发 2 个。[failed.json](failed.json) 记录失败阶段、原因、run 和时间，初次失败后最多再试 3 次，每次至少隔 24 小时。官方 ARM64 包未通过时，自动重试优先用同版 x86_64 官方输入交叉编译。第四次失败转 `manual`，由单独的 `issues` job 同步 [build-failure 工单](https://github.com/AndroidIDE-CN/AIDE-Plus-NDK/issues?q=label%3Abuild-failure)，同版追加评论，发布后关闭。修复并推至 main 后可执行 `gh workflow run release.yml --ref main -f tag=r26d`，手动重试可越过冷却和暂停。省略 tag 即执行下一批。复用同版成功阶段时传 `-f reuse_llvm_run_id=...` 或 `-f reuse_hosts_run_id=...`。发布前校验冒烟 SHA-256，按全部公开 Release 重建索引，`python3 -m packager.index --check` 失败则不推送。

## 旧版布局和限制

下表是配方，已发布版本以 [index.json](index.json) 为准。`H` 为 `linux-aarch64`，兼容相对链接为 `linux-arm64`、`linux-x86_64`。`L` 为 `toolchains/llvm/prebuilt/H`，`G` 为 `toolchains/<工具链名>-4.9/prebuilt/H`。普通工具在 `prebuilt/H/bin`，着色器工具在 `shader-tools/H`。GNU 前缀为 `aarch64-linux-android-`、`arm-linux-androideabi-`、`i686-linux-android-`、`x86_64-linux-android-`，对应 G 的目录名为 `aarch64-linux-android`、`arm-linux-androideabi`、`x86`、`x86_64`。

| NDK | 默认链接器 / LLD | GNU 工具 | 头文件和库 |
|---|---|---|---|
| r17c | GNU / 无 | G/bin | 根 sysroot + platforms |
| r18b | GNU / 有 | G/bin | 根 sysroot + platforms |
| r19c、r20、r20b、r21、r21b、r21e | GNU / 有 | G/bin 和 L/bin | L/sysroot，保留根 sysroot 和 platforms |
| r22b | LLD | G/bin 和 L/bin | L/sysroot |
| r23b、r23c | LLD | L/bin 仅 as | L/sysroot |
| r24 及以上 | LLD | 无 | L/sysroot |

r17–r20 从各自清单中独立锁定 LLVM、Clang、LLD，r21 使用清单锁定的 LLVM 单仓。r17c 和 r22b 没有独立的 AOSP binutils 标签，分别使用该系列的 `ndk-r17b`、`ndk-r22`，实际提交随包记录。GNU 2.27 按每个目标构建，依据原包 `ld` 与 `ld.bfd`、`ld.gold` 的字节匹配选择别名。移除并登记 GNU 宿主目录的桌面 C++ 运行库和插件，保留目标 libgcc 和 CRT。r17–r21 冒烟实际执行默认 GNU 链接及 BFD、gold，r22 也测两个 GNU 链接器。所有新包须通过 API 28 宿主 ELF 检查、arm64 bionic 下的编译链接运行、`ndk-build` 和校验过的 CMake 3.22.1 + Ninja 小工程。

新包 `aide-package.json` 和旁置 JSON 记录 `layout`、`omitted`。自建包不带宿主 GCC、GDB、Python、桌面 simpleperf 或 RenderScript 编译器，早期精简 LLVM 也不带宿主 LLDB 和 clang-tools-extra。旧版 glslang 没有根级 LICENSE 时，包内保留该版本源码归档及带版权声明的源码全文。需要 Python 的调试脚本不保证可用。r17 的 ABI 表在打包时由原包 `meta/abis.json` 生成。冒烟指定 APP_PLATFORM、NDK_DEBUG、NDK_PROJECT_PATH=null 和输出目录。部分版本从 project.properties 推导平台、解析 AndroidManifest.xml 的 minSdkVersion 或 debuggable、生成 compile_commands.json 时仍调用 Python，普通 `ndk-build` 已把 GNU make shell 固定为 Android 的 `/system/bin/sh`，不依赖宿主 `/bin/sh`。显式指定 `APP_PLATFORM`、`NDK_DEBUG`、`NDK_PROJECT_PATH=null` 的小工程不需要 Python；r17 的 ABI 表改为从 NDK 元数据生成。自动推导 project.properties 中的平台、解析 AndroidManifest.xml 的 minSdkVersion 或 debuggable、启用 sanitizer 参数解析、生成 compile_commands.json 以及调试脚本仍会调用 Python，须由调用环境提供与该脚本兼容的 `NDK_HOST_PYTHON`。

ELF 的 Android API 检查只要求强未定义导入能由 API 28 提供。未定义弱导入是可选运行时能力，bionic 缺少时解析为 null；旧版 Clang 为 CPU 特性检测弱引用 API 30 才有的 memfd_create，故不应误判为 API 28 不兼容。

旧包 `sources/third_party/vulkan/src/build-android/jniLibs/<ABI>/libVkLayer_*.so` 是应用目标端的 Vulkan 校验层，保留官方字节，不按宿主工具的 API 28 规则判定。豁免仅覆盖历史六个目标 ABI 下的校验层库；同目录之外的程序仍执行完整宿主审计。

## 开发

```sh
python3 -m unittest discover -s tests -v
python3 -m packager.sources route r29
```

GitHub Actions 会运行单测和 shell 语法检查。LLVM 与宿主工具分开构建，成功阶段会作为后续接力输入。仓库脚本采用 MIT 许可，见 [`LICENSE`](LICENSE)；归档保留上游许可证和源码来源。
