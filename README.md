# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**An engineering handbook and automated Blender 4.2 LTS toolchain for bringing `.pmx` anime characters into Counter-Strike 2 natively — Source 2, AnimGraph2, ModelDoc36.**

> **Bring your own model. No game assets included.** This repository contains only automation scripts, configuration templates, unit tests, and documentation. There are no Valve binaries, no extracted CS2 assets, and no third-party models or textures; the skeleton reference is extracted from your own CS2 installation in Step 1.

---

## Why This Exists

A plain FBX conversion gets a `.pmx` model into CS2. Getting it to *hold up* is another matter. Source 2's character stack — `AnimGraph2`, `ModelDoc36`, and the 94-bone `worldmodel.vnmskel` — exposes every shortcut:

- a tall hat shrinks the entire body;
- wrists twist like candy wrappers during a 180° knife inspect;
- official gloves clip through, or reveal a bulky male forearm;
- a deep squat pinches the hips into an hourglass;
- translucent materials make your own legs vanish in first person.

This pipeline takes a raw `.pmx` file all the way to compiled, verified, VPK-packed Source 2 assets, and deals with each of these along the way:

1. **A faithful 94/94 skeleton.** Height is matched on the anatomical `head` bone (`67.80 in`) rather than the bounding box, so hats and hair no longer shrink the body. Shoulders stay locked so armpits don't tear, elbows and wrists land within `0.003 in`, and all 94 bones survive — including `wpnPivot`, 38 finger bones, and 8 `AnimConstraintTiltTwist` constraints.
2. **Works with official gloves.** The mesh is split into 4 native `first_or_third_person` BodyGroups, wrist cuffs are cut precisely along CS2's forearm axis with `bmesh.utils.edge_split`, and invisible `bare_arm_*.vmat` overrides hide the stock arms — without touching Valve's `glove_*.vmdl_c`.
3. **Deformation tested under stress.** Legs are aligned coaxially with a constant-slope linear warp, hips are skinned at the pivot level, and forearm roll is shared between Valve's `arm_lower_TWIST` / `TWIST1` bones. The result holds through a 20° Loadout stride, a 62° wide squat, and a full 180° weapon inspect.
4. **Materials and physics that belong in Source 2.** Identical material slots are merged losslessly into a 5-tier PBR setup and routed to the right shader (`csgo_character.vfx` or `csgo_complex.vfx`), with optional decoding of UE4-packed normal/metal maps. Hair, tails, and ribbons can optionally get native `FeModel` / `JiggleBone` softbody physics, held in place by 5 anatomical `ClothShapeCapsule` colliders.
5. **Checked before and after compiling.** Five textured high-stress poses — first-person look-down included — are rendered in Blender before anything is compiled. Afterwards, the `.vmdl_c` binaries are verified with `resourceinfo.exe`, and the output is split into a Client+Server core VPK and a Client-only texture VPK, cutting the server-side footprint by 80–88%.

---

## Who It's For

- **CS2 community server operators and Workshop creators** who want a repeatable, config-driven way to bring their own `.pmx` models into Source 2, without redoing rigging fixes by hand after every edit.
- **Source 2 / ModelDoc36 technical artists** looking for documented, verified specifics on AnimGraph2 rigs, TiltTwist constraints, glove cuff dimensions, shader rules, and `FeModel` jiggle setups.

---

## Requirements

- **Windows 10 / 11 (x64)**
- **Blender 4.2 LTS** with the **`mmd_tools`** add-on (either the legacy add-on or the Blender 4.2 extension `bl_ext.*.mmd_tools`)
- **Python 3.10+** — the pure-Python tools use only the standard library; nothing to `pip install`
- A local **Counter-Strike 2** installation, for `pak01_dir.vpk`, `resourceinfo.exe`, and `resourcecompiler.exe`

---

## Quick Start: Five Steps

Run every command from the **repository root**. Relative paths inside a config file are resolved against that file's own directory — which is why `configs/character.example.json` points to `../work/...`.

### Step 1 · Extract the CS2 skeleton reference (once)

Reads the official `ctm_sas` skeleton, attachments, hitboxes, and ragdoll physics straight from your CS2 installation:

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### Step 2 · Describe your character

Copy the template and point `"pmx"` at your model:

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

Then edit `configs/my_character.json`: `id`, `team`, `pmx`, and, as needed, `drop_materials`, `alpha_test_materials`, `translucent_materials`, `leg_rig.crotch_z`, `jiggle`, and so on.

### Step 3 · Run the Blender pipeline

```powershell
# 3.1 Core conversion: pose alignment, 94-bone skinning, 4 BodyGroup FBXs, 5-tier PBR .vmat/.tga, .vmdl
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 Precise bmesh edge_split wrist-to-glove cuffs (3P & 1P)
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 Linear coaxial legs, pivot-level hip skinning, 180° TiltTwist forearm weights
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4 (Optional) Native Source 2 FeModel hair/accessory JiggleBones + 5 ClothShapeCapsules
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> [!TIP]
> Every Blender script accepts `--only <id1,id2>`, so you can iterate on a single character without rebuilding the rest.

### Step 4 · Look before you compile

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

Compare the PNGs in `./work/qa_renders/<id>/` against [docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md):

- `01_loadout_stride.png` — 20° stride, shoulder TiltTwist
- `02_wide_squat_62.png` — 62° wide squat
- `03_wrist_inspect_180.png` — 180° axial wrist inspect
- `04_backlit_profile.png` — backlit leg silhouette, 50° head turn
- `05_firstperson_lookdown.png` — first-person look-down, legs solid

### Step 5 · Compile, verify, pack

Compile the `.vmat` and `.vmdl` sources in `./work/content/csgo_custom` into `./work/game/csgo_custom` with CS2's `resourcecompiler.exe`, then verify and pack:

```powershell
# Verify 94 core bones, 8 TiltTwist constraints, 4 BodyGroups, 373 kg ragdoll, FeModel, and zero orphan .vtex_c
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# Pack into layered Client+Server VPK v2 archives (CRC32 + 3× MD5 verified)
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## How It Fits Together

```mermaid
flowchart LR
    Ref["Local CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 bones · 19 hitboxes · 15 phys)"]
    PMX["Your PMX model\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 BodyGroup FBXs\n+ .vmdl + 5-tier PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["Precise edge_split\n3P/1P glove cuffs"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["Linear legs · pivot hip\nforearm TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py (opt)"| Phys["Native FeModel\nhair/tail + 5 capsules"]
    Phys -->|"6. qa_four_pose_render.py"| QA["5-pose textured\nvisual QA PNGs"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk (Client+Server)\ncustom_textures.vpk (Client)"]
```

---

## Repository Layout

| Path | What's inside |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | The 12-chapter engineering handbook: coordinates, bones, gloves, hip and leg math, shaders, FeModel physics, QA |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | Red-line visual acceptance criteria and a troubleshooting table for the offline renders |
| `configs/character.example.json` | Character config template covering every field |
| `tools/extract_cs2_skeleton_ref.py` | Extracts the 94-bone skeleton, attachments, hitboxes, and ragdoll physics from your CS2 install |
| `tools/bone_classifier.py` | Multilingual (JP / CN / EN / VRM / UE4) bone classifier and the constant-slope leg warp math |
| `tools/build_cs2_character.py` | The core Blender 4.2 PMX → ModelDoc36 converter: rigging, BodyGroups, 5-tier PBR, UE4 normal decoding, bare-arm hiding |
| `tools/refine_wrist_cuffs.py` | Precise `bmesh.utils.edge_split` wrist-to-glove cuffs for 3P and 1P (leaves `jiggle_*` bones intact) |
| `tools/refine_hip_and_wrist_weights.py` | Idempotent coaxial leg alignment, pivot-level outer-hip skinning, 180° forearm `TiltTwist` weights |
| `tools/add_hair_accessory_jiggle.py` | Native Source 2 `FeModel` / `JiggleBone` softbody with 5 `ClothShapeCapsule` colliders |
| `tools/qa_four_pose_render.py` | Textured 5-pose EEVEE Next QA renderer, gloved hands and first-person look-down included |
| `tools/verify_vmdl.py` | Automated `.vmdl_c` binary checks and orphan `.vtex_c` scanner |
| `tools/vpk_pack.py` | Deterministic single-file VPK v2 packer and verifier with Client/Server layering |
| `tests/test_pure_python_tools.py` | Blender-free unit tests for bone classification, VPK round-trips, KV3 parsing, and config validation |

---

## Running the Tests

The pure-Python modules can be tested offline, with no Blender or CS2 required:

```powershell
python -B tests/test_pure_python_tools.py
```

---

## License

Released under the [MIT + No Capture License (MITNC-1.1)](./LICENSE) (`SPDX-License-Identifier: LicenseRef-MITNC-1.1`), a source-available license; upstream text: [the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE).

Everyone receives MIT-style rights — commercial use, modification, forking, and redistribution — except the Excluded Parties defined in Section 2 of the license.
