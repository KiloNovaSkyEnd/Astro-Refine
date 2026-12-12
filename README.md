# Astro Refine

Astro Refine 是 Windows x64 天文图像处理软件，提供 FITS/XISF/TIFF 预览、屏幕拉伸、撤销与重做，并支持细节恢复、降噪和星点分离。下载包包含 Windows 工作台、推理引擎和 PixInsight 原生模块。三项 AI 处理需要另行安装兼容的 ONNX 模型。

## Windows

从 [Releases](https://github.com/KiloNovaSkyEnd/Astro-Refine/releases) 下载 `Astro-Refine-Windows-x64.zip`。完整解压到可写目录，运行根目录的 `Start-Astro-Refine.cmd`，或直接打开 `dist/AstroRestoreModels/AstroRestore.exe`。移动时保留整个目录。桌面版无需安装 PixInsight、Python 或 .NET SDK。

可以直接打开图片并使用预览和屏幕拉伸。已安装 [GraXpert](https://github.com/Steffenhir/GraXpert/releases) 的用户可在附加选项里选择其 EXE，使用 AI 背景提取。

若已另行取得兼容权重，将对应文件放入 `dist/AstroRestoreModels/_internal/models/`。桌面、PixInsight 和 Siril 共用此目录。

| 功能 | 文件名 |
| --- | --- |
| Detail Restoration | `detail-restoration.onnx` |
| Noise Reduction | `noise-reduction.onnx` |
| Star Separation | `star-separation.onnx` |

权重必须采用引擎所支持的图结构和输入输出格式。更改任意 ONNX 文件的文件名无法使其兼容。

## PixInsight 1.9.5 Windows x64

1. 从完整安装包根目录运行以下命令。若 PixInsight 装在其他位置，传入 `-PixInsightRoot 'D:/Apps/PixInsight'`。

   ```powershell
   powershell -NoProfile -File .\pixinsight\PrepareNativeModule.ps1
   ```

2. 在打开的 PixInsight 对话框里选择或创建你自己的本机签名密钥，并签署模块。
3. 在 **Edit → Local Signing Identity** 导入同一个密钥并启用持久化。
4. 在 **Process → Modules → Install Modules** 搜索解压目录下的 `dist/PixInsight`，安装 `AstroRestoreModels`。三个处理功能位于 **Process → AstroRefine**。

此版本通过 GitHub 下载后在本机安装。**Resources → Updates → Manage Repositories** 的公开分发需要 PixInsight 认证开发者签名的更新目录和模块。PixInsight 模块目前是预览版，已在 1.9.5 build 1706 的旧构建验证图像输出，曾在脚本批量调用时记录宿主内存访问异常，稳定性仍待复测。请保留原图。

## Siril

运行 `powershell -NoProfile -File .\siril\Install.ps1`，然后在 Siril 1.4.4 的 **Scripts → Python Scripts** 中打开相应入口。脚本和引擎共用同一套模型。

## 源码

工作台在 `workbench/`，宿主集成在 `pixinsight/` 和 `siril/`。查看 [构建说明](workbench/README.md)。本项目的源码可从 Releases 单独下载。发布包内的第三方组件许可见 `notices/`。
