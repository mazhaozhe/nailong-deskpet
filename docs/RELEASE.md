# 发布说明 · 奶龙桌宠 v2.0.0

## 已发布的 Windows 安装包

**[下载 v2.0.0 Windows x64 安装包](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v2.0.0/Nailong-Deskpet-Setup-2.0.0-x64.exe)** · [GitHub 发布页](https://github.com/mazhaozhe/nailong-deskpet/releases/tag/v2.0.0) · [更新内容与校验步骤](release-notes-v2.0.0.md)

升级前请从系统托盘退出旧版。安装包内置 Python 和本地 OCR 模型，业务数据保存在 `%APPDATA%\nailong-deskpet-client\deskpet\`，卸载默认保留。

- 文件大小为 241,339,119 字节（约 230.2 MiB）。
- SHA-256 为 `ec0d2fe3dd2ad4161c6dbf734d11aec30f8f3c3548a0fde24160bfa4a7b8ac78`。
- 安装包未签名，Windows 可能显示信誉提示。请核对下载来源和文件哈希。

## 当前源码

通知页支持拖入或选择 PDF、DOCX、TXT、PNG、JPG 和 JPEG。图片文字由本地 OCR 识别。Agent 文档模式结合正文和图片文字提取待办并标注出处，待办分别显示截止时间或日期安排。

在仓库根目录准备好依赖后运行：

```powershell
npm run dist --prefix apps/deskpet/desktop
```

Windows x64 安装包默认生成在 `apps/deskpet/desktop/dist/Nailong-Deskpet-Setup-2.0.0-x64.exe`。构建会检查包内 PDFium、ONNX Runtime 和本地 OCR 模型。源码启动、测试与验收命令见 [README](../README.md)。

## 历史版本

下载 [v1.2.0 Windows x64 安装包](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v1.2.0/Nailong-Deskpet-Setup-1.2.0-x64.exe)，双击安装，可覆盖安装旧版本。更新内容见 [v1.2.0 发布说明](release-notes-v1.2.0.md)。

- 安装包大小为 225,723,454 字节（约 215 MiB），SHA256 为 `a36c5ddbae1cc1c2b56e62ad72e878d0771b9882faf2ae540fb80dc429853970`。
- 安装包未签名。下载或运行时可能出现 Windows 信誉提示，请先核对下载来源和哈希。
- 业务数据写在 `%APPDATA%\nailong-deskpet-client\deskpet\`，卸载默认保留。

[v1.1.0 本地 OCR 版 Windows x64 安装包](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v1.1.0/Nailong-Deskpet-Setup-1.0.0-OCR-x64.exe) 包含 Python、OCR 引擎和识别模型，规则模式可离线使用。此 Release 沿用原安装包，安装器内部版本显示为 `1.0.0`。

- 安装包大小为 225,718,581 字节（约 215 MiB），SHA256 为 `4dc9e0e24af16dfcf812f5c11aa06e9e4433c6d3138da04b655f04d934da5efc`。
- 安装包未签名。下载或运行时可能出现 Windows 信誉提示，请先核对下载来源和哈希。
- 业务数据写在 `%APPDATA%\nailong-deskpet-client\deskpet\`，卸载默认保留。
- 初版安装包 [v1.0.0 `Setup.1.0.0.exe`](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v1.0.0/Setup.1.0.0.exe) 约 142 MiB，SHA256 为 `70f7281451b884a5b559cb555fed24bc25538108506ee792865e5c36f7896c2b`。

## 奶龙图像素材与授权

- 素材与动作表来源：[zhangkk833-byte/dsh-nailong-pet](https://github.com/zhangkk833-byte/dsh-nailong-pet)。
- 上游图像来源：[Maple498/nai-wa-codex-pet](https://github.com/Maple498/nai-wa-codex-pet)（Codex Pet v2）。
- 图像许可证：[Creative Commons Attribution 4.0 International（CC BY 4.0）](https://creativecommons.org/licenses/by/4.0/)。
- 随包授权文件：`apps/deskpet/desktop/assets/nailong/ASSET-LICENSE.md`。

项目保留 74 张基础 PNG 和 13 组原有动作。当前源码另依据原图绘制 18 组三档互动（216 帧）和独立的喝奶茶待机动作（8 帧），随 `assets/nailong/clips/` 打包。既有发布包的内容以各自版本为准。「奶龙」原型的形象权、商标权或其他第三方权利不在上游授权保证范围内，本项目不宣称该形象为原创。相同署名同时放在根目录 `README.md` 与应用内「关于」。

## 第三方代码授权

`apps/deskpet/desktop/vendor/petex/`：Windows 原生拖拽参考实现，取自 [d4x1/petex](https://github.com/d4x1/petex)（commit `43981e2`），许可证 **Apache License 2.0**。随包保留 `LICENSE` 与 `SOURCE.md`；上游源文件原样保留，本项目只改造了页面侧的指针生命周期与动画接入。

本项目自身代码为 MIT（见根目录 `LICENSE`）；第三方素材与代码各自按其许可证授权。
