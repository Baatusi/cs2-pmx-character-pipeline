# Counter-Strike 2（Source 2 / AnimGraph2 / ModelDoc36）二次元 PMX 角色模型原生导入技术规范与避坑手册

> **适用目标**：Counter-Strike 2（Source 2 · AnimGraph2 · ModelDoc36 · 94 骨 `worldmodel.vnmskel` / `viewmodel.vnmskel`）  
> **工具链**：`Blender 4.2 LTS`（`mmd_tools`）+ CS2 自带 `resourcecompiler.exe` / `resourceinfo.exe` + `VPK v2`  
> **定位**：面向多引擎来源（日式 MMD、卡通 PBR、UE4 打包法线等）的 `.pmx` 角色模型，沉淀从坐标系标定、骨骼映射、解剖蒙皮、手套袖口兼容、Shader 选型、原生柔体物理到离线四维极限姿态 QA 的完整工程规范。

---

## 目录

1. [CS2 角色底层架构硬规范与男臂隐藏方案](#一cs2-角色底层架构硬规范与男臂隐藏方案)
2. [坐标系、单位换算与防高帽身高标定](#二坐标系单位换算与防高帽身高标定)
3. [94/94 全骨骼保留与多语言骨骼映射防串名规范](#三9494-全骨骼保留与多语言骨骼映射防串名规范)
4. [肩膀零平移、手臂反扭转约束与 180° 手腕检视防拧曲](#四肩膀零平移手臂反扭转约束与-180-手腕检视防拧曲)
5. [官方 9 款手套同轴无缝衔接与局部几何修补规范](#五官方-9-款手套同轴无缝衔接与局部几何修补规范)
6. [纯线性下肢同轴对齐与枢轴平切外髋蒙皮规范](#六纯线性下肢同轴对齐与枢轴平切外髋蒙皮规范)
7. [大角度转头颈部枢轴对齐与 4 骨连续躯干扭转](#七大角度转头颈部枢轴对齐与-4-骨连续躯干扭转)
8. [5 档 PBR 材质、着色器选型、透明通道与 Z-Fighting 消除](#八5-档-pbr-材质着色器选型透明通道与-z-fighting-消除)
9. [Source 2 原生柔体物理（长发/饰品）与重型阻尼布娃娃](#九source-2-原生柔体物理长发饰品与重型阻尼布娃娃)
10. [「一模一策」诊断原则：通用底线 vs 逐模参数](#十一模一策诊断原则通用底线-vs-逐模参数)
11. [离线编译、二进制核验与客户端/服务端分层 VPK 打包](#十一离线编译二进制核验与客户端服务端分层-vpk-打包)
12. [四维极限姿态离线视觉验收规范](#十二四维极限姿态离线视觉验收规范)

---

## 一、CS2 角色底层架构硬规范与男臂隐藏方案

1. **真实角色资产路径**：
   - CS2 的有效人物模型位于 `agents/models/<id>/<id>.vmdl`（旧版 `characters/models/*` 已退化为 24 顶点占位模型，不可作为现代角色模板复用）。
2. **AnimGraph2 与骨架引用**：
   - `AnimGraph2List` 必须完整绑定四条图引用：
     - `DefaultAnimGraph2`: `animation/graphs/worldmodel/worldmodel.vnmgraph`
     - `uimodel`: `animation/graphs/ui/uimodel.vnmgraph`
     - `hudmodel`: `animation/graphs/viewmodel/viewmodel.vnmgraph`
     - `worldmodel`: `animation/graphs/worldmodel/worldmodel.vnmgraph`
   - `NmSkeletonList` 必须同时引用：
     - `animation/skeletons/characters/worldmodel.vnmskel`
     - `animation/skeletons/characters/viewmodel.vnmskel`
3. **原生 4 档 `first_or_third_person` BodyGroup 结构**：
   - `0: thirdperson_default`：`thirdperson_body` + `thirdperson_default_gloves`（第三人称全身 + 角色原手）
   - `1: thirdperson_hide_default_gloves`：`thirdperson_body`（第三人称全身，隐藏角色原手以佩戴 CS2 手套）
   - `2: firstperson_default`：`firstperson_default_gloves_arms` + `firstperson_sleeves`（第一人称手臂/袖口 + 角色原手）
   - `3: firstperson_hide_default_gloves`：`firstperson_sleeves`（第一人称仅保留精确截断的袖口，配合 CS2 手套；严禁任何第三人称躯干或披风网格混入）
   - 全部网格组的 `m_refLODGroupMasks` 保持 `255`（全程满模，避免狙击开镜时远距切换粗模）。
4. **隐藏原版粗壮男臂的正确做法（严禁修改 `glove_*.vmdl_c`！）**：
   - **反面教训**：直接二进制修补官方 `glove_*.vmdl_c` 的 `m_nDefaultMeshGroupMask` 会导致第一人称壮汉臂在第三人称刷出，且修改 KV3 缓冲区极易触发 `error.vmdl`。
   - **标准方案**：100% 保留 Valve 原版未改动的 `glove_*.vmdl_c`，仅覆盖编译 12 份 `characters/models/shared/arms/bare_arms/materials/bare_arm_*.vmat`：
     - 使用 `csgo_unlitgeneric.vfx` + `F_BLEND_MODE 2` + `F_DISABLE_Z_BUFFERING 1` + `F_DISABLE_Z_PREPASS 1` + `4×4` 零 Alpha 透明贴图。
     - 效果：第一人称与第三人称的官方手套均正常显示，原版粗壮男臂彻底透明不可见，只呈现角色自身的纤细手臂与袖口。

---

## 二、坐标系、单位换算与防高帽身高标定

1. **Blender ↔ Source 2 零误差单位与朝向换算**：
   - Blender 场景统一设为 `unit_settings.system = "METRIC"`, `scale_length = 0.01`（此时 `1 Blender Unit = 1 cm FBX = 1 Source 2 inch`，`.vmdl` 中 `import_scale = 1.0`）。
   - 导入 PMX 后先将根节点绕 Z 轴旋转 `+90°`，使角色面向 CS2 前向 `+X`（`+Y` 为左，`+Z` 为上），在此世界坐标下完成所有姿态校准与权重计算。
   - 导出 FBX 前，将**烘焙后的网格与 94 骨 CS2 骨架整体预旋转 `-90° Z`**，精确抵消 Source 2 导入 FBX 时的 `+90° Z` 偏转。实测骨骼坐标误差 `< 0.0025 in`、旋转误差 `< 0.05°`。
2. **用 `頭` 骨骼高度标定身高，严禁仅按 `max_z - min_z` 缩放**：
   - 官方参考角色 `ctm_sas` 关键高度为：`neck_0 = 65.29 in`、`head_0 = 70.78 in`、`arm_upper_L = 61.66 in`（头顶约 `77.0 in`）。
   - **高帽陷阱**：如果按全网格最高点 `max_z = 77.0 in` 缩放，佩戴高巫师帽、高头冠或高发髻的模型（`head_z / max_z ≈ 0.77`）会把真实头部压缩到 `59 in` 左右，进局后比标准人物矮一大截且 Hitbox 全面错位。
   - **统一标定公式**：令脚底 `min_z = 0.0` 到 MMD `頭` 骨骼原点的高度严格等于 **`67.80 in`** 进行等比缩放，随后对齐 `pelvis.x = -2.8535 in` 与 `min_z = 0.0`。无论角色是否戴高帽或长头纱，眼高、颈高、肩高、骨盆高均与 CS2 Hitbox 严格对齐。

---

## 三、94/94 全骨骼保留与多语言骨骼映射防串名规范

1. **必须保留全部 `94/94` CS2 骨骼**：
   - `resourcecompiler.exe` 默认会裁剪没有蒙皮顶点引用的骨骼。一旦 `wpnPivot` 被裁剪，第三人称武器会掉在角色脚底 `(0, 0, 0)`；一旦 38 根 `finger_*` 或 8 根 `arm_*_TWIST` 骨骼被裁剪，第一人称持手枪（格洛克/沙鹰/USP）时手套骨架会塌陷穿模。
   - **标准实现**：
     1. `.vmdl` 必须包含 `BoneMarkupList { bone_cull_type = "None" }`；
     2. 在 `thirdperson_body` 中为每一根无自然蒙皮顶点的骨骼生成一个 `0.0001 in` 微型锚点三角形；
     3. **铁律**：每个锚点三角形的 3 个顶点必须 **100% 绑定到同一根骨骼**（若把 3 个不同骨骼塞入同一三角形，两根骨骼相对运动时会把该三角形拉成横贯全图的巨型尖刺）。
2. **多语言（日/中/英）骨骼名称分类优先级（见 `tools/bone_classifier.py`）**：
   - 必须跳过非骨骼元数据顶点组（如 `mmd_edge_scale`）。
   - **优先级 1（头部/五官/发饰，必须在左右手指之前匹配）**：
     - `頭/head/髪/髮/发/hair/目/eye/眉/舌/歯/齿/耳/earring/眼鏡/眼镜/帽/hat/头纱/頭巾/发带` → `head_0`（防止 `Ctr_R_Earring` 被 `"ring"` 误判为无名指）。
     - **中文服装开口子串护栏**：含 `"口"` 的服装开口骨骼（**`袖口`、`领口`、`領口`、`胸口`、`裙口`、`裤口`、`褲口`、`衣口`、`袋口`**）绝不可命中 `"口" → head_0`，必须跳过头部规则交由父链回溯到实际小臂或躯干骨，否则袖口会脱离手腕悬空漂浮在头旁。
   - **优先级 2（颈部）**：
     - 含 `首` 但**严格排除 `手首`（手腕）与 `足首`（脚踝）**，以及 `neck/choker/collar` → `neck_0`。
   - **优先级 3（前臂扭转骨、肩甲与中文腕饰，必须在手掌/大臂之前匹配）**：
     - `手捩` / `HandTwist` / `ArmTwist` / `ひじ` / `肘` / `forearm` → `arm_lower_{L/R}`（防止 `Bone_HandTwist_R` 与 `手捩1..3` 被 `"hand"`/`"手"` 误判为手掌）。
     - `腕甲` / `肩甲` / `pauldron` / `荷叶边` / `肩輔` / `肩亲` → `clavicle_{L/R}`（防止肩甲被 `"腕"` 误判为大臂导致拉扯断连）。
     - **中文腕饰子串护栏**：日语 PMX 的 `"腕"` 指大臂（`arm_upper`），而中文建模常用的 **`腕花`、`手腕`、`腕带`、`腕帶`、`腕环`、`腕環`、`腕饰`、`腕飾`、`腕表`、`腕錶`** 实际挂在小臂末端或手腕上；命中此类词必须返回 `None` 沿父链回溯，否则持枪时腕饰会脱离手腕悬在半空。
     - 第三人称手指骨统一收敛到 `hand_{L/R}`，避免细长动漫手指在原版宽大手掌手指枢轴上异常张开或扭裂。
     - 膝部辅助骨（`ひざ補助` / `膝辅`）返回 `None` 交由真实父骨继承（不同模型可能挂在 `足首D` 或 `足D` 下），防止深蹲时鞋靴拉丝。
   - **优先级 4（裙摆与长外套腰胯连续过渡）**：
     - 未知物理骨沿父链向上回溯至最近的人体主骨。
     - 遇到裙摆或长款外套物理骨时，**严禁在腰部用单一高度阈值硬切权重**（否则持步枪扭腰时会在腰胯交界处瞬间鼓包剪切）。应采用平滑坡度 `skirt_frac = 1 - smoothstep(pelvis_z - 1.5, pelvis_z + 7.0, z)`，并对长外套同步叠加 `spine_3 → spine_2 → spine_1 → pelvis` 逐段竖向权重桥接。

---

## 四、肩膀零平移、手臂反扭转约束与 180° 手腕检视防拧曲

1. **肩膀零平移铁律（`shoulder = LOCKED`）**：
   - 切忌为了凑齐 CS2 原版宽肩距而平移锁骨或上臂枢轴，否则肩膀与躯干会直接撕裂断连。
   - 正确做法：保持角色自然肩关节不动，仅从肩枢轴出发旋转并做小幅轴向缩放（上臂 `<= 1.30x`、小臂 `<= 1.22x`），同时仅对**非主臂链装饰子骨**设 `inherit_scale = "NONE"`（切勿对中间臂链骨 `腕捩/ひじ/手捩` 禁用继承缩放），使肘部与手腕以 `0.0000 in` 误差精确落到 CS2 `arm_lower` 与 `hand` 枢轴。
2. **外挂披肩与挂袖解耦（`reparent_cape_bones` + `cape_bone_prefixes`）**：
   - 挂在 `腕.L/R` 下的空垂外套袖、肩甲、披巾必须在摆姿前改父骨到 `上半身2`（`spine_3`）或 `肩.L/R`（`clavicle`）并设 `inherit_scale = "NONE"`，并排除出 `firstperson_sleeves`。
   - **注意区分**：真正绑定在小臂/肘部的飘袖或丝带**不可**放入 `cape_bone_prefixes` 改父骨到肩部，否则举枪抬臂时会拉出长矛状畸变；附着于上臂的袖带应留在 `腕.L/R` 下与主袖共享连续肩桥。
3. **8 组 Valve 原生 `AnimConstraintTiltTwist` 反扭转约束（根治衣架肩与肩袖糖纸夹角）**：
   - CS2 持枪动画会同时抬升锁骨（`clavicle +15..20°`）并下放、轴向旋转上臂（`arm_upper -35..40° + 自旋 ±55..60°`）。
   - `.vmdl` 必须写入与官方模型一致的 8 组 `AnimConstraintTiltTwist`（上臂 4 组 `weight = -1.0 / -0.5` 抵消肩头与中臂自旋；小臂 4 组 `weight = 0.5 / 1.0` 分摊手腕自旋）。
   - **第三人称上臂权重分段**：肩头/三角肌（`u_s <= 0.42`）归 `arm_upper_*_TWIST`，中臂（`0.42..0.72`）平滑过渡到 `arm_upper_*_TWIST1`，近肘（`0.72..0.96`）过渡到 `arm_upper_*`；导出 `firstperson_sleeves.fbx` 时必须将上臂 `TWIST` 权重折回 `arm_upper_*`（因第一人称 `viewmodel.vnmskel` 仅驱动 `arm_upper`）。
   - **压低锁骨抬肩占比**：肩桥采用 `w_sp = 1 - smoothstep(4.0, 6.8, |Y|)`、`w_au = smoothstep(4.8, 7.6, |Y|)`，将 `clavicle` 峰值压在 `<= 0.42`，再配合轻柔的 `elbow_inward_n ≈ -0.85 in` 与 `shoulder_tuck`（`y ≈ -0.35`, `z ≈ -0.55`），可彻底消除“男模一字直角衣架肩”。
4. **180° 手腕检视零拧曲（前臂 `TiltTwist` 权重分摊，`tools/refine_hip_and_wrist_weights.py`）**：
   - CS2 爪子刀/手枪检视会对 `hand_L/R` 施加高达 `150°–180°` 轴向翻转。若小臂全段绑在 `arm_lower` 并在腕线硬切到 `hand`，检视翻腕时手腕会被拧成零半径“糖纸麻花”。
   - 标准做法：沿小臂轴向比例 `s ∈ [0, 1]`（`0 = arm_lower`, `1 = hand`）将前臂权重平滑分摊到 Valve 原生反扭转骨链：
     - `firstperson_sleeves.fbx`（袖口模式，`hand_*` 严格为 `0.0`）：`s <= 0.24` `arm_lower` → `0.24..0.58` 过渡至 `arm_lower_TWIST`（50% 扭转）→ `0.58..0.86` 过渡至 `arm_lower_TWIST1`（100% 扭转）；
     - 含手第三人称/第一人称臂部网格：`0.24..0.56` `arm_lower → TWIST`、`0.56..0.88` `TWIST → TWIST1`、`0.88..1.00` `TWIST1 → hand`（保持手掌与手指权重不动）。
5. **披肩外套 4 级重力垂挂（`drape_coat_chains` + `cape_drape_materials`）**：
   - 对于静态呈迎风后飘造型的披肩/大衣，若整件刚性绑在 `spine_3`，前倾蹲走时后会像硬木板斜翘向空中。
   - 摆姿前先将披肩多段物理骨链自然垂落，随后按绝对高度做 4 级脊柱渐变：`Z >= 58` `spine_3` → `51.5..58` `spine_2` → `45..51.5` `spine_1` → `< 45` `pelvis`（下摆外缘叠加 `<= 10%` `leg_upper_L/R` 防蹲姿穿腿），并在披肩材质内部独立平滑 3 轮。

---

## 五、官方 9 款手套同轴无缝衔接与局部几何修补规范

1. **官方 9 款 CS2 手套袖口实测坐标**：
   - 实测解包全部 9 类 `glove_*.vmdl_c`：所有官方手套袖口上沿起于 `s = 0.766..0.845`（运动手套 `0.806`），并在 `s = 0.96..1.02` 急剧收束为紧腕带与手掌。
   - 常见两类缺陷：若截断过短（`s ≈ 0.80`）会出现 `1.4–2.2 in` 悬空断手；若手臂偏离 CS2 `arm_lower → hand` 轴心（常见 `0.6–1.5 in` 偏心）或截断超过 `s = 0.98`，手腕会侧向顶穿手套。
2. **双阶段同轴袖口方案（`build_cs2_character.py` + `refine_wrist_cuffs.py`）**：
   - **阶段 1（刚性同轴归中）**：在 `s ∈ [0.48, 0.85]` 平滑过渡并将整段远端前臂、手腕、手掌与手指刚性归中到 CS2 `arm_lower → hand` 精确轴心（偏心归零、不畸变原手），同时仅对 `s ∈ [0.76, 0.97]` 的袖口入口内收至 `r <= 1.16 in`；中段小臂不扩粗，宽袖则温和收细（`<= 1.46 in`）。
   - **阶段 2（`bmesh.utils.edge_split` 精准双向切口）**：沿 CS2 小臂轴在 **`tp_cut_s ≈ 0.930..0.935`**、**`fp_cut_s ≈ 0.910..0.915`** 对核心腕管（`r <= 1.26 in`）执行精确边分裂切割（保留全部 UV 与权重），使手臂自然嵌入全部 9 款官方手套口内 `~1.0–1.5 in` 且在腕束收口前干净终止；宽大喇叭袖、手花与腕饰通过连通分量分析或 `exclude_gloved_materials` / `exclude_gloved_bone_prefixes` / `exclude_gloved_wrist_regions` 保留在 `thirdperson_default_gloves.fbx` 中（戴手套时自动隐去，不戴手套时完整显示）。
3. **三项常见模型缺陷的外科级修补能力**：
   - **同材质槽局部去角/去挂饰（`drop_island_rules`）**：当需移除的头角或挂饰与主体服装共用同一材质槽时，在 CS2 英寸空间按网格连通分量（`z_max_gt` 或 `bone_prefixes`）精准剥离，保护其余同槽部件。
   - **去角/耳后头顶发壳空洞射线谐波填平（`fill_scalp_cavities`）**：禁止套 360° 完整球帽（会压盖刘海与中分缝）。正确做法是从头心向原发壳 `BVHTree` 发射 `72 × 26` 球面射线识别真实穿透空洞（限定在刘海后方与顶部以上），对空洞半径执行 50 轮球面调和拉普拉斯扩散，仅生成洞口补片 + 1~2 圈内折裙边（`-0.08 / -0.18 in` 藏于原发壳下），映射至核实后的发顶纯色 UV 带，100% 绑定 `head_0`。
   - **隐藏单侧宽腕饰暴露空心小臂修复（`bridge_forearm_gap`）**：部分模型在单侧大腕饰下方删空了约 `1.0 in` 实体小臂皮肤网格。启用腕饰隐藏时必须用**戴手套 + 举枪弯腕姿态**复查左右小臂分段网格；若有空洞，采集空洞上下边界环截面半径与 UV，生成 `6 × 24` 平滑桥接管并向两端微嵌 `±8%`，同时将该侧 `s ∈ [0.64, 0.98]` 的所有皮肤与桥接顶点统一刷为一致的 `smoothstep(0.68, 1.00, s)` 权重梯度，彻底消除弯腕撕裂。

---

## 六、纯线性下肢同轴对齐与枢轴平切外髋蒙皮规范

> 对应脚本：`tools/refine_hip_and_wrist_weights.py`。这是决定站姿、深蹲与第一人称低头看腿自然度的核心环节。

1. **CS2 下肢固定骨骼坐标（FBX `-90° Z` 空间，源自 `ctm_sas`）**：
   - `pelvis = (0.00, +2.85, 42.82)`
   - `leg_upper_L/R = (±3.69, +1.94, 39.05)`
   - `leg_lower_L/R = (±4.40, +1.68, 21.17)`
   - `ankle_L/R = (±4.51, +3.53, 4.33)`
2. **下肢同轴对齐铁律：必须纯常数斜率线性插值，严禁非线性 `smoothstep` Z 轴弯折！**
   - 动漫高挑模型的解剖裆线普遍位于 `Z = 41.5..43.6 in`，高于 CS2 `leg_upper` 旋转轴 `39.05 in` 达 `2.5–4.5 in`。
   - **反面教训**：若用非线性 `smoothstep` 压缩大腿高度，或在已形变的网格上重复叠加移位，会在大腿中段产生明显的 S/X 型鼓包与膝盖阶梯。
   - **唯一正确公式**（分段纯线性，斜率处处恒定）：
     - 在 `[knee_z (21.17), crotch_z]` 与 `[crotch_z, z_high (~56.0)]` 两段上各自做纯线性映射，将 `crotch_z` 温和对齐至 `target_crotch_z ≈ 39.30..39.75 in`，严格保持膝盖 `21.17 in`、小腿/鞋靴与上半身不变；脚本通过 `.coaxial_leg_rig.json` 记录状态，重复运行时先精确求逆再重新应用，保证 100% 幂等。
3. **枢轴平切宽平滑外髋蒙皮（同时解决两项看似矛盾的顽疾）**：
   - **顽疾 A（Loadout 20° 前跨步外髋凹陷）**：高髋外侧（`Z = 40..42.5`）过早分到 `leg_upper` 权重时，前迈 20° 会把外髋拉出一个尖凹角。
   - **顽疾 B（62° 宽开腿深蹲 `> <` 沙漏掐腰）**：若简单把整片骨盆硬锁 `100% pelvis` 并在大腿根窄带硬切到 `leg_upper`，宽开腿 62° 时骨盆与大腿之间会出现生硬的 `> <` 折痕。
   - **黄金公式**：
     - 内侧大腿（`|Y| <= 2.0`）：以 `z_mid = target_crotch_z - 0.10` 为界采用紧凑过渡（`hw_lo = 1.35`, `hw_hi = 1.75`），保证裆线以下 `100% leg_upper`，杜绝宽蹲大腿 L 型硬折；
     - 外侧髋部（`|Y| >= 5.2`）：过渡中心锚定在 **`z_mid = hip_z - 0.30 ≈ 38.75 in`**，采用宽对称柔和带（**`hw_lo = 2.95`, `hw_hi = 2.75`**），自然令 `Z >= 41.5 in` 高髋区保持 `>= 98% pelvis`（彻底消除 Loadout 外髋凹陷），同时在 `Z ∈ [35.8, 41.7]` 丝滑过渡（彻底消除 62° 宽蹲 `> <` 掐腰）；
     - 配合 **2-hop 腹股沟拓扑连续扩展**、**中线保护**（防止左右腿跨裆互抢）、**接缝感知簇锁定拉普拉斯平滑（Seam-Aware Cluster-Locked Laplacian）** 及 **踝部 `4.33 in` 重锚定**，保持全部裙摆/下摆 `<= orig_leg` 不粘连大腿。
4. **下肢摆姿与 D 骨防二次旋转**：
   - MMD `ひざ` 骨常位于髌骨前缘而非旋转轴心，拟合膝盖时目标前向微调 `tgt_knee.x = cs2_knee.x + 1.10 in` 使腿圆柱中心与 `leg_lower` 同轴。
   - `mmd_tools` 对 `足首D` 等辅助骨可能使用 `TRANSFORM`（`mmd_additional_rotation`）而非 `COPY_ROTATION` 约束；反倾鞋踝前必须同时检测 `COPY_ROTATION`、`TRANSFORM`、`COPY_TRANSFORMS`，防止高跟鞋/靴子二次扭转。

---

## 七、大角度转头颈部枢轴对齐与 4 骨连续躯干扭转

1. **颈部枢轴前齐（`align_neck_pivot_to_cs2`）**：
   - CS2 `neck_0` 枢轴位于 `X = -3.09 in`，而直立 MMD 模型颈根常偏后 `1.5–2.4 in`，大角度转头时头颈会绕前方虚拟轴横向扫摆。
   - 在手臂拟合前，通过小幅根节点前移（`<= +0.55 in`）+ `上半身`/`上半身2` 温和前倾分布（总角度 `<= 9.5°`）+ `首`/`頭` 反向补偿维持脸部垂直，使颈枢轴落入 `-3.09 ± 0.25 in`。
2. **颈部两段式渐变与立领/发饰保护**：
   - 头发、发带、耳饰与 `Z >= 67.0 in` 的五官/下巴/口腔严格锁定 `head_0 = 1.0`（防止抬头时口腔/舌头穿出下巴或后脑发带被拉扯）。
   - `collar_materials` 声明的立领在 `Z <= 66.5 in` 主权重锁定 `spine_3`（`>= 86%`），仅保留 `0..14%` 柔和 `neck_0` 跟随。
   - 颈部裸肤分两段：`[63.8..65.4] spine_3 → neck_0`、`[65.4..67.0] neck_0 → head_0`，杜绝 `spine_3` 与 `head_0` 同点混叠拧颈。
3. **4 骨连续躯干扭转桥接 + 空间 KD-Tree 权重焊合**：
   - 多数 MMD 模型缺失 `spine_2`，80° 持枪扭腰时会在腰部单条边环跳变并撕裂多层衣服/腰带。按高度将躯干权重连续重分配至 `pelvis (43.2) → spine_1 (48.0) → spine_2 (53.0) → spine_3 (58.0)`。
   - 对颈颌区（`tol = 0.04 in`）、肩袖区（`tol = 0.05 in`）与躯干下肢区（`tol = 0.045 in`）所有空间重合的未焊接材质/UV 缝点簇执行 KD-Tree 权重均值焊接，确保跨材质边界权重差为 `0.000000`。

---

## 八、5 档 PBR 材质、着色器选型、透明通道与 Z-Fighting 消除

1. **三类 Shader 选型铁律（根治第一人称透明腿与薄纱锯齿）**：
   - **实体躯干/皮肤/腿部/不透明衣发**：一律使用 **`csgo_character.vfx`**。实测验证 `csgo_character.vfx` 会静默忽略透明通道，但它是唯一完整支持 CS2 第一人称低头看腿通道（`FirstpersonLegsPrepass`）和角色弹孔贴花的着色器。**凡实体腿部/99.8% 不透明布料严禁放入透明槽**（对于带镂空袜饰但底层无实体腿网格的特殊贴图，可用 `alpha_composite_skin_materials` 将透明像素与肤色预合成后走不透明 `csgo_character.vfx`）。
   - **锐利镂空（睫毛、眼部高光片、蕾丝网孔、发光纹饰）**：使用 **`csgo_complex.vfx` + `F_ALPHA_TEST 1`**（`g_flAlphaTestReference = 0.45`），无深度排序穿透问题。
   - **连续渐变薄纱/轻透雪纺外纱**：使用 **`csgo_complex.vfx` + `F_TRANSLUCENT 1`**（`g_flOpacityScale = 1.0`），避免 `F_ALPHA_TEST` 硬阈值把渐变透明纱切成锯齿斑块；仅限独立浮空外纱，严禁用于实体腿部。
2. **MMD 污染层自动清理与双面 Z-Fighting 消除**：
   - `mmd_material.alpha <= 0.02` 的隐藏切换部件（墨镜、表情叠加片等）100% 自动丢弃。
   - 剔除无有效 Alpha 的半透明黑片眼影（`目影`）、叠加脸红贴纸（`biaoq`/`Cheek`）、共面球面高光叠加层（`ndot = +1` 且 `uv_diff = 0` 的 `+` 后缀材质与 `spa_h.png` 层）。
   - **同贴图反面副本（`ndot = -1` 且与正面同贴图）**：因 `csgo_character.vfx` 已启用 `F_RENDER_BACKFACES 1`，直接丢弃以省面并消除闪烁。
   - **异贴图双面内衬（`ndot = -1` 且使用独立内衬贴图）**：保留材质，设为 `single_sided_materials`（`F_RENDER_BACKFACES 0`）并通过 `normal_offset_materials` 沿法线外推 `+0.008 in`；贴花/蕾丝叠加层外推 `+0.012 in`。
3. **5 档 PBR、异常法线清理与 UE4 打包法线解码**：
   - 全局共享 7 张 `16×16` 工具贴图，按材质自动分层：`matte_fabric (0.84)`、`silky_skin (0.54)`、`hair_silk (0.48)`、`satin_stockings_leather (0.345)`、`metallic_trim (0.275 / metalness 0.75)`。
   - 导出前必须执行 `bpy.ops.mesh.customdata_custom_splitnormals_clear()` 并开启平滑着色，清除部分卡通 PMX 为适配 MMD SDF 阴影内置的局部反向自定义分裂法线（否则 PBR 下巴/面颊会出现暗斑折痕）。
   - 对于 UE4 来源的 `*_N.png` / `*_HN.png` 打包法线图，由 `R, G` 通道按 `nz = sqrt(1 - nx^2 - ny^2)` 重建切线空间 DirectX 法线，并提取非发丝贴图的 `B` 通道作为逐像素金属度贴图。
4. **同签名无损材质合并与 Blender 4.2 `materials.clear()` 陷阱**：
   - 按 `(tex_hash, norm_hash, pbr_tier, alpha_mode, render_backfaces)` 合并完全一致的 PMX 材质槽，通常可减少 **35%–45% Draw Calls** 且 0% 视觉损失。
   - **Blender 4.2 铁律**：调用 `me.materials.clear()` 会把全部多边形的 `material_index` 强制清零为 `0`！合并或去重材质槽时，必须先将重映射后的索引列表快照到 Python 内存，清空并重新 `append()` 材质后，再通过 `me.polygons.foreach_set("material_index", new_indices)` 写回。
5. **零孤儿 `.vtex_c` 纪律**：
   - 将 `.vmat` 从 `F_ALPHA_TEST` 切到 `F_TRANSLUCENT` 或修改压缩参数后重跑 `resourcecompiler.exe`，旧哈希后缀的 `.vtex_c` 不会自动删除。打包 VPK 前务必运行 `verify_vmdl.py --check-orphan-vtex` 核对外部依赖并清理孤儿贴图。

---

## 九、Source 2 原生柔体物理（长发/饰品）与重型阻尼布娃娃

1. **原生 `FeModel / JiggleBone` 长发与饰品柔体（`tools/add_hair_accessory_jiggle.py`）**：
   - 直接由 CS2 引擎 `CGameClothManager` / `m_pFeModel` 实时驱动，零插件开销，在活体玩家、主菜单预览与布娃娃上同步生效。
   - **适用部位**：颈线下垂长发（`jiggle_hair_L/C/R`，父骨 `head_0`，柔顺阻尼 `stiffness ≈ 58–64`, `damping ≈ 6.2–6.4`）与可选独立尾饰/挂饰（`jiggle_tail`，父骨 `pelvis`，高刚度防拖地 `stiffness ≈ 225–245`, `angle_limit = 20°`）。
   - **防穿背胶囊**：必须配套 5 根 `ClothShapeCapsule` 碰撞体（`spine_2`、`pelvis`、`leg_upper_L/R`、`head_0`），坐标由 CS2 世界空间精确变换到对应父骨局部空间。
   - **不建议挂 JiggleBone 的部位**：连贯的裙摆、长风衣、大披肩与骨盆下装在接缝处切分物理骨容易产生 V 型硬折角或横飞，100% 回归原生 CS2 连续脊柱/腿骨蒙皮更稳妥自然。
   - **严格 4 骨上限**：任何添加柔体骨的脚本必须幂等剥离旧权重、将核心骨与柔体骨合并截断至每顶点 `<= 4` 根并归一化至 `1.0`，确保 `resourcecompiler.exe` 零告警。
2. **重型阻尼布娃娃（杜绝击杀飞天）**：
   - 官方参考模型总质量约 `272 kg`，轻盈受击容易在高速击杀时飞出地图。
   - 在 `.vmdl` 的 `PhysicsBodyMarkupList` 中将 15 块刚体总质量配置为 **`373.0 kg`**（`pelvis=68`, `spine_2=68`, `leg_upper=48×2`, `leg_lower=34×2`, `head_0=16`, `arm=10×4`, `hand=4.5×2`, `ankle=4×2`），配合 `inertia_scale = 1.15`、`linear_damping = 0.75`、`angular_damping = 2.8~3.5`，倒地形态自然贴地。

---

## 十、「一模一策」诊断原则：通用底线 vs 逐模参数

不同游戏引擎与建模师制作的 PMX 在贴图排布、透明叠加层、袖口造型、头饰高度、裆线高度与裙/腿分层上差异极大，切忌用一个魔法常数硬套所有角色：

| 类别 | 规范项 |
| --- | --- |
| **可 100% 统一的通用硬底线** | `scale_length = 0.01`、`-90° Z` 预旋转、`head_z = 67.80 in`、`94/94` 全骨骼 + `BoneMarkupList None`、8 组 `AnimConstraintTiltTwist`、`shoulder = LOCKED`、`csgo_character.vfx` 实体腿、每顶点 `<= 4` 权重、Blender 4.2 `material_index` 快照、`m_refLODGroupMasks = 255`、纯线性下肢对齐公式、373 kg 布娃娃 |
| **必须按模型逐一测绘的配置项** | `drop_materials`（共面 `+` 叠加层/隐藏件）、`alpha_test_materials` vs `translucent_materials`、`single_sided_materials` + `normal_offset_materials`（异贴图内衬）、`reparent_cape_bones` / `cape_drape_materials`、`exclude_gloved_*` 与 `wrist_cut`、`leg_rig.crotch_z`、`drop_island_rules` / `fill_scalp_cavities` / `bridge_forearm_gap`、`ue4_normal_rules` |

---

## 十一、离线编译、二进制核验与客户端/服务端分层 VPK 打包

1. **二进制核验清单（`tools/verify_vmdl.py`）**：
   - 使用 `resourceinfo.exe -game <csgo_dir> -i <file.vmdl_c> -b DATA/PHYS` 自动断言：
     - `94` 根 CS2 核心骨骼零缺失，附加骨仅允许 `jiggle_*`；
     - 存在 `jiggle_*` 时，`m_pFeModel` 非空、`m_flPitchStiffness` 数量严格等于附加骨数量、`m_TaperedCapsuleRigids >= 5`；
     - `first_or_third_person` BodyGroup 精确 `4` 档；
     - `CTiltTwistConstraint == 8`；
     - `m_refLODGroupMasks` 全员 `255`；
     - 布娃娃总质量 `373.0 ± 1.0 kg`；
     - 零孤儿 `.vtex_c`。
2. **客户端/服务端分层 VPK 打包（`tools/vpk_pack.py`）**：
   - 专用服务端（Dedicated Server）计算 Hitbox、骨骼与动画状态时只需要 `.vmdl_c`、`.vmat_c` 等骨架与元数据，**完全不需要高分辨率 `.vtex_c` 贴图或客户端 UI 资源**。
   - 将资产拆分为：
     - `custom_core.vpk`（客户端 + 服务端共同挂载）：`.vmdl_c`、`.vmat_c` 等；
     - `custom_textures.vpk`（仅客户端挂载）：所有 `.vtex_c` + 12 份透明 `bare_arm_*.vmat_c`；
     - `custom_ui.vpk`（仅客户端挂载）：可选资源文本/预览资产。
   - 实测可为服务端减少 **80%–88%** 的拷贝与挂载体积，所有 VPK v2 均带完整 `CRC32` 与 `tree/archive/whole` 三重 `MD5` 校验。

---

## 十二、四维极限姿态离线视觉验收规范

**核心经验：T-Pose 完美 ≠ 实机正常！** 外髋凹陷、62° 宽蹲 `> <` 掐腰、180° 检视手腕糖纸麻花、大腿非线性鼓包与薄纱锯齿在 T-Pose 下几乎完全不可见。

编译打包前，务必运行 `tools/qa_four_pose_render.py`（自动绑定 `.vmat` 贴图/透明模式并合成默认手部）对每个角色批量渲染并目视核验以下高负荷姿态（详见 [FOUR_POSE_QA_CHECKLIST.md](./FOUR_POSE_QA_CHECKLIST.md)）：
1. **Loadout 20° 前跨步站姿（`01_loadout_stride.png`）**：查外髋圆润无凹陷、肩袖自然不耸衣架肩（含上臂 `TiltTwist` 反旋）、薄纱边缘无锯齿；
2. **62° 宽开腿深蹲（`02_wide_squat_62.png`）**：查腹股沟与大腿根无 `> <` 沙漏折痕、膝盖圆润无凹陷、高筒靴无断裂；
3. **180° 手腕检视翻腕（`03_wrist_inspect_180.png`）**：查前臂均匀分摊扭转零拧扁、袖口无毛刺穿模；
4. **侧逆光腿部轮廓 + 50° 水平转头（`04_backlit_profile.png`）**：查纯线性笔直腿型无 S/X 型鼓包、颈部/立领/发带零扭曲撕裂、面部法线平滑无暗斑；
5. **第一人称眼高俯视看腿（`05_firstperson_lookdown.png`）**：查低头看腿 100% 实心无透明穿透、胯腿过渡自然。
