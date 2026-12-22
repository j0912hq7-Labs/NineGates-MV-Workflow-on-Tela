# 定妆结构控制补丁

定妆的第一趟用骨架图或深度图定姿势。官方发布的 `sd-cli` 没有这个功能，所以我给 stable-diffusion.cpp 打了一个补丁。这个目录放着补丁、构建时用到的输入和三份许可证原文。

编出来的程序在登记表里叫 `sd.q21fun`，放在 `system\still\q21fun\sd-cli.exe`。没有它，定妆的其余三趟、特写和视频照样能跑。

> [!IMPORTANT]
> **这里没有一键构建脚本**\
> 我的那份是手工编出来的，没有留下脚本，也没有在干净的机器上重做过。下面写的是输入、顺序和要替换的占位符，不是保证一次编过的配方。编不过的话，来 Issues 告诉我卡在哪一步。

## 文件

| 文件 | 字节 | SHA-256 | 是什么 |
| :--- | ---: | :--- | :--- |
| `qwen21-union.patch` | 20,718 | `003a390cf4e65a5f1749a34e960100f43bbd38f12a1ad23443cce32c50bfc734` | 补丁本体，383 行，改 8 个文件，新增 1 个 |
| `ggml-local.cmake.in` | 329 | `8f744df8da9f6cc33ae8cadb1cbd141289e8f5617d53724d2153d7d7a15ca36a` | 让构建链接到发布包里现成的 ggml 库 |
| `build-info.json` | 1,892 | `8fb5c6011de40e73bdd2023cad2fa5d0f2e68e53bbe0e3aa3535d45388cc9f2f` | 我那次构建用的每个输入的地址和哈希 |
| `stable-diffusion.cpp-LICENSE` | 1,062 | `b53fa08f515cb5a6fff7b9fd8fcd0961a4b80df29d74372d25e1f9171aa042ee` | MIT |
| `ggml-LICENSE` | 1,078 | `94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d` | MIT |
| `PAI-Fun-LICENSE` | 7,831 | `8dc973f024ff95966bea25866efa443fd16776dcb1001e681e3d467ea572b28d` | Qwen Research License Agreement 原文 |

## 补丁做了什么

- `src/core/lmv21.h`（新增）和 `component_sources.cpp`：把 Qwen-Image 2.1 Fun-ControlNet Union 的权重当成一个单独的文件来读。只有设了 `LMV_Q21_FUN` 才会打开任何文件。一条命令只出一张图。
- `vae.cpp`：骨架图和深度图用当前的 VAE 编码成条件。它们不进参考图，也不进文字的 token 流。
- `qwen_image_2_1.hpp`：把条件接进主模型，可以设全强度持续到哪一步、衰减到哪一步。
- `generation_image.cpp`：给身份参考图加一个编码前的像素上限 `LMV_Q21_REF_PIXELS`，范围 393,216 到 4,194,304。它只限制参考图，不改输出画布。
- `ggml_extend_backend.cpp` 和 `util.cpp`：运行库改从 `LMV_Q21_LIB_DIR` 指的目录加载。
- `registration.cu`：去掉了两个注意力扩展的注册。
- `CMakeLists.txt`：链接预先编好的 CUDA 目标文件和库，版本号标成 `da36a8e-LMV21`。

## 构建输入

地址和哈希都在 `build-info.json` 里，这里列出来方便看。

| 输入 | 版本 |
| :--- | :--- |
| stable-diffusion.cpp 源码 | 提交 `da36a8e152bca4e6fcf10a9c11af5445082b1067` |
| ggml 源码 | 提交 `9bad7ce3328d8e28bf989c8589cbcf82eb9fa429` |
| 编译器 | llvm-mingw `20261215`，ucrt，x86_64 |
| CUDA 12.9 组件 | `cuda_cudart` 12.9.79、`cuda_cccl` 12.9.27、`cuda_nvcc` 12.9.86、`libcublas` 12.9.1.4 |
| 对照过的参考实现 | DiffSynth 提交 `7731c85a50dd2c2fed929444baf130762678694b` |

`build-info.json` 里前三项各是两行：第一行下载地址，第二行压缩包的 SHA-256。CUDA 四个组件只记了相对路径、哈希和大小，没有记是从哪个根地址下的；DiffSynth 只记了提交号，没有记仓库地址。这两处要你自己到 NVIDIA 的再分发目录和 DiffSynth 的仓库里对上。

构建记录没有覆盖的还有：

- `nvcc` 编 CUDA 目标文件用的命令行；
- `ggml.lib`、`ggml-base.lib` 这两个库文件是怎么做出来的。官方发布包装出来的只有 `ggml.dll`、`ggml-base.dll` 这些动态库，没有 `.lib`；
- CMake 的配置参数和生成器。

`ggml-local.cmake.in` 只有四行：声明一个叫 `ggml` 的接口库，给出头文件目录、四个编译宏（`GGML_SHARED`、`GGML_BACKEND_SHARED`、`GGML_BACKEND_DL`、`GGML_MAX_NAME=160`），再链接那两个导入库。它不编译 ggml。

## 顺序

1. 解开 stable-diffusion.cpp 和 ggml 的源码，各自对着 `build-info.json` 核哈希。
2. 在 stable-diffusion.cpp 的源码根目录打补丁：

   ```powershell
   git apply --ignore-whitespace <这个目录>\qwen21-union.patch
   ```

3. 补丁改过的 `CMakeLists.txt` 和 `ggml-local.cmake.in` 里有占位符 `@BUILD_ROOT@`。把它换成你的构建目录。那个目录下要有：
   - `ggml\include`、`ggml\src`，以及 `ggml.lib`、`ggml-base.lib`；
   - `cuda129\lib\x64\` 下的 CUDA 12.9 库；
   - `cuobj\` 下用 `nvcc` 编好的 CUDA 目标文件，文件名见补丁里 `target_sources` 那一行。
4. 用 llvm-mingw 和 CMake 构建 `sd-cli`。
5. 把 `sd-cli.exe` 放到 `system\still\q21fun\`，把这个目录里的六个文件复制到 `system\still\q21fun\sources\`。改版的引擎旁边要留着补丁和许可证。
6. 你编出来的程序哈希和我的不一样。把 [registry.json](../system/config/registry.json) 和 [models.lock.json](../system/config/models.lock.json) 里 `sd.q21fun` 的 `bytes` 和 `sha256` 改成你的，然后：

   ```powershell
   system\python312\python.exe -I -B -X utf8 system\tools\inventory.py --write
   ```

   ```powershell
   .\LMV.cmd doctor
   ```

我那份程序是 67,109,376 字节，SHA-256 `35b06c863c4f6164806140b2182c10d27c0ca606c9d5625f3bb8c789a7c26c10`，登记表里现在记的就是它。

## 运行时的环境变量

| 变量 | 意思 |
| :--- | :--- |
| `LMV_Q21_FUN` | Fun-ControlNet Union 权重的路径。不设就等于没打补丁 |
| `LMV_Q21_LIB_DIR` | 官方 `sd-cli` 发布包所在的目录，改版程序从这里找运行库 |
| `LMV_Q21_POSE` | 骨架图，PPM 格式 |
| `LMV_Q21_POSE_GAIN` | 骨架控制强度 |
| `LMV_Q21_DEPTH` | 深度图，PPM 格式 |
| `LMV_Q21_DEPTH_GAIN` | 深度控制强度 |
| `LMV_Q21_FULL_UNTIL` | 全强度持续到的进度 |
| `LMV_Q21_FADE_UNTIL` | 衰减到的进度 |
| `LMV_Q21_REF_PIXELS` | 身份参考图编码前的像素上限 |

骨架和深度一次只设一个。平时不用手设这些变量，`.\LMV.cmd still` 会照 [手册 06](../system/skills/live-action-mv/manuals/06-stills-identity.md) 的配方设好。

## 许可

- **被改的源文件**属于 stable-diffusion.cpp，MIT 许可；构建时链接的 ggml 也是 MIT。两份许可证原文在这个目录里。补丁里的上下文行是它们的代码。
- **补丁让引擎读的那份权重**（Qwen-Image 2.1 Fun-ControlNet Union）受 Qwen Research License Agreement 约束，原文是 `PAI-Fun-LICENSE`。它只许研究和评估用途，商用要另外向权利人申请。这个目录不带那份权重，也不带 Qwen 或 PAI 的任何文件。
- 那份协议第 3 条要求的声明：Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi Laboratory Technology Co., Ltd. All Rights Reserved.
- **补丁里我写的改动**还没有选定许可，和这个仓库的其余部分一样（见 [NOTICE.md](../NOTICE.md) 第二节）。你可以读它、照它自己编一份来用；再分发或者商用，请先来 Issues 问我。被改的文件见补丁里每一段开头的文件名。
