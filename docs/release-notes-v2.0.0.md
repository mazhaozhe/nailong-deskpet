# 奶龙桌宠 v2.0.0 · Windows x64

[下载安装包](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v2.0.0/Nailong-Deskpet-Setup-2.0.0-x64.exe) · [GitHub 发布页](https://github.com/mazhaozhe/nailong-deskpet/releases/tag/v2.0.0) · [与 v1.2.0 的代码差异](https://github.com/mazhaozhe/nailong-deskpet/compare/v1.2.0...v2.0.0)

## 更新内容

- **通知拆解**　改进粘贴文本、PDF、Word、截图和文档内嵌图片的处理，优化跨段落的任务归属、截止时间与改期识别。加入待办前可以按出处核对事项和时间。
- **待办确认**　发现相同待办或截止时间变更时，先询问是否另建，保留原有记录。
- **聊天和 Agent**　改进多轮对话中的追问和改口理解，调整模型用量与费用统计。
- **桌宠互动**　增加喝奶茶等动作，改进拖拽、松手和清单交互。

## 安装与升级

升级前请先从系统托盘退出旧版，再运行 `Nailong-Deskpet-Setup-2.0.0-x64.exe`。安装包内置 Python 和本地 OCR 模型。需要完全离线使用时，将模型设为「关」并关闭 Agent。使用云端模型时，在应用设置中配置自己的 API Key。

## 安装包校验

本版未签名，Windows 可能显示信誉提示。请确认文件来自上方 GitHub 发布页。在下载目录打开 PowerShell，运行以下命令。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\Nailong-Deskpet-Setup-2.0.0-x64.exe
```

- 文件大小为 241,339,119 字节（约 230.2 MiB）。
- SHA-256 为 `ec0d2fe3dd2ad4161c6dbf734d11aec30f8f3c3548a0fde24160bfa4a7b8ac78`。

如果哈希不一致，请勿运行该文件。

## 验证范围

发布前已核对安装包内 12,954 个文件，桌面自动化测试 79 项通过。从安装包提取的程序通过隔离自检，覆盖启动、确认待办、导出、托盘重开和后端重启。此次自检没有调用云端模型，也没有在日常环境中执行覆盖安装。
