#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
Unit tests for all pure-Python modules (zero Blender dependency):
  - bone_classifier.py (JP/CN/EN/VRM/UE4 disambiguation & linear coaxial leg math)
  - vpk_pack.py (VPK v2 deterministic packing, extensionless/dotfile entries, tamper checks, layered split)
  - extract_cs2_skeleton_ref.py (quaternion math, comment-aware KV3 parser, non-topological bone order)
  - verify_vmdl.py (balanced capsule counting)
  - configs/character.example.json (schema & repo-root relative path resolution check)
"""
from __future__ import annotations

import json
import math
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import bone_classifier as bc
import extract_cs2_skeleton_ref as ext
import verify_vmdl as vv
import vpk_pack as vp


class BoneClassifierTests(unittest.TestCase):
    def test_head_vs_cloth_opening_and_earring(self) -> None:
        self.assertEqual(bc.classify_mmd_to_cs2_bone("頭", "頭"), "head_0")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("Ctr_R_Earring"), "head_0")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("口"), "head_0")
        # Clothing openings containing '口' must NOT match head_0
        for opening in ("袖口1.L", "领口.R", "胸口饰", "裙口_01"):
            self.assertNotEqual(bc.classify_mmd_to_cs2_bone(opening), "head_0", f"Misclassified {opening}")

    def test_neck_vs_wrist_and_ankle(self) -> None:
        self.assertEqual(bc.classify_mmd_to_cs2_bone("首", "首"), "neck_0")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("手首.L", "左手首"), "hand_L")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("足首.R", "右足首"), "ankle_R")

    def test_arm_twist_pauldron_and_chinese_wrist_ornaments(self) -> None:
        self.assertEqual(bc.classify_mmd_to_cs2_bone("手捩1.L", "左手捩1"), "arm_lower_L")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("Bone_HandTwist_R"), "arm_lower_R")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("UpperArmTwist_L"), "arm_upper_L")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("腕甲.R"), "clavicle_R")
        # Chinese wrist ornaments must return None so they inherit parent forearm/wrist
        for orn in ("腕花.R", "腕带.L", "手腕饰.R"):
            self.assertIsNone(bc.classify_mmd_to_cs2_bone(orn), f"Expected None for {orn}")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("腕.L", "左腕"), "arm_upper_L")
        # Single-argument Japanese/Chinese side prefix must also resolve cleanly
        self.assertEqual(bc.classify_mmd_to_cs2_bone("左腕"), "arm_upper_L")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("右ひざ"), "leg_lower_R")

    def test_vrm_and_ue4_english_limb_names(self) -> None:
        # Must NOT mis-trigger _l / _r on substrings like _lower, _leg, _ring
        self.assertEqual(bc.classify_mmd_to_cs2_bone("J_Bip_R_LowerArm"), "arm_lower_R")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("Bip01_R_Leg"), "leg_upper_R")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("J_Bip_L_Ring1"), "hand_L")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("SK_R_LowerLeg"), "leg_lower_R")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("SK_L_UpperArm"), "arm_upper_L")

    def test_knee_helper_and_fingers(self) -> None:
        self.assertIsNone(bc.classify_mmd_to_cs2_bone("ひざ補助.L", "左ひざ補助"))
        self.assertEqual(bc.classify_mmd_to_cs2_bone("ひざ.R", "右ひざ"), "leg_lower_R")
        self.assertEqual(bc.classify_mmd_to_cs2_bone("人指１.L", "左人指１"), "hand_L")

    def test_linear_coaxial_leg_math(self) -> None:
        # Anchors must be exact and constant-slope between knee_z and crotch_z
        self.assertAlmostEqual(bc.linear_coaxial_warp_z(21.17, 42.5, 39.5), 21.17, places=6)
        self.assertAlmostEqual(bc.linear_coaxial_warp_z(42.5, 42.5, 39.5), 39.5, places=6)
        self.assertAlmostEqual(bc.linear_coaxial_warp_z(56.0, 42.5, 39.5), 56.0, places=6)
        z_mid = 0.5 * (21.17 + 42.5)
        self.assertAlmostEqual(bc.linear_coaxial_warp_z(z_mid, 42.5, 39.5), 0.5 * (21.17 + 39.5), places=6)


class VpkPackTests(unittest.TestCase):
    def test_roundtrip_extensionless_dotfile_and_tamper_detection(self) -> None:
        payload = {
            "agents/models/demo/demo.vmdl_c": b"VMDL_BINARY_SAMPLE_01",
            "materials/custom_agents/demo/mat_00.vmat_c": b"VMAT_SAMPLE",
            "materials/custom_agents/demo/tex_00.vtex_c": b"\x00\x01\x02\x03" * 256,
            "README": b"no extension root file",
            "resource/.keep": b"dotfile entry",
        }
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "test.vpk"
            vp.pack_vpk_v2(payload, out)
            decoded = vp.read_vpk_v2_entries(out)
            self.assertEqual(decoded, payload)

            # Windows backslash normalization
            win_out = pathlib.Path(td) / "win.vpk"
            vp.pack_vpk_v2({r"agents\models\demo\a.vmdl_c": b"abc"}, win_out)
            self.assertEqual(vp.read_vpk_v2_entries(win_out), {"agents/models/demo/a.vmdl_c": b"abc"})

            # Trailing bytes must fail strict size verification
            out_trail = pathlib.Path(td) / "trail.vpk"
            out_trail.write_bytes(out.read_bytes() + b"\x00")
            with self.assertRaises(ValueError):
                vp.read_vpk_v2_entries(out_trail)

            # Flip 1 byte in data payload -> must fail MD5/CRC verification
            raw = bytearray(out.read_bytes())
            raw[-50] ^= 0xFF
            out.write_bytes(bytes(raw))
            with self.assertRaises(ValueError):
                vp.read_vpk_v2_entries(out)

    def test_layered_classification(self) -> None:
        self.assertEqual(vp.classify_layered_vpk("agents/models/a/a.vmdl_c"), "custom_core.vpk")
        self.assertEqual(vp.classify_layered_vpk("materials/custom_agents/a/m.vmat_c"), "custom_core.vpk")
        self.assertEqual(vp.classify_layered_vpk("materials/custom_agents/a/t.vtex_c"), "custom_textures.vpk")
        self.assertEqual(vp.classify_layered_vpk("characters/models/shared/arms/bare_arms/materials/bare_arm_44.vmat_c"), "custom_textures.vpk")


class RefExtractorAndVerifierTests(unittest.TestCase):
    def test_quat_rotation(self) -> None:
        q = [0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4)]
        out = ext.quat_rotate_vec(q, [1.0, 0.0, 0.0])
        self.assertAlmostEqual(out[0], 0.0, places=5)
        self.assertAlmostEqual(out[1], 1.0, places=5)
        self.assertAlmostEqual(out[2], 0.0, places=5)

    def test_extract_balanced_skips_kv3_comments_and_strings(self) -> None:
        sample = '''
        root = {
            // comment with stray } and "quote
            /* block comment with [ and } */
            text = "string with } brace"
            nested = { a = 1 }
        }
        '''
        body, _ = ext.extract_balanced(sample, 0, "{", "}")
        self.assertIn("nested = { a = 1 }", body)

    def test_parse_skeleton_non_topological_parent_order(self) -> None:
        # Child bone appears at index 0 referencing parent at index 1
        data_kv3 = '''
        m_modelSkeleton = {
            m_boneName = [ "child", "root" ]
            m_nParent = [ 1, -1 ]
            m_bonePosParent = [ [ 0.0, 0.0, 10.0 ], [ 1.0, 2.0, 3.0 ] ]
            m_boneRotParent = [ [ 0.0, 0.0, 0.0, 1.0 ], [ 0.0, 0.0, 0.0, 1.0 ] ]
        }
        '''
        bones = ext.parse_skeleton_from_data(data_kv3)
        self.assertEqual(bones[0]["world_pos"], [1.0, 2.0, 13.0])
        self.assertEqual(bones[1]["world_pos"], [1.0, 2.0, 3.0])

    def test_count_tapered_capsules_at_end_of_block(self) -> None:
        phys = '''
        m_pFeModel = {
            m_TaperedCapsuleRigids = [
                { vSphere = [ [ 0, 0, 0 ], [ 0, 0, 1 ] ] },
                { vSphere = [ [ 1, 0, 0 ], [ 1, 0, 1 ] ] },
            ]
        }
        '''
        self.assertEqual(vv.count_tapered_capsules(phys), 2)

    def test_example_config_valid_and_paths_resolve_to_repo_root(self) -> None:
        cfg_path = REPO_ROOT / "configs/character.example.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertIn("characters", cfg)
        self.assertGreaterEqual(len(cfg["characters"]), 1)
        self.assertIn("target_head_z_in", cfg["characters"][0])
        # Relative paths in configs/character.example.json must resolve to <repo>/work/...
        self.assertEqual((cfg_path.parent / cfg["ref_json"]).resolve(), (REPO_ROOT / "work/cs2_ref_data.json").resolve())
        self.assertEqual((cfg_path.parent / cfg["game_root"]).resolve(), (REPO_ROOT / "work/game/csgo_custom").resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
