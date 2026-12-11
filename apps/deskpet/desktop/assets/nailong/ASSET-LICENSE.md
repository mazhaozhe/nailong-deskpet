# 图像资产授权与署名 · Asset License & Attribution

## 上游来源

本项目的全部图像资产派生自：

- **项目**：`Maple498/nai-wa-codex-pet`
- **文件**：`spritesheet.webp`（1536×2288，8 列 × 11 行，Codex Pet v2 图集格式）
- **授权**：**Creative Commons Attribution 4.0 International（CC BY 4.0）**
- **sha256**：`f1960d06f031f11dbe2037548fa0b18a41b5f0666e7812a4bf73c515be6b1c17`

上游原图见 [Maple498/nai-wa-codex-pet](https://github.com/Maple498/nai-wa-codex-pet)。基础单帧和动作表取自 [zhangkk833-byte/dsh-nailong-pet](https://github.com/zhangkk833-byte/dsh-nailong-pet)。

## 基础帧的上游处理

上游图集「原样使用」，只做了**切分与打包**：

- 按 8×11 网格切出 74 张单帧 PNG（`assets/frames/`）；
- 每行在 **x 方向统一裁切**（保证走路循环不会左右抖动）；
- 每帧在 **y 方向单独裁切**，并让内容底线对齐到虚拟单格的地面线（y=203），
  使蜷缩/躺卧类姿势与站立姿势踩在同一条地板上；
- 编写 `assets/manifest.json` 描述帧序、帧率、循环方式、朝向与移动速度。

## 本项目新增的动作

本项目保留上述基础帧，另以其为参考，通过 ImageGen 辅助绘制表情、手势、姿势与道具，重新编排节奏。新增的 `clips/*.webp` 共 18 张无损图集，每张四列、三行，每格 192 × 208。行从上到下依次用于亲密度低于 90、达到 90 但未满 100、达到 100。新增动作由本项目制作，上游作者未参与。

`clips/milk-tea.png` 为独立待机动作，参考基础帧 r00_c00、r07_c03、r08_c02、r00_c01，通过 ImageGen 辅助绘制。四列两行共八帧，每格 192 × 208，按行连续播放，不分亲密度。拖动时使用基础跑步帧，朝右时水平镜像。上下拖动分别使用抬头和屈膝姿势重新编排。

## 建议署名

```text
桌面宠物素材来源于 Maple498/nai-wa-codex-pet，采用 CC BY 4.0 授权；
基础切帧来自 zhangkk833-byte/dsh-nailong-pet。本项目另绘三档互动动作并编排动画。
```

协议原文：<https://creativecommons.org/licenses/by/4.0/>
中文摘要：<https://creativecommons.org/licenses/by/4.0/deed.zh-hans>

## 原型形象声明

"奶龙 / 奶蛙"的网络流行形象原型，不属于上游项目或本项目所能确认或授予的权利范围。
CC BY 4.0 仅覆盖上游维护者实际创作的像素绘制与图集制作，
不保证覆盖形象权、商标权、人格权或其他第三方权利。
使用者应根据自己的发布地区与用途自行判断。

## 本项目代码

`main.js`、`preload.js`、`src/`、`tools/` 下的代码：MIT。
