# 四维极限姿态离线视觉验收清单（Four-Pose QA Checklist）

在运行 `resourcecompiler.exe` 编译和打包 VPK 之前，先使用 `tools/qa_four_pose_render.py` 渲染 4 组高负荷等效姿态图，并逐项对照下表检查：

---

## 1. 四维必检姿态与通过标准

| 姿态图 | 模拟的 CS2 实机场景 | 必查红线 | 失败时的对应排障项 |
| --- | --- | --- | --- |
| **`01_loadout_stride.png`** | 主菜单 Loadout 持枪 20° 前跨步站姿 | ① 外髋轮廓圆润，无尖锐内凹角；<br>② 肩线柔和下垂，无男模宽衣架肩或肩袖撕裂；<br>③ 薄纱/丝绸边缘柔滑无硬边锯齿 | ① 调低 `leg_rig.target_crotch_z` 并重跑 `refine_hip_and_wrist_weights.py`；<br>② 核查 `AnimConstraintTiltTwist` 与 `shoulder_tuck_y/z`、`elbow_inward_n`；<br>③ 将连续渐变外纱移入 `translucent_materials` |
| **`02_wide_squat_62.png`** | 62° 宽开腿深度下蹲 / 高抬腿急停 | ① 腹股沟与大腿根平滑过渡，无 `> <` 沙漏掐腰或上下分离断层；<br>② 膝盖圆润饱满，无髌骨尖凸或膝窝扁折；<br>③ 高筒靴/鞋踝无拉丝或二次扭转 | ① 核查 `leg_rig.crotch_z` 是否实测准确（`41.5..43.6 in`），确认未误将内侧大腿锁死在 `pelvis`；<br>② 核查 `ひざ補助` 与 `足首D` 约束（`COPY_ROTATION`/`TRANSFORM`） |
| **`03_wrist_inspect_180.png`** | 爪子刀 / 手枪 180° 检视翻腕 & 戴手套袖口 | ① 前臂平滑分摊 180° 旋转，手腕处无“糖纸麻花”缩窄；<br>② 无悬空断手，亦无喇叭袖/腕饰顶穿手套；<br>③ 隐藏宽腕饰后小臂皮肤连续无空洞 | ① 重跑 `refine_hip_and_wrist_weights.py` 确认 `arm_lower_TWIST / TWIST1` 已写权重且 `firstperson_sleeves` 零 `hand_*` 权重；<br>② 调整 `wrist_cut.tp_cut_s / fp_cut_s / max_r` 并重跑 `refine_wrist_cuffs.py`；<br>③ 若存在空心小臂，配置 `bridge_forearm_gap` |
| **`04_backlit_profile.png`** | 侧逆光轮廓 + 50° 大角度水平转头 | ① 大腿至小腿轮廓笔直线性，无中段 S/X 型凸包；<br>② 颈部、立领、后脑发带与下巴接缝零撕裂、零穿齿；<br>③ 面部与躯干法线均匀无暗斑、无共面闪烁黑块 | ① 确认未对腿部施用非线性 `smoothstep` Z 弯折，回到洁净 FBX 重跑线性对齐；<br>② 核查 `collar_materials` 与 `neck_0` 枢轴误差（`<= 0.25 in`）；<br>③ 确认已清除 PMX 自定义分裂法线，并检查共面 `+` 叠加层（`drop_materials`）与异贴图内衬（`single_sided_materials` + `normal_offset_materials`） |
| **`05_firstperson_lookdown.png`** | 第一人称眼高俯视看腿 | ① 双腿与裙摆/下装 100% 实心，无透明穿透消失；<br>② 前跨步时髋部与大腿根过渡平顺 | ① 确认实体腿与裙裤走 `csgo_character.vfx`（未误入 `translucent_materials`）；<br>② 若腿袜含透明孔洞且底层无皮肤网格，使用 `alpha_composite_skin_materials` 预合成肤底 |

---

## 2. 编译后自动化二进制终检命令

视觉 QA 通过并完成 `resourcecompiler.exe` 编译后，运行二进制核验与打包：

```powershell
# 1. 验证 94 核心骨骼、8 组 TiltTwist、4 档 BodyGroup、373 kg 布娃娃、可选 FeModel 及零孤儿贴图
python tools/verify_vmdl.py --config configs/my_character.json --cs2-game-dir "<CS2>/game" --check-orphan-vtex

# 2. 按客户端/服务端分层打包 VPK v2（含 CRC32 + 3x MD5 全项校验）
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```
