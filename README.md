# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**A practical engineering handbook and automated Blender 4.2 LTS toolchain for natively importing `.pmx` anime character models into Counter-Strike 2 (Source 2 / AnimGraph2 / ModelDoc36).**

> **Bring Your Own Model (BYOM) · Zero Bundled Game Assets**: This repository contains only source-available automation scripts, configuration templates, unit tests, and technical documentation. No Valve binaries, extracted CS2 assets, or third-party character models/textures are included. You extract the skeleton reference locally from your own CS2 installation in Step 1.

---

## What Does This Tool Do?

Importing stylized anime `.pmx` models directly into CS2's modern Source 2 pipeline (`AnimGraph2` + `ModelDoc36` + 94-bone `worldmodel.vnmskel`) breaks in dozens of subtle ways if you only do a standard FBX conversion: tall hats shrink the whole body, wrists pinch like candy wrappers during 180° knife inspects, official CS2 gloves clip or show bulky male forearms, deep squats create sharp hourglass creases, and translucent materials turn first-person legs invisible.

**CS2 PMX Character Pipeline** automates the entire end-to-end conversion from a raw `.pmx` file to compiled, verified, VPK-packed Source 2 assets:

1. **Exact 94/94 CS2 Skeleton Binding** — Aligns height by anatomical `head` bone (`67.80 in`), keeps shoulders locked (no torn armpits), lands elbows and wrists with `< 0.003 in` accuracy, and retains all 94 bones (including `wpnPivot`, 38 finger bones, and 8 `AnimConstraintTiltTwist` constraints).
2. **Official CS2 Glove Compatibility** — Cleanly splits 4 native `first_or_third_person` BodyGroups, performs exact `bmesh.utils.edge_split` wrist-cuff cuts along CS2's forearm axis, and generates invisible `bare_arm_*.vmat` overrides without modifying Valve's `glove_*.vmdl_c`.
3. **Stress-Tested Deformation** — Constant-slope linear coaxial leg alignment + pivot-level hip skinning (clean 20° Loadout stride & 62° wide squat) + Valve `arm_lower_TWIST / TWIST1` forearm roll distribution (clean 180° weapon inspects).
4. **5-Tier PBR Materials & Native Softbody Physics** — Lossless identical-slot material merging, proper `csgo_character.vfx` / `csgo_complex.vfx` shader routing, optional UE4 packed normal/metal decoding, and optional native Source 2 `FeModel` / `JiggleBone` physics with 5 anatomical `ClothShapeCapsule` colliders for flowing hair or tail/ribbon accessories.
5. **Offline Visual & Binary QA + Layered VPK Packing** — Renders 5 textured high-stress poses in Blender (including first-person look-down) before compilation, verifies compiled `.vmdl_c` binaries via `resourceinfo.exe`, and splits output into Client+Server core vs. Client-only texture VPKs (saving 80%–88% server footprint).

---

## Who Is This For?

- **CS2 community server & Workshop creators** who want a repeatable, config-driven pipeline for bringing their own `.pmx` models into Source 2 without manual rigging fixes on every edit.
- **Source 2 / ModelDoc36 technical artists** looking for documented, verified engineering specs on AnimGraph2 rigs, TiltTwist constraints, glove cuff dimensions, shader rules, and `FeModel` jiggle setups.

---

## Requirements

- **Windows 10 / 11 (x64)**
- **Blender 4.2 LTS** with the **`mmd_tools`** add-on installed (supports both legacy add-ons and Blender 4.2 Extensions `bl_ext.*.mmd_tools`)
- **Python 3.10+** (standard library only — zero external `pip` packages required for the pure-Python tools)
- A local **Counter-Strike 2** installation (for `pak01_dir.vpk`, `resourceinfo.exe`, and `resourcecompiler.exe`)

---

## Quick Start (5-Step Pipeline)

Run all commands from the **repository root**. Note that relative paths inside JSON config files (such as `configs/my_character.json`) are resolved relative to the config file's own directory (which is why `configs/character.example.json` uses `../work/...`).

### Step 1: Extract the 94-Bone CS2 Reference JSON (Run Once)

Reads the official `ctm_sas` reference skeleton, attachments, hitboxes, and ragdoll physics directly from your local CS2 installation:

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### Step 2: Configure Your Character

Copy the template and point `"pmx"` at your `.pmx` model:

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

Edit `configs/my_character.json` (`id`, `team`, `pmx`, optional `drop_materials`, `alpha_test_materials`, `translucent_materials`, `leg_rig.crotch_z`, `jiggle`, etc.).

### Step 3: Run the 4-Stage Blender Conversion Pipeline

```powershell
# 3.1 Core conversion: pose alignment, 94-bone skinning, 4 BodyGroup FBXs, 5-tier PBR .vmat/.tga, .vmdl
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 Exact bmesh edge_split wrist-to-glove cuff stitching (3P & 1P)
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 Linear coaxial leg alignment, pivot-level hip skinning, and 180-deg TiltTwist forearm weights
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4 (Optional) Native Source 2 FeModel hair/accessory JiggleBones + 5 ClothShapeCapsules
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> Tip: Every Blender script accepts `--only <id1,id2>` to iterate quickly on specific characters.

### Step 4: Offline 5-Pose Visual QA (Before Compiling)

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

Inspect the rendered PNGs under `./work/qa_renders/<id>/` against [docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md):
- `01_loadout_stride.png` (20° stride + shoulder TiltTwist)
- `02_wide_squat_62.png` (62° wide deep squat)
- `03_wrist_inspect_180.png` (180° axial wrist inspect)
- `04_backlit_profile.png` (backlit leg silhouette + 50° head turn)
- `05_firstperson_lookdown.png` (first-person look-down solid legs)

### Step 5: Compile with Source 2, Binary-Verify & Pack Layered VPKs

Compile your generated `.vmat` and `.vmdl` sources under `./work/content/csgo_custom` into `./work/game/csgo_custom` using CS2's `resourcecompiler.exe`, then verify and pack:

```powershell
# Verify 94 core bones, 8 TiltTwist constraints, 4 BodyGroups, 373 kg ragdoll, FeModel, and 0 orphan .vtex_c
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# Pack into Client+Server layered VPK v2 archives (CRC32 + 3x MD5 verified)
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## Pipeline Overview

```mermaid
flowchart LR
    Ref["Local CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 bones · 19 hitboxes · 15 phys)"]
    PMX["User PMX Model\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 BodyGroup FBXs\n+ .vmdl + 5-tier PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["Exact edge_split\n3P/1P Glove Cuffs"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["Linear Legs · Pivot Hip\nForearm TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py (opt)"| Phys["Native FeModel\nHair/Tail + 5 Capsules"]
    Phys -->|"6. qa_four_pose_render.py"| QA["5-Pose Textured\nVisual QA PNGs"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk (Client+Server)\ncustom_textures.vpk (Client)"]
```

---

## Repository Layout

| Path | Description |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | 12-chapter engineering specification covering coordinates, bones, gloves, hip/leg math, shaders, FeModel physics, and QA |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | Red-line visual acceptance criteria and troubleshooting table for offline renders |
| `configs/character.example.json` | Schema-complete character configuration template |
| `tools/extract_cs2_skeleton_ref.py` | Extracts 94-bone skeleton, attachments, hitboxes, and ragdoll physics from local CS2 |
| `tools/bone_classifier.py` | Multilingual (JP / CN / EN / VRM / UE4) bone classifier & constant-slope linear leg warp math |
| `tools/build_cs2_character.py` | Core Blender 4.2 PMX -> ModelDoc36 converter (rigging, BodyGroups, 5-tier PBR, UE4 normal decode, bare-arm hide) |
| `tools/refine_wrist_cuffs.py` | Exact `bmesh.utils.edge_split` 3P & 1P wrist-to-glove cuff stitcher (preserves `jiggle_*` bones) |
| `tools/refine_hip_and_wrist_weights.py` | Idempotent linear coaxial leg alignment, pivot-level outer-hip skinning, and 180° forearm `TiltTwist` weights |
| `tools/add_hair_accessory_jiggle.py` | Native Source 2 `FeModel` / `JiggleBone` softbody + 5 `ClothShapeCapsule` colliders |
| `tools/qa_four_pose_render.py` | Textured 5-pose EEVEE Next visual QA renderer (including gloved hands & 1P look-down) |
| `tools/verify_vmdl.py` | Automated `.vmdl_c` binary QA verifier & orphan `.vtex_c` scanner |
| `tools/vpk_pack.py` | Deterministic single-file VPK v2 packer/verifier with Client/Server layered splitting |
| `tests/test_pure_python_tools.py` | Zero-Blender unit tests for bone classification, VPK round-trips, KV3 parsing, and config validation |

---

## Running Unit Tests

Verify all pure-Python modules offline without launching Blender or CS2:

```powershell
python -B tests/test_pure_python_tools.py
```

---

## License

Released under the [MIT + No Capture License (MITNC-1.1)](./LICENSE) (`SPDX-License-Identifier: LicenseRef-MITNC-1.1`, Source-Available License; upstream spec: [the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)).

MIT-style rights (including commercial use, modification, forks, and redistribution) are free for everyone except Excluded Parties under Section 2 of the license.
