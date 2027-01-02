# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**把 `.pmx` 二次元角色原生导入《反恐精英 2》的一份工程手册，以及一整套 Blender 4.2 LTS 自动化工具链——面向 Source 2、AnimGraph2 与 ModelDoc36。**

> **模型自备，不含任何游戏资产。** 本仓库只有自动化脚本、配置模板、单元测试和技术文档：没有 Valve 的二进制文件，没有从 CS2 中提取的资源，也没有任何第三方模型或贴图。骨骼参考数据会在第一步中，从你本机安装的 CS2 里提取。

---

## 为什么需要它

用普通的 FBX 转换，`.pmx` 模型能进 CS2；但要让它*站得住*，是另一回事。Source 2 的角色体系——`AnimGraph2`、`ModelDoc36` 与 94 骨的 `worldmodel.vnmskel`——会把每一处偷懒都暴露出来：

- 一顶高帽子，能让整个人缩水一圈；
- 180° 检视刀具时，手腕拧成糖纸；
- 官方手套要么穿模，要么露出一截粗壮的男性小臂；
- 深蹲时，胯部被挤出沙漏形的折痕；
- 半透明材质让第一人称下的双腿凭空消失。

这条流水线负责把一个原始 `.pmx` 文件一路带到编译完成、检验通过、打包成 VPK 的 Source 2 资源，并沿途逐一解决上面这些问题：

1. **严丝合缝的 94/94 骨骼。** 身高按解剖学上的 `head` 骨（`67.80 in`）对齐，而不是看包围盒，帽子和头发不再让身体缩水。肩部保持锁定，腋下不会撕裂；肘与腕的落点误差小于 `0.003 in`；94 根骨骼一根不少，包括 `wpnPivot`、38 根手指骨和 8 组 `AnimConstraintTiltTwist` 约束。
2. **与官方手套和平共处。** 网格拆分为 4 个原生 `first_or_third_person` BodyGroup，沿 CS2 前臂轴线用 `bmesh.utils.edge_split` 精确切出袖口，再用不可见的 `bare_arm_*.vmat` 覆盖隐藏原版手臂——全程不改动 Valve 的 `glove_*.vmdl_c`。
3. **经得起极限姿态的形变。** 双腿用恒定斜率的线性变换同轴对齐，胯部在枢轴层级平切蒙皮，前臂的扭转由 Valve 的 `arm_lower_TWIST` / `TWIST1` 两根骨骼分摊。20° 的 Loadout 跨步、62° 的宽距深蹲、完整 180° 的武器检视，都不会走形。
4. **真正属于 Source 2 的材质与物理。** 相同材质槽无损合并为 5 档 PBR，并分别路由到正确的着色器（`csgo_character.vfx` 或 `csgo_complex.vfx`），可选解码 UE4 打包的法线 / 金属度贴图。长发、尾巴和飘带还可以选配原生的 `FeModel` / `JiggleBone` 软体物理，由 5 根贴合人体的 `ClothShapeCapsule` 碰撞体防止穿模。
5. **编译前看一眼，编译后再验一遍。** 编译之前，先在 Blender 里渲染 5 个带贴图的高难度姿态（包括第一人称低头）。编译之后，用 `resourceinfo.exe` 检验 `.vmdl_c` 二进制，并把输出拆成「客户端 + 服务端」核心包与「仅客户端」贴图包，服务端体积因此减少 80%–88%。

---

## 适合谁用

- **CS2 社区服务器主与创意工坊作者**：想用一套可重复、由配置驱动的流程，把自己的 `.pmx` 模型带进 Source 2，而不是每改一次就手动修一遍绑定。
- **Source 2 / ModelDoc36 技术美术**：想找一份有文档、经过验证的工程细节，涵盖 AnimGraph2 骨架、TiltTwist 约束、手套袖口尺寸、着色器规则与 `FeModel` 物理配置。

---

## 环境要求

- **Windows 10 / 11（x64）**
- **Blender 4.2 LTS**，并安装 **`mmd_tools`** 插件（传统插件或 Blender 4.2 扩展 `bl_ext.*.mmd_tools` 均可）
- **Python 3.10+**——纯 Python 工具只用标准库，无需 `pip install` 任何东西
- 本机安装的 **《反恐精英 2》**，用于读取 `pak01_dir.vpk`，以及调用 `resourceinfo.exe` 与 `resourcecompiler.exe`

---

## 五步上手

所有命令都在**仓库根目录**下运行。配置文件里的相对路径以该文件所在目录为基准——所以 `configs/character.example.json` 里写的是 `../work/...`。

### 第一步 · 提取 CS2 骨骼参考（仅需一次）

直接从你安装的 CS2 中读取官方 `ctm_sas` 的骨骼、挂点、命中盒与布娃娃物理：

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### 第二步 · 描述你的角色

复制模板，把 `"pmx"` 指向你的模型：

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

然后编辑 `configs/my_character.json`：`id`、`team`、`pmx`，以及按需填写的 `drop_materials`、`alpha_test_materials`、`translucent_materials`、`leg_rig.crotch_z`、`jiggle` 等字段。

### 第三步 · 运行 Blender 流水线

```powershell
# 3.1 核心转换：姿态拟合、94 骨蒙皮、4 个 BodyGroup FBX、5 档 PBR .vmat/.tga、.vmdl
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 用 bmesh edge_split 精确衔接手腕与手套袖口（3P 与 1P）
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 线性同轴下肢、枢轴层级胯部蒙皮、180° 前臂 TiltTwist 权重
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4（可选）原生 Source 2 FeModel 长发 / 饰品 JiggleBone，外加 5 根 ClothShapeCapsule
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> [!TIP]
> 每个 Blender 脚本都支持 `--only <id1,id2>`，可以只迭代某一个角色，不必把其他角色全部重建一遍。

### 第四步 · 编译之前，先看一眼

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

对照 [docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md) 检查 `./work/qa_renders/<id>/` 下的图片：

- `01_loadout_stride.png`——20° 跨步，肩部 TiltTwist
- `02_wide_squat_62.png`——62° 宽距深蹲
- `03_wrist_inspect_180.png`——180° 手腕轴向检视
- `04_backlit_profile.png`——逆光腿部轮廓，头部转动 50°
- `05_firstperson_lookdown.png`——第一人称低头，双腿实体可见

### 第五步 · 编译、检验、打包

用 CS2 的 `resourcecompiler.exe` 把 `./work/content/csgo_custom` 中的 `.vmat` 与 `.vmdl` 源文件编译到 `./work/game/csgo_custom`，然后检验并打包：

```powershell
# 核验 94 根核心骨、8 组 TiltTwist、4 个 BodyGroup、373 kg 布娃娃、FeModel，以及零孤立 .vtex_c
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# 打包为客户端 / 服务端分层的 VPK v2（CRC32 + 三重 MD5 校验）
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## 流水线全貌

```mermaid
flowchart LR
    Ref["本机 CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 骨 · 19 命中盒 · 15 物理体)"]
    PMX["你的 PMX 模型\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 个 BodyGroup FBX\n+ .vmdl + 5 档 PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["edge_split 精确切口\n3P/1P 手套袖口"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["线性下肢 · 枢轴胯部\n前臂 TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py（可选）"| Phys["原生 FeModel\n长发/尾饰 + 5 根胶囊"]
    Phys -->|"6. qa_four_pose_render.py"| QA["5 姿态带贴图\n视觉 QA 图片"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk（客户端+服务端）\ncustom_textures.vpk（客户端）"]
```

---

## 目录结构

| 路径 | 内容 |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | 12 章工程手册：坐标系、骨骼、手套、胯部与下肢数学、着色器、FeModel 物理、QA |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | 离线渲染的红线验收标准与排错对照表 |
| `configs/character.example.json` | 覆盖全部字段的角色配置模板 |
| `tools/extract_cs2_skeleton_ref.py` | 从本机 CS2 提取 94 骨骨架、挂点、命中盒与布娃娃物理 |
| `tools/bone_classifier.py` | 多语言（日 / 中 / 英 / VRM / UE4）骨骼分类器，以及恒定斜率下肢变换的数学实现 |
| `tools/build_cs2_character.py` | 核心的 Blender 4.2 PMX → ModelDoc36 转换器：绑定、BodyGroup、5 档 PBR、UE4 法线解码、隐藏裸臂 |
| `tools/refine_wrist_cuffs.py` | 用 `bmesh.utils.edge_split` 精确衔接 3P 与 1P 的手腕与手套袖口（保留 `jiggle_*` 骨骼） |
| `tools/refine_hip_and_wrist_weights.py` | 幂等的下肢同轴对齐、枢轴层级外髋蒙皮、180° 前臂 `TiltTwist` 权重 |
| `tools/add_hair_accessory_jiggle.py` | 原生 Source 2 `FeModel` / `JiggleBone` 软体，配 5 根 `ClothShapeCapsule` 碰撞体 |
| `tools/qa_four_pose_render.py` | 带贴图的 5 姿态 EEVEE Next QA 渲染器，含戴手套的双手与第一人称低头视角 |
| `tools/verify_vmdl.py` | `.vmdl_c` 二进制自动检验与孤立 `.vtex_c` 扫描 |
| `tools/vpk_pack.py` | 确定性的单文件 VPK v2 打包与校验工具，支持客户端 / 服务端分层 |
| `tests/test_pure_python_tools.py` | 无需 Blender 的单元测试：骨骼分类、VPK 往返、KV3 解析、配置校验 |

---

## 运行测试

纯 Python 模块可以离线测试，不需要启动 Blender 或 CS2：

```powershell
python -B tests/test_pure_python_tools.py
```

---

## 许可协议

本项目以 [MIT + No Capture License (MITNC-1.1)](./LICENSE)（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`）发布，属于源码可用（Source-Available）许可；上游文本见 [the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)。

除协议第 2 条定义的「排除方」（Excluded Parties）外，任何人都享有 MIT 式的权利，包括商业使用、修改、派生与再分发。
