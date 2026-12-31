# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**面向 Counter-Strike 2（Source 2 / AnimGraph2 / ModelDoc36）的二次元 `.pmx` 角色模型原生导入技术规范手册与 Blender 4.2 LTS 通用自动化工具链。**

> **自带模型（BYOM）· 零附带游戏资产**：本仓库仅包含源码可用自动化脚本、配置模板、单元测试与技术文档，不附带任何 Valve 二进制程序、CS2 解包数据或第三方版权角色模型与贴图。骨架基准数据在第一步由你从自己本机安装的 CS2 中实时提取。

---

## 它能帮你做什么？

把二次元 `.pmx` 模型直接导入现代 CS2（Source 2 · `AnimGraph2` · `ModelDoc36` · 94 骨 `worldmodel.vnmskel`）时，如果只做常规 FBX 转换，几乎一定会遇到一整串顽疾：高帽角色被压成矮冬瓜、180° 检视手腕拧成糖纸麻花、戴 CS2 官方手套漏出粗壮男臂或悬空断手、62° 宽蹲出现 `> <` 沙漏掐腰、薄纱变成硬锯齿或第一人称低头腿变透明。

**CS2 PMX Character Pipeline** 把一整套实战验证过的工程经验沉淀成**12 章技术手册 + 配置驱动的自动化流水线**，帮你把任意自有 `.pmx` 模型端到端转换为通过二进制核验的 Source 2 角色资产：

1. **94/94 原生全骨骼精确绑定**：按解剖 `頭` 骨骼高度（`67.80 in`）标定身高不受高帽影响，坚持肩膀零平移铁律，肘腕落点误差 `< 0.003 in`，完整保留 `wpnPivot`、38 根手指骨与 8 组 Valve `AnimConstraintTiltTwist` 约束。
2. **无缝兼容官方 9 款手套**：自动切分原生 4 档 `first_or_third_person` BodyGroup，通过 `bmesh.utils.edge_split` 在 3P/1P 腕部精确切口衔接手套，并用 12 份透明 `bare_arm_*.vmat` 隐藏原版粗壮男臂（零修改官方 `glove_*.vmdl_c`）。
3. **极限动作防形变**：分段纯线性下肢同轴对齐 + 枢轴平切外髋宽平滑蒙皮（兼顾 Loadout 20° 前跨步圆润与 62° 宽蹲无掐腰）+ `arm_lower_TWIST / TWIST1` 前臂扭转分摊（180° 检视零拧曲）。
4. **5 档 PBR 材质与原生柔体物理**：同签名材质无损合并降低 35%–45% Draw Calls，严格区分 `csgo_character.vfx` 与 `csgo_complex.vfx`（Alpha-Test / Translucent），支持 UE4 打包法线/金属度解码，并可选启用原生 Source 2 `FeModel` / `JiggleBone` 长发或尾饰物理（配套 5 根 `ClothShapeCapsule` 身体防穿模胶囊）。
5. **离线五维视觉 QA + 二进制终检 + 分层 VPK 打包**：编译前自动绑定真实贴图批量渲染 5 组高负荷姿态（含第一人称低头看腿），编译后用 `resourceinfo.exe` 全项核验并按客户端/服务端分层打包 VPK v2（服务端挂载体积直降 80%–88%）。

---

## 适合谁用？

- **CS2 社区服 / 创意工坊技术开发者**：需要一套可复用、参数化、幂等重跑的 PMX → Source 2 角色自动化转换管线。
- **Source 2 / ModelDoc36 技术美术**：需要一份覆盖坐标系换算、94 骨骨架、TiltTwist 约束、手套袖口实测尺寸、Shader 选型与 `FeModel` 柔体参数的工程参考手册。

---

## 环境要求

- **Windows 10 / 11 (x64)**
- **Blender 4.2 LTS** 并安装 **`mmd_tools`** 插件（同时兼容传统插件路径与 Blender 4.2 Extensions `bl_ext.*.mmd_tools`）
- **Python 3.10+**（纯 Python 工具零第三方 `pip` 依赖）
- 本地已安装的 **Counter-Strike 2**（提供 `pak01_dir.vpk`、`resourceinfo.exe` 与 `resourcecompiler.exe`）

---

## 5 步快速上手

以下所有命令均在**仓库根目录**执行。注意：JSON 配置文件（如 `configs/my_character.json`）中的相对路径是以**配置文件所在目录**为基准解析的（因此 `configs/character.example.json` 内采用 `../work/...`）。

### 第一步：从本地 CS2 提取 94 骨参考数据（仅需运行一次）

从你本机 CS2 的 `pak01_dir.vpk` 中读取官方参考角色 `ctm_sas` 的 94 根骨骼、17 个挂点、19 个 Hitbox、15 块布娃娃刚体与 14 个关节：

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### 第二步：准备你的角色配置

复制示例配置并将 `"pmx"` 指向你的 `.pmx` 模型文件：

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

按需在 `configs/my_character.json` 中调整 `id`、`team`、`pmx` 以及逐模参数（如 `drop_materials`、`alpha_test_materials`、`translucent_materials`、`leg_rig.crotch_z`、`jiggle` 等）。

### 第三步：运行 4 阶段 Blender 自动化构建流水线

```powershell
# 3.1 核心转换：姿态拟合、94 骨蒙皮、4 档 BodyGroup FBX、5 档 PBR .vmat/.tga、.vmdl
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 3P/1P 手腕袖口 bmesh edge_split 精确切口衔接
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 纯线性下肢同轴对齐、枢轴平切外髋蒙皮与 180° 前臂 TiltTwist 权重分摊
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4（可选）添加原生 Source 2 FeModel 长发/尾饰 JiggleBone 与 5 根防穿模胶囊
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> 提示：以上所有 Blender 脚本均支持 `--only <id1,id2>`，方便针对单个角色快速迭代。

### 第四步：编译前运行离线 5 姿态视觉 QA

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

对照 [docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md) 检查 `./work/qa_renders/<id>/` 下的 5 张带贴图高负荷渲染图：
- `01_loadout_stride.png`（20° 跨步站姿 + 上臂 TiltTwist 反旋）
- `02_wide_squat_62.png`（62° 宽开腿深蹲）
- `03_wrist_inspect_180.png`（180° 轴向检视翻腕）
- `04_backlit_profile.png`（侧逆光腿型轮廓 + 50° 水平转头）
- `05_firstperson_lookdown.png`（第一人称眼高俯视看腿）

### 第五步：Source 2 编译、二进制终检与分层 VPK 打包

使用 CS2 自带 `resourcecompiler.exe` 将 `./work/content/csgo_custom` 编译到 `./work/game/csgo_custom`，随后执行自动核验与打包：

```powershell
# 核验 94 根核心骨、8 组 TiltTwist、4 档 BodyGroup、373 kg 布娃娃、FeModel 与零孤儿 .vtex_c
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# 客户端/服务端分层打包 VPK v2（内置 CRC32 + 三重 MD5 校验）
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## 流水线总览

```mermaid
flowchart LR
    Ref["本机 CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 骨 · 19 Hitbox · 15 刚体)"]
    PMX["自有 PMX 模型\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 档 BodyGroup FBX\n+ .vmdl + 5 档 PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["精确 edge_split\n3P/1P 手套袖口"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["线性腿 · 枢轴平切外髋\n前臂 TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py (可选)"| Phys["原生 FeModel\n长发/饰品 + 5 胶囊"]
    Phys -->|"6. qa_four_pose_render.py"| QA["5 姿态带贴图\n离线视觉 QA"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk (双端)\ncustom_textures.vpk (仅客户端)"]
```

---

## 目录结构

| 路径 | 说明 |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | 12 章完整技术规范手册（坐标系、94 骨映射、手套袖口、纯线性腿与外髋蒙皮、Shader、柔体与 QA） |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | 离线视觉验收红线与排障速查表 |
| `configs/character.example.json` | 完整字段的角色配置模板 |
| `tools/extract_cs2_skeleton_ref.py` | 从本机 CS2 提取 94 骨骨架、挂点、Hitbox 与布娃娃基准 JSON |
| `tools/bone_classifier.py` | 日/中/英/VRM/UE4 多语言骨骼分类器与纯线性下肢对齐公式 |
| `tools/build_cs2_character.py` | 核心 Blender 4.2 PMX → ModelDoc36 转换器（绑定、BodyGroup、5 档 PBR、UE4 法线解码、男臂隐藏） |
| `tools/refine_wrist_cuffs.py` | 3P/1P `bmesh.utils.edge_split` 精确手腕袖口衔接器（保留 `jiggle_*` 骨骼） |
| `tools/refine_hip_and_wrist_weights.py` | 幂等纯线性下肢对齐、枢轴平切外髋蒙皮与 180° 前臂 `TiltTwist` 权重分摊 |
| `tools/add_hair_accessory_jiggle.py` | Source 2 原生 `FeModel` / `JiggleBone` 柔体与 5 根 `ClothShapeCapsule` 碰撞体 |
| `tools/qa_four_pose_render.py` | 自动加载 `.vmat` 贴图与默认手部的 5 姿态 EEVEE Next 视觉 QA 渲染器 |
| `tools/verify_vmdl.py` | 编译后 `.vmdl_c` 自动化二进制核验器与孤儿 `.vtex_c` 扫描器 |
| `tools/vpk_pack.py` | 确定性单文件 VPK v2 打包/校验器（支持客户端/服务端分层） |
| `tests/test_pure_python_tools.py` | 零 Blender 依赖的纯 Python 单元测试 |

---

## 运行单元测试

无需启动 Blender 或 CS2，即可离线验证所有纯 Python 模块：

```powershell
python -B tests/test_pure_python_tools.py
```

---

## 许可协议

本项目采用 [MIT + No Capture License (MITNC-1.1)](./LICENSE) 协议发布（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`，Source-Available 源码可用协议；上游文本见 [the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)）。

除协议第 2 条定义的受排除主体（Excluded Party）外，其余所有个人、团队与商业机构均享有完整 MIT 同等权限（免费使用、复制、修改、分发与商用）。
