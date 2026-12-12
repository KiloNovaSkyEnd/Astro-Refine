# AstroRestore Windows 工作台

打开 `dist/AstroRestoreModels/AstroRestore.exe`，可拖入 FITS、XISF 或 TIFF。在右侧选择 Detail Restoration、Noise Reduction 或 Star Separation。应用处理后，结果和 STARS 星图会加入图像下拉框。用 **Save As** 导出选中的图像。

在 **Process** 选择 **GraXpert AI Background Extraction** 可去除背景梯度。面板提供减法、除法、平滑度、AI 模型、GPU 和独立背景图选项。工作台调用已安装的 GraXpert。若未自动检测到，请在 **Additional Options** 中选择 `GraXpert.exe`。可从 GraXpert 官方项目取得程序。[官方 CLI 说明](https://github.com/Steffenhir/GraXpert#command-line-usage)

XISF 在工作目录内暂存为浮点 TIFF 交给 GraXpert，校正图和背景图再恢复为带原始元数据的 XISF。其他输入由 GraXpert 直接读取，并生成浮点 FITS。

**Undo**（Ctrl+Z）和 **Redo**（Ctrl+Y）适用于图像处理历史。可以直接在当前结果上继续处理。撤回后应用新处理时，从当前位置创建新的后续步骤。背景图和星图与生成它们的步骤一起保留，能从图像下拉框选择并单独导出。

滚轮围绕鼠标缩放，左键拖动平移。**Fit** 适配工作区，**1:1** 恢复原尺寸。**Original** 显示原始样本，适用于已经拉伸的图。**Linked STF** 使用亮度曲线统一增益，**Neutral STF** 另用各通道的背景估计抵消偏色。背景滑块只影响屏幕。FITS 的 Bayer 排列可以由图像头读取，也可以手动选择 RGGB、BGGR、GRBG、GBRG。拜耳马赛克可预览，应用模型前需要转换为已去马赛克的 RGB。

工作台使用 C#、.NET 8 和 WPF，发布包包含 Windows x64 运行时。图像读写和推理由同目录的 `AstroRestoreModels.exe` 处理。Automatic 默认优先选择专用显存最多的 GPU，也可运行 **Find Fastest** 实测。工作台保持一个模型会话，在切换模型或设备时释放旧会话。预览操作不进入模型输入和导出图像。

## 从源码构建

在安装 .NET 8 SDK 的 Windows x64 系统上，从项目根目录运行：

```powershell
dotnet publish workbench/AstroRestore.csproj -c Release -r win-x64 --self-contained true -o .build/workbench-ui
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt onnxruntime-directml==1.23.0
& ./.venv/Scripts/python.exe -m PyInstaller --workpath .build/desktop-package --distpath .build/workbench-engine AstroRestoreModels.spec
```

将 .NET 发布目录与引擎包的 `AstroRestoreModels.exe`、`_internal` 放入同一目录。使用 .NET 发布的 `AstroRestore.exe` 启动工作台。运行模型前，将可合法使用的兼容标准 ONNX 文件放入 `_internal/models`。

源码包包括工作台、引擎和宿主入口。模型权重需由使用者另行取得相应授权。PixInsight 与 Siril 安装参见根目录的 README。
