# 奶龙桌宠 v2.0.0 · Desktop Pet

奶龙桌宠是 Windows 桌面应用，可把通知拆成待办，提醒截止时间，并导出 Word 清单。

**[下载 v2.0.0 Windows x64 安装包](https://github.com/mazhaozhe/nailong-deskpet/releases/download/v2.0.0/Nailong-Deskpet-Setup-2.0.0-x64.exe)** · [更新内容与文件校验](docs/release-notes-v2.0.0.md) · [历史版本](docs/RELEASE.md#历史版本)

---

## 一、它能做什么

| 能力 | 说明 |
|---|---|
| **通知拆清单** | 粘贴文字或选择 PDF、DOCX、TXT、PNG、JPG、JPEG 文件。逐页读取 PDF，提取 Word 段落和表格，并在本机识别截图、照片和文档内嵌图片的中英文。清单标注来源，确认后写入待办 |
| **待办与补报** | 重新打开时提示未完成和逾期事项，到期发系统通知，清单可导出为 Word |
| **随便聊聊** | 普通聊天保留最近 6 轮上下文，最多 1,200 字。离线时可以查询待办数量、追问第几件，或聊聊心情 |
| **Agent 模式**（可选，默认关） | 可联网查询、处理文件和生成文档。执行命令、写入或修改文件、打开网页需弹窗审批，60 秒未响应默认拒绝 |
| **桌宠形态** | 待机时偶尔喝奶茶。左右拖动时跟着方向跑，上拖抬头悬起，下拖屈膝，松手落地。支持 Windows 原生拖动、单击或托盘打开清单、关窗驻留和到点通知。 |
| **相识与亲密度** | 相识天数按北京时间更新，聊天和待办影响亲密度，达到档位可解锁互动 |

---

## 二、快速开始（Windows / PowerShell）

### 安装使用

从 [v2.0.0 发布页](https://github.com/mazhaozhe/nailong-deskpet/releases/tag/v2.0.0) 下载 `Nailong-Deskpet-Setup-2.0.0-x64.exe`，双击运行。升级前请先从系统托盘退出旧版。安装包内置 Python 和本地 OCR 模型，可直接离线使用。安装包未签名，建议先[核对 SHA-256](docs/release-notes-v2.0.0.md#安装包校验)。

### 从源码运行

安装 Python 和 Node.js（含 npm）后，在仓库根目录打开 PowerShell，首次运行以下命令。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci --prefix apps/deskpet/desktop
.\启动.bat
```

以后双击根目录的 `启动.bat` 即可。它会检查 Python 虚拟环境，缺少 Electron 时自动安装桌面端依赖。启动后点击桌面角落的奶龙或托盘图标打开清单。后端只监听本机回环地址。

## 三、从通知到待办

在通知页粘贴文字、拖入文件或点击「选择文件」，再点「拆成清单」。每次支持一个文件，最大 50 MB。PDF 按页读取，Word 保留段落和表格出处。截图、照片和内嵌图片通过 [RapidOCR](https://rapidai.github.io/RapidOCRDocs/v3.9.2/install_usage/rapidocr/install/) 在本机识别。

可以粘贴下面这段通知试用。

> 通知日期 2027 年 1 月 4 日。请在明天上午九点前上传回执，19:30 前缴费。如果预警升级，请在周五 16:00 前通知各组。

清单会列出 1 月 5 日 09:00 前上传回执、19:30 前缴费。第三项保留“如果预警升级”的条件，时间显示为备注，供你核对。确认前可以编辑、删除事项或调整时间，确认后才写入待办。

Word 表格可把「事项」「负责人」「截止时间」放在不同列。多项共用一个纵向合并的截止时间时，每项都会带上该时间。独立成段的截止时间或更正说明请紧跟对应事项，空段、标题和表格会中断关联。

### 模型与 Agent 设置

| 模型开关 | 普通聊天与通知拆解 |
|---|---|
| 关 | 使用本地规则，适合离线使用 |
| 自动（默认） | 配置 Key 后启用模型，缺少 Key 时使用本地规则 |
| 开 | 优先尝试模型，缺少 Key 或调用失败时提供降级原因和本地结果 |

在「设置」中配置、检查或删除自己的 DeepSeek API Key。桌面主进程使用 `safeStorage` 在本机加密保存 Key。使用云端模型时，相关聊天上下文或提取出的通知文字会发送给模型服务。将鼠标停在聊天气泡的「本地回复」上可查看降级原因。

Agent 是独立开关，默认关闭。聊天页与通知页共用这个开关。Agent 聊天可使用工具，开启后即使普通模型开关为「关」也可使用已配置的 Key。Agent 文档复核沿用模型开关，结合正文、图片文字和本地规则核对事项、收件人及时间。

## 四、目录地图

```text
apps/
  deskpet/
    desktop/          Electron 主进程、透明置顶窗、托盘与系统通知、Key/审批对话框
      renderer/       页面、闲聊与决策链、序列帧播放、动作调度与意图层
      assets/nailong/ 74 张基础 PNG、manifest.json、clips/ 三档图集和 ASSET-LICENSE.md
      vendor/petex/   Windows 原生拖拽的参考实现（Apache-2.0）
    backend/          FastAPI、SQLite/WAL、待办与成长、跨会话补报、导出 docx
                      LlmGateway、能力注册表、规则兜底、完整 Agent 运行时
  agent/              桌宠内嵌 Agent 的工具与运行时实现（按需加载）
infrastructure/       模型供应商、缓存、检索与公共日志
config/               模型目录与配置
scripts/              辅助脚本
tests/                按 backend / desktop / agent / infrastructure 分组
docs/                 交接、发布与验收说明
```

依赖方向：`apps/` 可以使用 `infrastructure/` 与 `config/`，反过来不得导入 `apps/`；由 `tests/infrastructure/test_boundaries.py` 检查。

## 五、测试与性能复测

在仓库根目录运行。Windows 集成测试需要允许本机回环连接。

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
npm.cmd test --prefix apps/deskpet/desktop
& .\.venv\Scripts\python.exe -m scripts.benchmark_notice --repeats 5 --verify
& .\.venv\Scripts\python.exe -m scripts.benchmark_deskpet_paths
```

通知基准使用临时数据库和本地规则，自动生成 121 页混合 PDF、300 行 Word 表格及 1,200 条粘贴任务。它会核对末页扫描件、重复来源、截止时间和并发上传结果。比较性能时建议在同一台电脑上单独运行，查看首次耗时和后续运行中位数。

第二个脚本测量 5,000 条记录下的聊天记忆读取，以及 300 条模拟模型输出的原文核对耗时。云端模型的实际响应质量需要单独评测。

### 完整验收与桌面自检

```powershell
& .\.venv\Scripts\python.exe docs\验收集\verify.py --level full --root .
Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
$env:NAIWA_SMOKE_TEST = '1'
try {
    npm.cmd start --prefix apps/deskpet/desktop
} finally {
    Remove-Item Env:NAIWA_SMOKE_TEST -ErrorAction SilentlyContinue
}
```

## 六、素材与第三方许可

**奶龙图像与动作表**：来源 [zhangkk833-byte/dsh-nailong-pet](https://github.com/zhangkk833-byte/dsh-nailong-pet)；上游图像来源 [Maple498/nai-wa-codex-pet](https://github.com/Maple498/nai-wa-codex-pet)（Codex Pet v2）。图像许可证 [Creative Commons Attribution 4.0 International（CC BY 4.0）](https://creativecommons.org/licenses/by/4.0/)。

基础图集保留 74 张 RGBA PNG 和 13 组动作，`manifest.json` 中的 83 是帧引用次数。另参考原图绘制 18 组三档互动，共 216 帧，位于 `apps/deskpet/desktop/assets/nailong/clips/`。播放时按当前亲密度选择低于 90、90 至不足 100、满 100 三种表现。六个互动的解锁条件和计分不变。上游不保证「奶龙」原型的形象权、商标权或其他第三方权利，本项目不宣称该形象为原创。完整授权说明见 `apps/deskpet/desktop/assets/nailong/ASSET-LICENSE.md`。

另有独立的喝奶茶待机图集 `clips/milk-tea.png`，8 帧共 2.9 秒，所有亲密度均可播放。跑步仅在横向拖动时触发，不会自行移动窗口。

**Windows 原生拖拽参考实现**：`apps/deskpet/desktop/vendor/petex/` 取自 [d4x1/petex](https://github.com/d4x1/petex)（commit `43981e2`），许可证 **Apache License 2.0**，随附 `LICENSE` 与 `SOURCE.md`。上游源文件保留，本项目接入了原生窗口位移采样和分方向动画。

---

## License

本项目代码：MIT © 2026 马肇哲。第三方素材与代码各自按其上述许可证授权。
