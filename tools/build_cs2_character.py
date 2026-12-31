#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
build_cs2_character.py
Automated Blender 4.2 LTS -> Counter-Strike 2 (Source 2 / AnimGraph2 / ModelDoc36)
PMX character converter.

Produces:
  - 4 rigged BodyGroup submeshes (`thirdperson_body.fbx`, `thirdperson_default_gloves.fbx`,
    `firstperson_sleeves.fbx`, `firstperson_default_gloves_arms.fbx`) bound to the exact
    94-bone CS2 worldmodel skeleton (pre-rotated -90 deg Z to cancel Source 2 FBX import)
  - 5-tier PBR `.vmat` materials & TGA textures with lossless identical-signature slot merging
    (`csgo_character.vfx`, `csgo_complex.vfx` Alpha-Test / Translucent, optional UE4 normal/metal decode)
  - `slot_manifest.json` recording raw PMX -> merged CS2 material mappings
  - Full ModelDoc36 `.vmdl` (BoneMarkupList None, AnimGraph2List, NmSkeletonList, 4-choice
    first_or_third_person BodyGroup, 17 official attachments, 19 cstrike hitboxes, 15-body
    373 kg damped ragdoll physics, 8 Valve AnimConstraintTiltTwist constraints)
  - 12 invisible `bare_arm_*.vmat` overrides so Valve's untouched `glove_*.vmdl_c` renders cleanly

Usage:
  blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/character.example.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import re
import struct
import sys

import addon_utils
import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bone_classifier import (
    CLOTH_OPENING_WORDS,
    SKIRT_PHYS_KEYWORDS,
    classify_mmd_to_cs2_bone,
    smoothstep,
)

# Valve CS2 native arm tilt-twist constraints matching official agent skeletons.
# Cancels 100% of arm_upper axial roll at the deltoid (-1.0) and 50% at mid-bicep (-0.5),
# and distributes hand_L/R wrist rotation across arm_lower_TWIST (0.5) & TWIST1 (1.0).
VALVE_ARM_TWIST_CONSTRAINTS = [
    ("arm_upper_L_TWIST",  "arm_upper_L", -1.0, [  6.665432, 0.0, 0.0], [0.03915707, -0.062730186, 0.3438772,  0.93609834]),
    ("arm_upper_L_TWIST1", "arm_upper_L", -0.5, [  6.665432, 0.0, 0.0], [0.03915707, -0.062730186, 0.3438772,  0.93609834]),
    ("arm_upper_R_TWIST",  "arm_upper_R", -1.0, [ -6.665438, 0.0, 0.0], [0.03915707, -0.062730186, 0.3438772,  0.93609834]),
    ("arm_upper_R_TWIST1", "arm_upper_R", -0.5, [ -6.665438, 0.0, 0.0], [0.14064772, -0.30726,     0.16408151, 0.92676145]),
    ("arm_lower_L_TWIST",  "hand_L",       0.5, [ 11.486960, 0.0, 0.0], [0.684638,   -0.002527038, 0.03596654, 0.72799087]),
    ("arm_lower_L_TWIST1", "hand_L",       1.0, [ 11.486960, 0.0, 0.0], [0.684638,   -0.002527038, 0.03596654, 0.72799087]),
    ("arm_lower_R_TWIST",  "hand_R",       0.5, [-11.486992, 0.0, 0.0], [0.684638,   -0.002527038, 0.03596654, 0.72799087]),
    ("arm_lower_R_TWIST1", "hand_R",       1.0, [-11.486992, 0.0, 0.0], [0.684638,   -0.002527038, 0.03596654, 0.72799087]),
]

DEFAULT_DROP_SUBSTRINGS = (
    "武器", "weapon", "sword", "blade", "shield",
    "biaoq", "cheek", "blush", "颜+", "顔+",
    "漫符", "汗", "涙", "泪", "spa_h", "alp.png", "_fx",
)
DEFAULT_DROP_WORD_RE = re.compile(r"(?:^|[^a-z])(gun|emo)(?:[^a-z]|$)")

HAIR_HEAD_MAT_SUBSTRINGS = (
    "发", "髮", "髪", "hair", "bang", "耳", "帽", "头饰", "头巾", "頭巾",
    "发带", "颜", "顔", "脸", "face", "目", "eye", "眉", "睫", "舌",
    "齿", "齒", "牙", "nose", "白目", "眼白", "teeth", "目光",
)
HAIR_HEAD_MAT_WORD_RE = re.compile(r"(?:^|[^a-z])(ear|hat|lip)(?:[^a-z]|$)")
SKIN_EAR_WORD_RE = re.compile(r"(?:^|[^a-z])ear(?:[^a-z]|$)")


def is_default_drop_material(mname: str) -> bool:
    low = mname.lower()
    return any(k in low for k in DEFAULT_DROP_SUBSTRINGS) or bool(DEFAULT_DROP_WORD_RE.search(low))


def is_hair_head_material(mname: str) -> bool:
    low = mname.lower()
    if any(k in low or k in mname for k in HAIR_HEAD_MAT_SUBSTRINGS):
        return True
    if HAIR_HEAD_MAT_WORD_RE.search(low):
        return True
    if "口" in mname and not any(w in mname for w in CLOTH_OPENING_WORDS):
        return True
    return False


def enable_mmd_tools() -> str:
    """Enable mmd_tools in both legacy Blender addon and Blender 4.2+ Extensions (bl_ext.*) layouts."""
    candidates: list[str] = []
    for mod in addon_utils.modules():
        name = getattr(mod, "__name__", "")
        if name == "mmd_tools" or name.endswith(".mmd_tools"):
            candidates.append(name)
    if not candidates:
        candidates = ["mmd_tools", "bl_ext.blender_org.mmd_tools", "bl_ext.user_default.mmd_tools"]

    for mod_name in candidates:
        try:
            addon_utils.enable(mod_name, default_set=True)
            if hasattr(bpy.ops, "mmd_tools") and hasattr(bpy.ops.mmd_tools, "import_model"):
                return mod_name
        except Exception:
            continue
    raise RuntimeError(
        "Blender add-on 'mmd_tools' is not installed or could not be enabled "
        "(searched legacy 'mmd_tools' and Blender 4.2 Extensions 'bl_ext.*.mmd_tools')."
    )

PBR_TIERS = {
    "matte_fabric":            {"rough": "shared_rough_fabric.tga", "metal": 0.00, "ao_mask": 0.45},
    "silky_skin":              {"rough": "shared_rough_skin.tga",   "metal": 0.00, "ao_mask": 0.32},
    "hair_silk":               {"rough": "shared_rough_hair.tga",   "metal": 0.00, "ao_mask": 0.42},
    "satin_stockings_leather": {"rough": "shared_rough_satin.tga",  "metal": 0.00, "ao_mask": 0.45},
    "metallic_trim":           {"rough": "shared_rough_metal.tga",  "metal": 0.75, "ao_mask": 0.55},
}


def xyzw_to_quat(q: list[float]) -> Quaternion:
    return Quaternion((q[3], q[0], q[1], q[2]))


def quat_xyzw_to_source_euler_deg(q_xyzw: list[float]) -> list[float]:
    """Convert Source 2 XYZW quaternion to QAngle [pitch, yaw, roll] in degrees."""
    q = xyzw_to_quat(q_xyzw).normalized()
    m = q.to_matrix()
    f0, f1, f2 = m[0][0], m[1][0], m[2][0]
    xy_dist = math.sqrt(f0 * f0 + f1 * f1)
    if xy_dist > 1e-5:
        yaw = math.degrees(math.atan2(f1, f0))
        pitch = math.degrees(math.atan2(-f2, xy_dist))
        roll = math.degrees(math.atan2(m[2][1], m[2][2]))
    else:
        yaw = math.degrees(math.atan2(-m[0][1], m[1][1]))
        pitch = math.degrees(math.atan2(-f2, xy_dist))
        roll = 0.0
    return [round(pitch, 5), round(yaw, 5), round(roll, 5)]


def classify_pbr_tier(orig_name: str, cfg: dict) -> str:
    """Assign each PMX material to a 5-tier PBR roughness/metalness profile."""
    low = orig_name.lower()
    if any(k in orig_name or k in low for k in (
        "金属", "金屬", "铁", "鐵", "耳环", "耳環", "珠宝", "珠寶", "头饰金", "头饰",
        "饰品2", "铭牌", "眼鏡", "眼镜", "led", "珍珠", "穗珠", "链", "鏈", "裙饰",
    )) or orig_name in {"饰"}:
        return "metallic_trim"

    if any(k in orig_name or k in low for k in ("髪", "髮", "hair", "bang", "头发", "前发", "侧发")) or orig_name == "发":
        return "hair_silk"

    if orig_name in set(cfg.get("silky_skin_materials", [])):
        return "silky_skin"
    if (
        any(k in orig_name or k in low for k in ("肌", "皮肤", "皮膚", "颜", "顔", "脸", "face", "nose"))
        or bool(SKIN_EAR_WORD_RE.search(low))
        or orig_name in {"首", "手"}
    ):
        return "silky_skin"

    if any(k in orig_name or k in low for k in (
        "皮裤", "皮带", "皮鞋", "leather", "鞋", "袜", "襪", "黑丝", "腿环", "腿環", "腿带",
        "目", "eye", "目光", "外套透明",
    )) or orig_name in set(cfg.get("glossy_materials", [])):
        return "satin_stockings_leather"

    return "matte_fabric"


def resolve_ue4_normal_path(cfg: dict, pmx_path: str, src_tex_path: str) -> str:
    rules = cfg.get("ue4_normal_rules", [])
    if not rules or not src_tex_path:
        return ""
    bn = os.path.basename(src_tex_path).lower()
    pmx_dir = pathlib.Path(pmx_path).parent
    for rule in rules:
        kw, rel = rule[0], rule[1]
        if kw.lower() in bn:
            cand = pmx_dir / rel
            if cand.is_file():
                return str(cand)
    return ""


def find_mmd_bone(arm_obj, candidates: list[str]):
    for c in candidates:
        if c in arm_obj.pose.bones:
            return arm_obj.pose.bones[c]
    for pb in arm_obj.pose.bones:
        mmd_b = getattr(pb, "mmd_bone", None)
        nj = getattr(mmd_b, "name_j", "") if mmd_b else ""
        if nj in candidates:
            return pb
    return None


def apply_world_bone_rot(arm_obj, pb, axis_world, deg: float) -> None:
    if pb is None or abs(deg) < 1e-4:
        return
    bpy.context.view_layer.update()
    mw = arm_obj.matrix_world
    mwi = mw.inverted()
    orig_w = mw @ pb.matrix
    pos = orig_w.translation.copy()
    q = Quaternion(Vector(axis_world).normalized(), math.radians(deg))
    new_rot = q.to_matrix() @ orig_w.to_3x3()
    pb.matrix = mwi @ (Matrix.Translation(pos) @ new_rot.to_4x4())
    bpy.context.view_layer.update()


def align_neck_pivot_to_cs2(arm_obj, root_obj, cs2_by_name: dict) -> None:
    """Align MMD neck pivot coaxially onto CS2 neck_0.x (-3.09 in) before arm fitting."""
    pb_up = find_mmd_bone(arm_obj, ["上半身", "spine", "Spine", "spine_01", "J_Bip_C_Spine"])
    pb_up2 = find_mmd_bone(arm_obj, ["上半身2", "上半身２", "chest", "Chest", "UpperChest", "J_Bip_C_Chest"])
    pb_nk = find_mmd_bone(arm_obj, ["首", "neck", "Neck", "neck_01", "J_Bip_C_Neck"])
    pb_hd = find_mmd_bone(arm_obj, ["頭", "头", "head", "Head", "J_Bip_C_Head"])
    if not (pb_nk and pb_hd):
        return
    target_nk_x = cs2_by_name["neck_0"]["world_pos"][0]
    cur_nk_x = (arm_obj.matrix_world @ pb_nk.head).x
    deficit = target_nk_x - cur_nk_x
    if deficit > 0.15:
        root_shift = min(0.55, deficit * 0.30)
        root_obj.location.x += root_shift
        bpy.context.view_layer.update()
        rem = target_nk_x - (arm_obj.matrix_world @ pb_nk.head).x
        pivot_ref = pb_up2 if pb_up2 is not None else pb_up
        lever = max(8.0, (arm_obj.matrix_world @ pb_nk.head).z - (arm_obj.matrix_world @ pivot_ref.head).z) if pivot_ref else 10.0
        total_deg = min(9.5, math.degrees(math.asin(min(0.45, max(0.0, rem / (lever + 3.5))))))
        if pb_up and pb_up2:
            apply_world_bone_rot(arm_obj, pb_up, (0, 1, 0), total_deg * 0.40)
            apply_world_bone_rot(arm_obj, pb_up2, (0, 1, 0), total_deg * 0.60)
        elif pivot_ref:
            apply_world_bone_rot(arm_obj, pivot_ref, (0, 1, 0), total_deg)
        apply_world_bone_rot(arm_obj, pb_nk, (0, 1, 0), -total_deg * 0.72)
        apply_world_bone_rot(arm_obj, pb_hd, (0, 1, 0), -total_deg * 0.28)
        bpy.context.view_layer.update()
    nk_after = arm_obj.matrix_world @ pb_nk.head
    print(f"  [NeckAlign] nk_x: {cur_nk_x:.2f} -> {nk_after.x:.2f} (CS2={target_nk_x:.2f}, err={nk_after.x - target_nk_x:+.2f} in)")


def align_pose_bone_direction(arm_obj, pb, child_pb, target_world_dir: Vector, max_deg: float = 48.0) -> None:
    if pb is None or child_pb is None:
        return
    bpy.context.view_layer.update()
    mw = arm_obj.matrix_world
    p0 = mw @ pb.head
    p1 = mw @ child_pb.head
    cur = p1 - p0
    if cur.length < 1e-5 or target_world_dir.length < 1e-5:
        return
    cur.normalize()
    tgt = target_world_dir.normalized()
    q_world = cur.rotation_difference(tgt)
    if q_world.angle > math.radians(max_deg):
        q_world = Quaternion(q_world.axis, math.radians(max_deg))
    old_w = mw @ pb.matrix
    new_w = Matrix.Translation(old_w.translation) @ (q_world.to_matrix() @ old_w.to_3x3()).to_4x4()
    pb.matrix = mw.inverted() @ new_w
    bpy.context.view_layer.update()


def fit_arm_and_hand_to_cs2(arm_obj, side_jp: str, side_en: str, cs2_by_name: dict, elbow_inward_n: float = 0.0):
    """
    Fit upper arm -> forearm -> wrist -> fingers onto CS2 pivots WITHOUT translating the shoulder
    (shoulder=LOCKED prevents torso/shoulder detachment while landing wrists at 0.0000 in error).
    """
    upper_cands = [f"腕.{side_en}", f"{side_jp}腕", f"upper_arm.{side_en}", f"UpperArm_{side_en}", f"J_Bip_{side_en}_UpperArm", f"arm_upper_{side_en}"]
    lower_cands = [f"ひじ.{side_en}", f"{side_jp}ひじ", f"肘.{side_en}", f"{side_jp}肘", f"lower_arm.{side_en}", f"LowerArm_{side_en}", f"ForeArm_{side_en}", f"J_Bip_{side_en}_LowerArm", f"arm_lower_{side_en}"]
    hand_cands = [f"手首.{side_en}", f"{side_jp}手首", f"手腕.{side_en}", f"hand.{side_en}", f"Hand_{side_en}", f"Wrist_{side_en}", f"J_Bip_{side_en}_Hand", f"hand_{side_en}"]
    pb_upper = find_mmd_bone(arm_obj, upper_cands)
    pb_lower = find_mmd_bone(arm_obj, lower_cands)
    pb_hand = find_mmd_bone(arm_obj, hand_cands)
    if not (pb_upper and pb_lower and pb_hand):
        return None

    upper_name, lower_name, hand_name = pb_upper.name, pb_lower.name, pb_hand.name
    arm_chain_names = set()
    for leaf_name in (lower_name, hand_name):
        cur = arm_obj.data.bones.get(leaf_name)
        while cur is not None:
            arm_chain_names.add(cur.name)
            if cur.name == upper_name:
                break
            cur = cur.parent

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    for bname in (upper_name, lower_name, hand_name):
        eb = arm_obj.data.edit_bones[bname]
        eb.inherit_scale = "NONE"
        for ch in eb.children:
            if ch.name not in arm_chain_names:
                ch.inherit_scale = "NONE"
    bpy.ops.object.mode_set(mode="POSE")
    bpy.context.view_layer.update()

    # Re-fetch PoseBone references safely after leaving EDIT mode
    pb_upper = arm_obj.pose.bones[upper_name]
    pb_lower = arm_obj.pose.bones[lower_name]
    pb_hand = arm_obj.pose.bones[hand_name]

    mw = arm_obj.matrix_world
    mwi = mw.inverted()
    sgn = 1.0 if side_en == "L" else -1.0
    tgt_lower = Vector(cs2_by_name[f"arm_lower_{side_en}"]["world_pos"])
    if abs(elbow_inward_n) > 1e-4:
        tgt_lower = tgt_lower + Vector((0.0, sgn * 0.764 * elbow_inward_n, 0.638 * elbow_inward_n))
    tgt_hand = Vector(cs2_by_name[f"hand_{side_en}"]["world_pos"])

    for pb, child, tgt, max_sc in ((pb_upper, pb_lower, tgt_lower, 1.30), (pb_lower, pb_hand, tgt_hand, 1.22)):
        p0 = mw @ pb.head
        p1 = mw @ child.head
        cur_v = p1 - p0
        tgt_v = tgt - p0
        if cur_v.length > 1e-4 and tgt_v.length > 1e-4:
            q = cur_v.normalized().rotation_difference(tgt_v.normalized())
            ow = mw @ pb.matrix
            pb.matrix = mwi @ (Matrix.Translation(p0) @ (q.to_matrix() @ ow.to_3x3()).to_4x4())
            ax_scale = max(0.85, min(max_sc, tgt_v.length / cur_v.length))
            pb.scale = (1.0, ax_scale, 1.0)
            bpy.context.view_layer.update()

    pb_mid1 = find_mmd_bone(arm_obj, [f"中指１.{side_en}", f"{side_jp}中指１"])
    pb_idx1 = find_mmd_bone(arm_obj, [f"人指１.{side_en}", f"{side_jp}人指１"])
    pb_pnk1 = find_mmd_bone(arm_obj, [f"小指１.{side_en}", f"{side_jp}小指１"])
    h0 = mw @ pb_hand.head
    if pb_mid1 is not None:
        cur_fwd = (mw @ pb_mid1.head) - h0
        tgt_fwd = Vector(cs2_by_name[f"finger_middle_0_{side_en}"]["world_pos"]) - tgt_hand
        if cur_fwd.length > 1e-4 and tgt_fwd.length > 1e-4:
            tgt_fwd_n = tgt_fwd.normalized()
            q1 = cur_fwd.normalized().rotation_difference(tgt_fwd_n)
            ow_h = mw @ pb_hand.matrix
            pb_hand.matrix = mwi @ (Matrix.Translation(h0) @ (q1.to_matrix() @ ow_h.to_3x3()).to_4x4())
            bpy.context.view_layer.update()
            if pb_idx1 is not None and pb_pnk1 is not None:
                cur_lat = (mw @ pb_idx1.head) - (mw @ pb_pnk1.head)
                tgt_lat = Vector(cs2_by_name[f"finger_index_0_{side_en}"]["world_pos"]) - Vector(cs2_by_name[f"finger_pinky_0_{side_en}"]["world_pos"])
                cp = cur_lat - tgt_fwd_n * cur_lat.dot(tgt_fwd_n)
                tp = tgt_lat - tgt_fwd_n * tgt_lat.dot(tgt_fwd_n)
                if cp.length > 1e-4 and tp.length > 1e-4:
                    q2 = cp.normalized().rotation_difference(tp.normalized())
                    ow_h2 = mw @ pb_hand.matrix
                    pb_hand.matrix = mwi @ (Matrix.Translation(h0) @ (q2.to_matrix() @ ow_h2.to_3x3()).to_4x4())
                    bpy.context.view_layer.update()
    pb_hand.scale = (1.06, 1.06, 1.06)
    bpy.context.view_layer.update()

    for jp_f, cs_f in (("人指", "finger_index"), ("中指", "finger_middle"), ("薬指", "finger_ring"), ("小指", "finger_pinky")):
        f1 = find_mmd_bone(arm_obj, [f"{jp_f}１.{side_en}", f"{side_jp}{jp_f}１"])
        f2 = find_mmd_bone(arm_obj, [f"{jp_f}２.{side_en}", f"{side_jp}{jp_f}２"])
        f3 = find_mmd_bone(arm_obj, [f"{jp_f}３.{side_en}", f"{side_jp}{jp_f}３"])
        d01 = Vector(cs2_by_name[f"{cs_f}_1_{side_en}"]["world_pos"]) - Vector(cs2_by_name[f"{cs_f}_0_{side_en}"]["world_pos"])
        d12 = Vector(cs2_by_name[f"{cs_f}_2_{side_en}"]["world_pos"]) - Vector(cs2_by_name[f"{cs_f}_1_{side_en}"]["world_pos"])
        align_pose_bone_direction(arm_obj, f1, f2, d01, max_deg=26.0)
        align_pose_bone_direction(arm_obj, f2, f3, d12, max_deg=28.0)

    elb_err = ((mw @ pb_lower.head) - tgt_lower).length
    wri_err = ((mw @ pb_hand.head) - tgt_hand).length
    print(f"  [ArmFit {side_en}] shoulder=LOCKED, elbow_err={elb_err:.4f} in, wrist_err={wri_err:.4f} in")
    return (mw @ pb_upper.head).copy(), (mw @ pb_lower.head).copy(), (mw @ pb_hand.head).copy()


def fit_legs_to_cs2(arm_obj, cs2_by_name: dict) -> None:
    """Coaxially align anatomical knees & ankles onto CS2 leg_lower (Z=21.17) and ankle (Z=4.33)."""
    for pb in arm_obj.pose.bones:
        for con in pb.constraints:
            if con.type == "IK":
                con.mute = True

    bpy.context.view_layer.objects.active = arm_obj
    bpy.context.view_layer.update()
    mw = arm_obj.matrix_world
    mwi = mw.inverted()

    for side_jp, side_en, sgn in (("左", "L", 1.0), ("右", "R", -1.0)):
        hip_cands = [f"足.{side_en}", f"{side_jp}足", f"thigh.{side_en}", f"UpperLeg_{side_en}", f"J_Bip_{side_en}_UpperLeg", f"leg_upper_{side_en}"]
        knee_cands = [f"ひざ.{side_en}", f"{side_jp}ひざ", f"膝.{side_en}", f"{side_jp}膝", f"shin.{side_en}", f"LowerLeg_{side_en}", f"J_Bip_{side_en}_LowerLeg", f"leg_lower_{side_en}"]
        ankle_cands = [f"足首.{side_en}", f"{side_jp}足首", f"脚踝.{side_en}", f"foot.{side_en}", f"Foot_{side_en}", f"Ankle_{side_en}", f"J_Bip_{side_en}_Foot", f"ankle_{side_en}"]
        pb_hip = find_mmd_bone(arm_obj, hip_cands)
        pb_knee = find_mmd_bone(arm_obj, knee_cands)
        pb_ankle = find_mmd_bone(arm_obj, ankle_cands)
        pb_hip_d = find_mmd_bone(arm_obj, [f"足D.{side_en}", f"{side_jp}足D"])
        pb_knee_d = find_mmd_bone(arm_obj, [f"ひざD.{side_en}", f"{side_jp}ひざD"])
        pb_ankle_d = find_mmd_bone(arm_obj, [f"足首D.{side_en}", f"{side_jp}足首D"])
        if not (pb_hip and pb_knee and pb_ankle):
            continue

        leg_chain = {b.name for b in (pb_hip, pb_knee, pb_ankle, pb_hip_d, pb_knee_d, pb_ankle_d) if b is not None}
        bpy.ops.object.mode_set(mode="EDIT")
        for bname in leg_chain:
            eb = arm_obj.data.edit_bones.get(bname)
            if eb is None:
                continue
            eb.inherit_scale = "NONE"
            for ch in eb.children:
                if ch.name not in leg_chain:
                    ch.inherit_scale = "NONE"
        bpy.ops.object.mode_set(mode="POSE")
        bpy.context.view_layer.update()

        pb_hip = find_mmd_bone(arm_obj, hip_cands)
        pb_knee = find_mmd_bone(arm_obj, knee_cands)
        pb_ankle = find_mmd_bone(arm_obj, ankle_cands)
        pb_hip_d = find_mmd_bone(arm_obj, [f"足D.{side_en}", f"{side_jp}足D"])
        pb_knee_d = find_mmd_bone(arm_obj, [f"ひざD.{side_en}", f"{side_jp}ひざD"])
        pb_ankle_d = find_mmd_bone(arm_obj, [f"足首D.{side_en}", f"{side_jp}足首D"])
        ref_knee = pb_knee_d if pb_knee_d else pb_knee
        ref_ankle = pb_ankle_d if pb_ankle_d else pb_ankle

        def rotate_leg_pair(primary_pb, d_pb, child_ref_pb, tgt_pt: Vector, allow_scale: bool = True, max_sc: float = 1.10):
            bpy.context.view_layer.update()
            p0 = mw @ (d_pb.head if d_pb else primary_pb.head)
            p1 = mw @ child_ref_pb.head
            cur_v = p1 - p0
            tgt_v = tgt_pt - p0
            if cur_v.length < 1e-4 or tgt_v.length < 1e-4:
                return Quaternion((1, 0, 0, 0))
            q = cur_v.normalized().rotation_difference(tgt_v.normalized())
            if q.angle > math.radians(18.0):
                q = Quaternion(q.axis, math.radians(18.0))
            ow = mw @ primary_pb.matrix
            primary_pb.matrix = mwi @ (Matrix.Translation(ow.translation) @ (q.to_matrix() @ ow.to_3x3()).to_4x4())
            ax_sc = max(0.92, min(max_sc, tgt_v.length / cur_v.length)) if allow_scale else 1.0
            primary_pb.scale = (1.0, ax_sc, 1.0)
            bpy.context.view_layer.update()
            if d_pb is not None:
                p1_after = mw @ child_ref_pb.head
                if (p1_after - p1).length < 0.05 * max(0.5, (tgt_pt - p1).length):
                    ow_d = mw @ d_pb.matrix
                    d_pb.matrix = mwi @ (Matrix.Translation(ow_d.translation) @ (q.to_matrix() @ ow_d.to_3x3()).to_4x4())
                d_pb.scale = (1.0, ax_sc, 1.0)
                bpy.context.view_layer.update()
            return q

        cs2_knee = Vector(cs2_by_name[f"leg_lower_{side_en}"]["world_pos"])
        cs2_ankle = Vector(cs2_by_name[f"ankle_{side_en}"]["world_pos"])
        p_knee0 = mw @ ref_knee.head
        tgt_knee_y = sgn * max(3.3, min(4.8, abs(p_knee0.y * 0.55 + cs2_knee.y * 0.45)))
        tgt_knee = Vector((cs2_knee.x + 1.10, tgt_knee_y, cs2_knee.z))

        q_hip = rotate_leg_pair(pb_hip, pb_hip_d, ref_knee, tgt_knee, allow_scale=True, max_sc=1.10)
        p_knee1 = mw @ ref_knee.head
        tgt_ankle = Vector((cs2_ankle.x, p_knee1.y, cs2_ankle.z))
        q_knee = rotate_leg_pair(pb_knee, pb_knee_d, ref_ankle, tgt_ankle, allow_scale=False)

        # Guard against both COPY_ROTATION and mmd_additional_rotation (TRANSFORM) constraints on D-bones.
        q_foot_inv = (q_knee @ q_hip).inverted()
        for ab in (pb_ankle, pb_ankle_d):
            if ab is None:
                continue
            if ab == pb_ankle_d and any(
                c.type in ("COPY_ROTATION", "TRANSFORM", "COPY_TRANSFORMS") and not c.mute
                for c in ab.constraints
            ):
                continue
            ow_a = mw @ ab.matrix
            ab.matrix = mwi @ (Matrix.Translation(ow_a.translation) @ (q_foot_inv.to_matrix() @ ow_a.to_3x3()).to_4x4())
        bpy.context.view_layer.update()

        k_fin = mw @ ref_knee.head
        a_fin = mw @ ref_ankle.head
        print(f"  [LegFit {side_en}] knee=({k_fin.x:+.2f}, {k_fin.z:.2f}) ankle=({a_fin.x:+.2f}, {a_fin.z:.2f})")


def sculpt_arms_for_glove_cuffs(
    baked_mesh,
    baked_arm_pts: dict,
    cs2_by_name: dict,
    cape_vert_mask: np.ndarray,
    exclude_vert_mask: np.ndarray,
    gloved_excl_mask: np.ndarray,
    slim_mid_arm_max_r: float = 1.46,
    max_wrist_cuff_r: float = 1.16,
) -> None:
    """Slim baggy mid-forearm sleeves, coaxially align wrist+hand onto CS2 arm_lower->hand axis, and tuck cuff rim."""
    adjusted = 0
    for side in ("L", "R"):
        p_sh, p_elb, p_wri = baked_arm_pts[side]
        u_seg = p_elb - p_sh
        u_len = u_seg.length
        u_ax = u_seg / u_len
        f_seg = p_wri - p_elb
        f_len = f_seg.length
        f_ax = f_seg / f_len

        cs2_pl = Vector(cs2_by_name[f"arm_lower_{side}"]["world_pos"])
        cs2_ph = Vector(cs2_by_name[f"hand_{side}"]["world_pos"])
        cs2_seg = cs2_ph - cs2_pl
        cs2_len = cs2_seg.length
        cs2_ax = cs2_seg / cs2_len

        for vi, v in enumerate(baked_mesh.vertices):
            if cape_vert_mask[vi] or exclude_vert_mask[vi]:
                continue
            d = v.co - p_elb
            proj = d.dot(f_ax)
            s = proj / f_len
            if -0.18 <= s <= 0.78:
                rv = d - f_ax * proj
                rad = rv.length
                if slim_mid_arm_max_r < rad < 3.60:
                    w_slim = smoothstep(-0.18, 0.08, s) * (1.0 - smoothstep(0.55, 0.78, s))
                    target_r = slim_mid_arm_max_r + 0.35 * (rad - slim_mid_arm_max_r)
                    new_rad = rad * (1.0 - 0.65 * w_slim) + target_r * (0.65 * w_slim)
                    if abs(new_rad - rad) > 1e-4:
                        v.co = p_elb + f_ax * proj + rv * (new_rad / rad)
                        adjusted += 1
                        continue
            du = v.co - p_sh
            proju = du.dot(u_ax)
            tu = proju / u_len
            if 0.45 <= tu <= 0.95:
                rvu = du - u_ax * proju
                ru = rvu.length
                if slim_mid_arm_max_r + 0.12 < ru < 3.40:
                    ws = smoothstep(0.45, 0.75, tu) * (1.0 - smoothstep(0.85, 0.98, tu))
                    tr = (slim_mid_arm_max_r + 0.10) + 0.40 * (ru - (slim_mid_arm_max_r + 0.10))
                    nru = ru * (1.0 - 0.55 * ws) + tr * (0.55 * ws)
                    if abs(nru - ru) > 1e-4:
                        v.co = p_sh + u_ax * proju + rvu * (nru / ru)
                        adjusted += 1

        wrist_offs = []
        for vi, v in enumerate(baked_mesh.vertices):
            if cape_vert_mask[vi] or gloved_excl_mask[vi]:
                continue
            dc = v.co - cs2_pl
            sc = dc.dot(cs2_ax) / cs2_len
            rv = dc - cs2_ax * dc.dot(cs2_ax)
            if 0.84 <= sc <= 0.98 and rv.length < 3.4:
                wrist_offs.append(rv)
        delta_off = (sum(wrist_offs, Vector()) / len(wrist_offs)) if len(wrist_offs) >= 8 else Vector()
        if delta_off.length > 1.85:
            delta_off = delta_off.normalized() * 1.85

        recentered = 0
        for vi, v in enumerate(baked_mesh.vertices):
            if cape_vert_mask[vi]:
                continue
            dc = v.co - cs2_pl
            projc = dc.dot(cs2_ax)
            sc = projc / cs2_len
            rv = dc - cs2_ax * projc
            if sc >= 0.48 and rv.length < 5.2:
                if delta_off.length > 0.02:
                    v.co = v.co - delta_off * smoothstep(0.48, 0.85, sc)
                    recentered += 1
                if (not gloved_excl_mask[vi]) and (not exclude_vert_mask[vi]) and 0.76 <= sc <= 1.03:
                    dc2 = v.co - cs2_pl
                    p2 = dc2.dot(cs2_ax)
                    rv2 = dc2 - cs2_ax * p2
                    r2 = rv2.length
                    if max_wrist_cuff_r < r2 < 2.65:
                        w_in = smoothstep(0.76, 0.88, sc) * (1.0 - smoothstep(0.95, 1.03, sc))
                        if w_in > 1e-4:
                            nr2 = r2 * (1.0 - w_in) + max_wrist_cuff_r * w_in
                            v.co = cs2_pl + cs2_ax * p2 + rv2 * (nr2 / r2)
                            adjusted += 1
        print(f"  [WristAlign {side}] offset={delta_off.length:.3f} in -> 0.000 in ({recentered} verts recentered)")
    baked_mesh.update()


def sculpt_shoulders(baked_mesh, W: np.ndarray, bone_to_idx: dict, cape_vert_mask: np.ndarray,
                     tuck_y: float = -0.35, tuck_z: float = -0.55) -> None:
    if abs(tuck_y) < 1e-4 and abs(tuck_z) < 1e-4:
        return
    head_i = bone_to_idx["head_0"]
    neck_i = bone_to_idx["neck_0"]
    moved = 0
    for vi, v in enumerate(baked_mesh.vertices):
        if cape_vert_mask[vi] or (W[vi, head_i] + W[vi, neck_i]) >= 0.15:
            continue
        if v.co.z <= 51.5 or v.co.z >= 66.0:
            continue
        y_abs = abs(v.co.y)
        if y_abs <= 4.1 or y_abs >= 14.3:
            continue
        sgn = 1.0 if v.co.y >= 0.0 else -1.0
        env = smoothstep(4.1, 6.7, y_abs) * (1.0 - smoothstep(8.2, 14.2, y_abs)) * smoothstep(52.0, 57.2, v.co.z)
        if env > 1e-4:
            v.co.y += sgn * tuck_y * env
            v.co.z += tuck_z * env
            moved += 1
    baked_mesh.update()
    print(f"  [ShoulderSculpt] Tucked {moved} verts (tuck_y={tuck_y:+.2f}, tuck_z={tuck_z:+.2f})")


def weld_coincident_seam_weights(baked_mesh, W: np.ndarray, cape_vert_mask: np.ndarray,
                                 sp3_i: int, neck_i: int, head_i: int) -> None:
    """Spatially average weights across coincident unwelded material/UV seam vertices."""
    def weld_subset(indices: list[int], tol: float) -> int:
        if len(indices) < 2:
            return 0
        kd = KDTree(len(indices))
        for i, vi in enumerate(indices):
            kd.insert(baked_mesh.vertices[vi].co, i)
        kd.balance()
        parent = list(range(len(indices)))

        def find(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for i, vi in enumerate(indices):
            for _co, j, _dist in kd.find_range(baked_mesh.vertices[vi].co, tol):
                if j > i:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
        groups: dict[int, list[int]] = {}
        for i in range(len(indices)):
            groups.setdefault(find(i), []).append(indices[i])
        welded = 0
        for grp in groups.values():
            if len(grp) < 2:
                continue
            avg = np.mean(W[grp], axis=0)
            s = float(np.sum(avg))
            if s > 1e-6:
                avg /= s
                if float(np.max(np.abs(W[grp] - avg))) > 1e-4:
                    W[grp] = avg
                    welded += len(grp)
        return welded

    neck_verts = [
        vi for vi, v in enumerate(baked_mesh.vertices)
        if 63.5 <= v.co.z <= 69.5 and abs(v.co.y) < 4.8 and (W[vi, sp3_i] + W[vi, neck_i] + W[vi, head_i]) > 0.75
    ]
    sh_verts = [
        vi for vi, v in enumerate(baked_mesh.vertices)
        if (not cape_vert_mask[vi]) and 54.0 <= v.co.z <= 65.5 and 3.5 <= abs(v.co.y) <= 10.5
        and (W[vi, head_i] + W[vi, neck_i]) < 0.25
    ]
    body_verts = [
        vi for vi, v in enumerate(baked_mesh.vertices)
        if (not cape_vert_mask[vi]) and 2.5 <= v.co.z <= 62.0 and (W[vi, head_i] + W[vi, neck_i]) < 0.15
    ]
    wn = weld_subset(neck_verts, 0.04)
    ws = weld_subset(sh_verts, 0.05)
    wb = weld_subset(body_verts, 0.045)
    print(f"  [SeamWeld] Welded {wn} neck/jaw, {ws} shoulder/sleeve, {wb} torso/leg seam verts")


def fold_arm_twist_weights(mesh_obj) -> None:
    """Fold arm_upper_*_TWIST / TWIST1 back into arm_upper_* on firstperson_sleeves.fbx (viewmodel.vnmskel)."""
    vg_by_name = {vg.name: vg for vg in mesh_obj.vertex_groups}
    for side in ("L", "R"):
        dst_vg = vg_by_name.get(f"arm_upper_{side}")
        tw_vgs = [g for g in (vg_by_name.get(f"arm_upper_{side}_TWIST"), vg_by_name.get(f"arm_upper_{side}_TWIST1")) if g]
        if not dst_vg or not tw_vgs:
            continue
        tw_idx = {g.index for g in tw_vgs}
        for v in mesh_obj.data.vertices:
            add_w = 0.0
            cur_dst = 0.0
            for g in v.groups:
                if g.group in tw_idx:
                    add_w += g.weight
                elif g.group == dst_vg.index:
                    cur_dst = g.weight
            if add_w > 1e-6:
                for g in tw_vgs:
                    g.remove([v.index])
                dst_vg.add([v.index], min(1.0, cur_dst + add_w), "REPLACE")


def build_cs2_armature(cs2_bones: list[dict], name: str = "root", pre_rot_z_deg: float = -90.0):
    """Build the exact 94-bone CS2 worldmodel skeleton (pre-rotated -90 deg Z to cancel Source 2 FBX +90 deg Z)."""
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    q_pre = Quaternion((0.0, 0.0, 1.0), math.radians(pre_rot_z_deg))
    m_pre = q_pre.to_matrix()

    children_by_parent: dict[int, list[int]] = {}
    for b in cs2_bones:
        if b["parent"] >= 0:
            children_by_parent.setdefault(b["parent"], []).append(b["index"])

    edit_bones = {}
    for b in cs2_bones:
        eb = arm_data.edit_bones.new(b["name"])
        eb.use_connect = False
        wp = m_pre @ Vector(b["world_pos"])
        wq = (q_pre @ xyzw_to_quat(b["world_rot_xyzw"]).normalized()).normalized()
        rot3 = wq.to_matrix()
        cY = rot3.col[1].normalized()
        cZ = rot3.col[2].normalized()

        blen = 2.0
        ch = children_by_parent.get(b["index"], [])
        if ch:
            dists = [((m_pre @ Vector(cs2_bones[ci]["world_pos"])) - wp).length for ci in ch]
            d = min((x for x in dists if x > 0.2), default=2.0)
            blen = max(0.5, min(d, 4.0))

        eb.head = wp
        eb.tail = wp + cY * blen
        eb.align_roll(cZ)
        edit_bones[b["index"]] = eb

    for b in cs2_bones:
        if b["parent"] >= 0:
            edit_bones[b["index"]].parent = edit_bones[b["parent"]]

    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def write_raw_tga(path: pathlib.Path, width: int, height: int, pixels: bytes, bpp: int = 24) -> None:
    if bpp == 24:
        hdr = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 24, 0)
    else:
        hdr = struct.pack("<BBBHHBHHHHBB", 0, 0, 3, 0, 0, 0, 0, 0, width, height, 8, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(hdr + pixels)


def write_solid_tga(path: pathlib.Path, w: int, h: int, rgb: tuple[int, int, int]) -> None:
    b, g, r = int(rgb[2]), int(rgb[1]), int(rgb[0])
    write_raw_tga(path, w, h, bytes([b, g, r]) * (w * h), 24)


def ensure_global_shared_textures(content_root: pathlib.Path) -> None:
    shared_dir = content_root / "materials/custom_agents/shared"
    shared_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "shared_flat_normal.tga":  (128, 128, 255),
        "shared_ao_white.tga":     (255, 255, 255),
        "shared_rough_fabric.tga": (214, 214, 214),
        "shared_rough_skin.tga":   (138, 138, 138),
        "shared_rough_hair.tga":   (122, 122, 122),
        "shared_rough_satin.tga":  (88, 88, 88),
        "shared_rough_metal.tga":  (70, 70, 70),
    }
    for fname, rgb in specs.items():
        write_solid_tga(shared_dir / fname, 16, 16, rgb)


def _file_cache_key(file_path: str) -> str:
    abs_p = os.path.abspath(file_path)
    st = os.stat(abs_p)
    return hashlib.md5(f"{abs_p}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:8]


def convert_ue4_normal_to_tga(mat_dir: pathlib.Path, rel_mat_dir: str, src_norm_path: str) -> tuple[str, str]:
    """Decode UE4 packed RG normal + B metalness map into Source 2 DirectX tangent-space normal & metalness TGAs."""
    nh = _file_cache_key(src_norm_path)
    norm_name = f"tex_{nh}_normal.tga"
    norm_path = mat_dir / norm_name
    metal_name = f"tex_{nh}_metal.tga"
    metal_path = mat_dir / metal_name
    is_hair_n = "_hn." in os.path.basename(src_norm_path).lower()

    if not norm_path.exists():
        img = bpy.data.images.load(src_norm_path, check_existing=False)
        w, h = img.size[0], img.size[1]
        if max(w, h) > 1024:
            sc = 1024.0 / max(w, h)
            w, h = max(1, int(round(w * sc))), max(1, int(round(h * sc)))
            img.scale(w, h)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        rgba = px.reshape((h, w, 4))
        strength = 0.55 if is_hair_n else 0.72
        nx = (rgba[:, :, 0] * 2.0 - 1.0) * strength
        ny = (rgba[:, :, 1] * 2.0 - 1.0) * strength
        nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
        out_r = np.clip((nx * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        out_g = np.clip((ny * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        out_b = np.clip((nz * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        bgr = np.ascontiguousarray(np.stack([out_b, out_g, out_r], axis=2))
        write_raw_tga(norm_path, w, h, bgr.tobytes(), 24)

        if not is_hair_n:
            b_ch = rgba[:, :, 2] * 255.0
            if float(b_ch.std()) > 20.0 and float(b_ch.mean()) > 5.0:
                m_u8 = np.clip(b_ch * 0.72 + 0.5, 0, 255).astype(np.uint8)
                write_raw_tga(metal_path, w, h, np.ascontiguousarray(m_u8).tobytes(), 8)
        bpy.data.images.remove(img)

    return f"{rel_mat_dir}/{norm_name}", (f"{rel_mat_dir}/{metal_name}" if metal_path.exists() else "")


def write_tga_and_vmat(
    content_root: pathlib.Path,
    mat_dir: pathlib.Path,
    rel_mat_dir: str,
    mat_key: str,
    src_tex_path: str,
    alpha_mode: str,  # "opaque" | "alpha_test" | "translucent"
    pbr_tier: str,
    base_tint=(1.0, 1.0, 1.0),
    render_backfaces: bool = True,
    src_norm_path: str = "",
    composite_skin_rgb=None,
) -> str:
    ensure_global_shared_textures(content_root)
    mat_dir.mkdir(parents=True, exist_ok=True)
    shared_rel = "materials/custom_agents/shared"

    color_name = f"{mat_key}_color.tga"
    trans_name = None
    want_trans = alpha_mode in ("alpha_test", "translucent") and composite_skin_rgb is None

    if src_tex_path and os.path.exists(src_tex_path):
        th = _file_cache_key(src_tex_path)
        if composite_skin_rgb is not None:
            r_s, g_s, b_s = int(composite_skin_rgb[0]), int(composite_skin_rgb[1]), int(composite_skin_rgb[2])
            color_name = f"tex_{th}_skinbg_{r_s:02x}{g_s:02x}{b_s:02x}_color.tga"
        else:
            color_name = f"tex_{th}_color.tga"
        color_path = mat_dir / color_name
        trans_candidate = f"tex_{th}_trans.tga"
        trans_path = mat_dir / trans_candidate
        if (not color_path.exists()) or (want_trans and not trans_path.exists()):
            img = bpy.data.images.load(src_tex_path, check_existing=False)
            w, h = img.size[0], img.size[1]
            if max(w, h) > 2048:
                sc = 2048.0 / max(w, h)
                w, h = max(1, int(round(w * sc))), max(1, int(round(h * sc)))
                img.scale(w, h)
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            rgba_f = px.reshape((h, w, 4))
            if not color_path.exists():
                if composite_skin_rgb is not None:
                    a_f = np.clip(rgba_f[:, :, 3:4], 0.0, 1.0)
                    bg_f = np.array(
                        [composite_skin_rgb[0] / 255.0, composite_skin_rgb[1] / 255.0, composite_skin_rgb[2] / 255.0],
                        dtype=np.float32,
                    )[None, None, :]
                    rgb_u8 = np.clip((rgba_f[:, :, :3] * a_f + bg_f * (1.0 - a_f)) * 255.0 + 0.5, 0, 255).astype(np.uint8)
                else:
                    rgb_u8 = np.clip(rgba_f[:, :, :3] * 255.0 + 0.5, 0, 255).astype(np.uint8)
                bgr = np.ascontiguousarray(rgb_u8[:, :, [2, 1, 0]])
                write_raw_tga(color_path, w, h, bgr.tobytes(), 24)
            if want_trans:
                alpha = np.ascontiguousarray(np.clip(rgba_f[:, :, 3] * 255.0 + 0.5, 0, 255).astype(np.uint8))
                if int(alpha.min()) < 245:
                    write_raw_tga(trans_path, w, h, alpha.tobytes(), 8)
            bpy.data.images.remove(img)
        if want_trans and trans_path.exists():
            trans_name = trans_candidate
    else:
        color_path = mat_dir / color_name
        write_solid_tga(
            color_path, 32, 32,
            (int(max(0, min(255, base_tint[0] * 255))),
             int(max(0, min(255, base_tint[1] * 255))),
             int(max(0, min(255, base_tint[2] * 255)))),
        )

    tier = PBR_TIERS.get(pbr_tier, PBR_TIERS["matte_fabric"])
    rough_rel = f"{shared_rel}/{tier['rough']}"
    norm_rel = f"{shared_rel}/shared_flat_normal.tga"
    ao_rel = f"{shared_rel}/shared_ao_white.tga"
    metal_val = f"[{tier['metal']:.6f} {tier['metal']:.6f} {tier['metal']:.6f} 0.000000]"

    if src_norm_path and os.path.exists(src_norm_path):
        ue4_norm, ue4_metal = convert_ue4_normal_to_tga(mat_dir, rel_mat_dir, src_norm_path)
        norm_rel = ue4_norm
        if ue4_metal and pbr_tier not in ("silky_skin", "hair_silk", "metallic_trim"):
            metal_val = ue4_metal

    bf_flag = 1 if render_backfaces else 0
    if trans_name and alpha_mode == "translucent":
        lines = [
            "Layer0",
            "{",
            '\tshader "csgo_complex.vfx"',
            f"\tF_RENDER_BACKFACES {bf_flag}",
            "\tF_TRANSLUCENT 1",
            '\tg_flOpacityScale "1.000"',
            '\tg_bFogEnabled "1"',
            '\tg_flModelTintAmount "1.000"',
            '\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"',
            f'\tTextureColor "{rel_mat_dir}/{color_name}"',
            f'\tTextureTranslucency "{rel_mat_dir}/{trans_name}"',
            f'\tTextureNormal "{norm_rel}"',
            f'\tTextureRoughness "{rough_rel}"',
            f'\tTextureAmbientOcclusion "{ao_rel}"',
            f'\tTextureMetalness "{metal_val}"',
            '\tg_nTextureAddressModeU "0"',
            '\tg_nTextureAddressModeV "0"',
            "}",
            "",
        ]
    elif trans_name and alpha_mode == "alpha_test":
        lines = [
            "Layer0",
            "{",
            '\tshader "csgo_complex.vfx"',
            f"\tF_RENDER_BACKFACES {bf_flag}",
            "\tF_ALPHA_TEST 1",
            '\tg_flAlphaTestReference "0.450"',
            '\tg_flAntiAliasedEdgeStrength "1.000"',
            '\tg_bFogEnabled "1"',
            '\tg_flModelTintAmount "1.000"',
            '\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"',
            f'\tTextureColor "{rel_mat_dir}/{color_name}"',
            f'\tTextureTranslucency "{rel_mat_dir}/{trans_name}"',
            f'\tTextureNormal "{norm_rel}"',
            f'\tTextureRoughness "{rough_rel}"',
            f'\tTextureAmbientOcclusion "{ao_rel}"',
            f'\tTextureMetalness "{metal_val}"',
            '\tg_nTextureAddressModeU "0"',
            '\tg_nTextureAddressModeV "0"',
            "}",
            "",
        ]
    else:
        lines = [
            "Layer0",
            "{",
            '\tshader "csgo_character.vfx"',
            f"\tF_RENDER_BACKFACES {bf_flag}",
            "\tF_SUPPORTS_DECALS 1",
            '\tg_bFogEnabled "1"',
            f'\tg_flAmbientOcclusionMasking "{tier["ao_mask"]:.3f}"',
            '\tg_flModelTintAmount "1.000"',
            '\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"',
            f'\tTextureColor "{rel_mat_dir}/{color_name}"',
            f'\tTextureNormal "{norm_rel}"',
            f'\tTextureRoughness "{rough_rel}"',
            f'\tTextureAmbientOcclusion "{ao_rel}"',
            f'\tTextureMetalness "{metal_val}"',
            '\tg_nTextureAddressModeU "0"',
            '\tg_nTextureAddressModeV "0"',
            "}",
            "",
        ]

    (mat_dir / f"{mat_key}.vmat").write_text("\n".join(lines), encoding="utf-8")
    return f"{rel_mat_dir}/{mat_key}.vmat"


def export_submesh_fbx(arm_obj, mesh_obj, fbx_path: pathlib.Path) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    mesh_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    fbx_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.fbx(
        filepath=str(fbx_path),
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        use_mesh_modifiers=False,
        add_leaf_bones=False,
        primary_bone_axis="Y",
        secondary_bone_axis="X",
        armature_nodetype="NULL",
        bake_anim=False,
        axis_forward="X",
        axis_up="Z",
        global_scale=1.0,
        apply_unit_scale=True,
        apply_scale_options="FBX_SCALE_NONE",
        mesh_smooth_type="FACE",
        use_tspace=True,
    )


def duplicate_filtered_mesh(src_mesh_obj, arm_obj, new_name: str, keep_face_predicate):
    new_data = src_mesh_obj.data.copy()
    new_obj = bpy.data.objects.new(new_name, new_data)
    bpy.context.scene.collection.objects.link(new_obj)
    new_obj.matrix_world = src_mesh_obj.matrix_world.copy()

    for vg in src_mesh_obj.vertex_groups:
        new_obj.vertex_groups.new(name=vg.name)
    for v in src_mesh_obj.data.vertices:
        for g in v.groups:
            if g.weight > 1e-6:
                new_obj.vertex_groups[g.group].add([v.index], g.weight, "REPLACE")

    bm = bmesh.new()
    bm.from_mesh(new_data)
    bm.faces.ensure_lookup_table()
    del_faces = [f for i, f in enumerate(bm.faces) if not keep_face_predicate(src_mesh_obj.data.polygons[i])]
    if del_faces:
        bmesh.ops.delete(bm, geom=del_faces, context="FACES")
    loose_verts = [v for v in bm.verts if not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    if len(bm.faces) == 0:
        dlayer = bm.verts.layers.deform.verify()
        v0 = bm.verts.new((0.0, 0.0, 40.0))
        v1 = bm.verts.new((0.0001, 0.0, 40.0))
        v2 = bm.verts.new((0.0, 0.0001, 40.0))
        pel_vg = new_obj.vertex_groups.get("pelvis") or (new_obj.vertex_groups[0] if len(new_obj.vertex_groups) else new_obj.vertex_groups.new(name="pelvis"))
        for fv in (v0, v1, v2):
            fv[dlayer][pel_vg.index] = 1.0
        bm.faces.new((v0, v1, v2))
    bm.to_mesh(new_data)
    bm.free()
    new_data.update()

    new_obj.parent = arm_obj
    mod = new_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj
    return new_obj


def fmt_vec(v) -> str:
    return "[ " + ", ".join(f"{float(x):.6f}" for x in v) + " ]"


def generate_vmdl(rel_model_dir: str, mat_remaps: list[tuple[str, str]], ref_data: dict, import_scale: float = 1.0) -> str:
    bone_canon = {b["name"].lower(): b["name"] for b in ref_data["bones"]}

    def canon(bn: str) -> str:
        return bone_canon.get(bn.lower(), bn) if bn else ""

    remap_block = "\n".join(
        f'\t\t\t\t\t\t{{\n\t\t\t\t\t\t\tfrom = "{fbx_mat}.vmat"\n\t\t\t\t\t\t\tto = "{vmat_rel}"\n\t\t\t\t\t\t}},'
        for fbx_mat, vmat_rel in mat_remaps
    )

    att_block = "\n".join(
        f'\t\t\t\t\t{{\n'
        f'\t\t\t\t\t\t_class = "Attachment"\n'
        f'\t\t\t\t\t\tname = "{a["name"]}"\n'
        f'\t\t\t\t\t\tparent_bone = "{canon(a["parent_bone"])}"\n'
        f'\t\t\t\t\t\trelative_origin = {fmt_vec(a["offset"])}\n'
        f'\t\t\t\t\t\trelative_angles = {fmt_vec(quat_xyzw_to_source_euler_deg(a["rot_xyzw"]))}\n'
        f'\t\t\t\t\t\tweight = 1.0\n'
        f'\t\t\t\t\t\tignore_rotation = false\n'
        f'\t\t\t\t\t}},'
        for a in ref_data["attachments"]
    )

    hb_block = "\n".join(
        f'\t\t\t\t\t\t{{\n'
        f'\t\t\t\t\t\t\t_class = "HitboxCapsule"\n'
        f'\t\t\t\t\t\t\tname = "{h["name"]}"\n'
        f'\t\t\t\t\t\t\tparent_bone = "{canon(h["bone"])}"\n'
        f'\t\t\t\t\t\t\tsurface_property = "{h["surface"]}"\n'
        f'\t\t\t\t\t\t\ttranslation_only = false\n'
        f'\t\t\t\t\t\t\tgroup_id = {h["group_id"]}\n'
        f'\t\t\t\t\t\t\tradius = {h["radius"]:.6f}\n'
        f'\t\t\t\t\t\t\tpoint0 = {fmt_vec(h["point0"])}\n'
        f'\t\t\t\t\t\t\tpoint1 = {fmt_vec(h["point1"])}\n'
        f'\t\t\t\t\t\t}},'
        for h in ref_data["hitboxes"]
    )

    phys_entries = []
    for part in ref_data["phys_parts"]:
        pb = canon(part["bone"])
        for cap in part.get("capsules", []):
            phys_entries.append(
                f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "PhysicsShapeCapsule"\n\t\t\t\t\t\tparent_bone = "{pb}"\n'
                f'\t\t\t\t\t\tsurface_prop = "flesh"\n\t\t\t\t\t\tcollision_prop = "default"\n'
                f'\t\t\t\t\t\tradius = {cap["radius"]:.6f}\n\t\t\t\t\t\tpoint0 = {fmt_vec(cap["point0"])}\n'
                f'\t\t\t\t\t\tpoint1 = {fmt_vec(cap["point1"])}\n\t\t\t\t\t}},'
            )
        for sph in part.get("spheres", []):
            phys_entries.append(
                f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "PhysicsShapeSphere"\n\t\t\t\t\t\tparent_bone = "{pb}"\n'
                f'\t\t\t\t\t\tsurface_prop = "flesh"\n\t\t\t\t\t\tcollision_prop = "default"\n'
                f'\t\t\t\t\t\tradius = {sph["radius"]:.6f}\n\t\t\t\t\t\tcenter = {fmt_vec(sph["center"])}\n\t\t\t\t\t}},'
            )
    phys_block = "\n".join(phys_entries)

    joint_entries = []
    for j in ref_data["phys_joints"]:
        b1, b2 = canon(j["body1"]), canon(j["body2"])
        ang = quat_xyzw_to_source_euler_deg(j["frame1_rot"])
        if j["type"] == 3:
            joint_entries.append(
                f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "PhysicsJointRevolute"\n\t\t\t\t\t\tparent_body = "{b1}"\n'
                f'\t\t\t\t\t\tchild_body = "{b2}"\n\t\t\t\t\t\tanchor_origin = {fmt_vec(j["frame1_pos"])}\n'
                f'\t\t\t\t\t\tanchor_angles = {fmt_vec(ang)}\n\t\t\t\t\t\tcollision_enabled = false\n'
                f'\t\t\t\t\t\tfriction = {j["friction"]:.6f}\n\t\t\t\t\t\tenable_limit = {"true" if j["twist_en"] else "false"}\n'
                f'\t\t\t\t\t\tmin_angle = {math.degrees(j["twist_min"]):.4f}\n'
                f'\t\t\t\t\t\tmax_angle = {math.degrees(j["twist_max"]):.4f}\n\t\t\t\t\t}},'
            )
        else:
            joint_entries.append(
                f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "PhysicsJointConical"\n\t\t\t\t\t\tparent_body = "{b1}"\n'
                f'\t\t\t\t\t\tchild_body = "{b2}"\n\t\t\t\t\t\tanchor_origin = {fmt_vec(j["frame1_pos"])}\n'
                f'\t\t\t\t\t\tanchor_angles = {fmt_vec(ang)}\n\t\t\t\t\t\tcollision_enabled = false\n'
                f'\t\t\t\t\t\tfriction = {j["friction"]:.6f}\n\t\t\t\t\t\tenable_swing_limit = {"true" if j["swing_en"] else "false"}\n'
                f'\t\t\t\t\t\tswing_limit = {max(5.0, math.degrees(j["swing_max"])):.4f}\n'
                f'\t\t\t\t\t\tenable_twist_limit = {"true" if j["twist_en"] else "false"}\n'
                f'\t\t\t\t\t\tmin_twist_angle = {math.degrees(j["twist_min"]):.4f}\n'
                f'\t\t\t\t\t\tmax_twist_angle = {math.degrees(j["twist_max"]):.4f}\n\t\t\t\t\t}},'
            )
    joint_block = "\n".join(joint_entries)

    body_mass_map = {
        "pelvis": 68.0, "spine_2": 68.0, "leg_upper_l": 48.0, "leg_upper_r": 48.0,
        "leg_lower_l": 34.0, "leg_lower_r": 34.0, "head_0": 16.0,
        "arm_upper_l": 10.0, "arm_upper_r": 10.0, "arm_lower_l": 10.0, "arm_lower_r": 10.0,
        "hand_l": 4.5, "hand_r": 4.5, "ankle_l": 4.0, "ankle_r": 4.0,
    }
    phys_markup_block = "\n".join(
        f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "PhysicsBodyMarkup"\n\t\t\t\t\t\ttarget_body = "{canon(part["bone"])}"\n'
        f'\t\t\t\t\t\tmass_override = {body_mass_map.get(canon(part["bone"]).lower(), 12.0):.2f}\n'
        f'\t\t\t\t\t\tinertia_scale = 1.15\n\t\t\t\t\t\tlinear_damping = 0.75\n'
        f'\t\t\t\t\t\tangular_damping = {3.5 if canon(part["bone"]).lower() == "head_0" else 2.8:.2f}\n'
        f'\t\t\t\t\t\tuse_mass_center_override = false\n\t\t\t\t\t\tmass_center_override = [ 0.0, 0.0, 0.0 ]\n\t\t\t\t\t}},'
        for part in ref_data["phys_parts"]
    )

    twist_block = "\n".join(
        f'\t\t\t\t\t{{\n\t\t\t\t\t\t_class = "AnimConstraintTiltTwist"\n\t\t\t\t\t\tchildren =\n\t\t\t\t\t\t[\n'
        f'\t\t\t\t\t\t\t{{\n\t\t\t\t\t\t\t\t_class = "AnimConstraintBoneInput"\n'
        f'\t\t\t\t\t\t\t\tparent_bone = "{target_b}"\n'
        f'\t\t\t\t\t\t\t\trelative_origin = {fmt_vec(voff)}\n'
        f'\t\t\t\t\t\t\t\trelative_angles = {fmt_vec(quat_xyzw_to_source_euler_deg(qoff))}\n'
        f'\t\t\t\t\t\t\t\tweight = 1.0\n\t\t\t\t\t\t\t}},\n'
        f'\t\t\t\t\t\t\t{{\n\t\t\t\t\t\t\t\t_class = "AnimConstraintSlave"\n'
        f'\t\t\t\t\t\t\t\tparent_bone = "{slave_b}"\n'
        f'\t\t\t\t\t\t\t\trelative_origin = [ 0.0, 0.0, 0.0 ]\n'
        f'\t\t\t\t\t\t\t\trelative_angles = [ 0.0, 0.0, 0.0 ]\n'
        f'\t\t\t\t\t\t\t\tweight = {tw_w:.4f}\n\t\t\t\t\t\t\t}},\n'
        f'\t\t\t\t\t\t]\n\t\t\t\t\t\tinput_axis = 0\n\t\t\t\t\t\tslave_axis = 0\n\t\t\t\t\t}},'
        for slave_b, target_b, tw_w, voff, qoff in VALVE_ARM_TWIST_CONSTRAINTS
    )

    return f'''<!-- kv3 encoding:text:version{{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d}} format:modeldoc36:version{{972dada4-b828-45a4-bb93-7795cf0585da}} -->
{{
\trootNode =
\t{{
\t\t_class = "RootNode"
\t\tchildren =
\t\t[
\t\t\t{{
\t\t\t\t_class = "BoneMarkupList"
\t\t\t\tbone_cull_type = "None"
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "MaterialGroupList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "DefaultMaterialGroup"
\t\t\t\t\t\tremaps =
\t\t\t\t\t\t[
{remap_block}
\t\t\t\t\t\t]
\t\t\t\t\t\tuse_global_default = false
\t\t\t\t\t\tglobal_default_material = ""
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "AnimGraph2List"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "DefaultAnimGraph2"
\t\t\t\t\t\tfilename = "animation/graphs/worldmodel/worldmodel.vnmgraph"
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "AnimGraph2"
\t\t\t\t\t\tname = "uimodel"
\t\t\t\t\t\tfilename = "animation/graphs/ui/uimodel.vnmgraph"
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "AnimGraph2"
\t\t\t\t\t\tname = "hudmodel"
\t\t\t\t\t\tfilename = "animation/graphs/viewmodel/viewmodel.vnmgraph"
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "AnimGraph2"
\t\t\t\t\t\tname = "worldmodel"
\t\t\t\t\t\tfilename = "animation/graphs/worldmodel/worldmodel.vnmgraph"
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "NmSkeletonList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "NmSkeletonReference"
\t\t\t\t\t\tfilename = "animation/skeletons/characters/worldmodel.vnmskel"
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "NmSkeletonReference"
\t\t\t\t\t\tfilename = "animation/skeletons/characters/viewmodel.vnmskel"
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "BodyGroupList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "BodyGroup"
\t\t\t\t\t\tname = "defusekit"
\t\t\t\t\t\thidden_in_tools = false
\t\t\t\t\t\tchildren =
\t\t\t\t\t\t[
\t\t\t\t\t\t\t{{ _class = "BodyGroupChoice" name = "defusekit_hidden" meshes = [  ] }},
\t\t\t\t\t\t\t{{ _class = "BodyGroupChoice" name = "defusekit_visible" meshes = [  ] }},
\t\t\t\t\t\t]
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "BodyGroup"
\t\t\t\t\t\tname = "first_or_third_person"
\t\t\t\t\t\thidden_in_tools = false
\t\t\t\t\t\tchildren =
\t\t\t\t\t\t[
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "BodyGroupChoice"
\t\t\t\t\t\t\t\tname = "thirdperson_default"
\t\t\t\t\t\t\t\tmeshes = [ "thirdperson_body", "thirdperson_default_gloves" ]
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "BodyGroupChoice"
\t\t\t\t\t\t\t\tname = "thirdperson_hide_default_gloves"
\t\t\t\t\t\t\t\tmeshes = [ "thirdperson_body" ]
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "BodyGroupChoice"
\t\t\t\t\t\t\t\tname = "firstperson_default"
\t\t\t\t\t\t\t\tmeshes = [ "firstperson_default_gloves_arms", "firstperson_sleeves" ]
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t\t{{
\t\t\t\t\t\t\t\t_class = "BodyGroupChoice"
\t\t\t\t\t\t\t\tname = "firstperson_hide_default_gloves"
\t\t\t\t\t\t\t\tmeshes = [ "firstperson_sleeves" ]
\t\t\t\t\t\t\t}},
\t\t\t\t\t\t]
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "RenderMeshList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "thirdperson_body"
\t\t\t\t\t\tfilename = "{rel_model_dir}/thirdperson_body.fbx"
\t\t\t\t\t\timport_scale = {import_scale:.6f}
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "thirdperson_default_gloves"
\t\t\t\t\t\tfilename = "{rel_model_dir}/thirdperson_default_gloves.fbx"
\t\t\t\t\t\timport_scale = {import_scale:.6f}
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "firstperson_default_gloves_arms"
\t\t\t\t\t\tfilename = "{rel_model_dir}/firstperson_default_gloves_arms.fbx"
\t\t\t\t\t\timport_scale = {import_scale:.6f}
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t}},
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "RenderMeshFile"
\t\t\t\t\t\tname = "firstperson_sleeves"
\t\t\t\t\t\tfilename = "{rel_model_dir}/firstperson_sleeves.fbx"
\t\t\t\t\t\timport_scale = {import_scale:.6f}
\t\t\t\t\t\timport_filter = {{ exclude_by_default = false exception_list = [  ] }}
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "AttachmentList"
\t\t\t\tchildren =
\t\t\t\t[
{att_block}
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "HitboxSetList"
\t\t\t\tchildren =
\t\t\t\t[
\t\t\t\t\t{{
\t\t\t\t\t\t_class = "HitboxSet"
\t\t\t\t\t\tname = "cstrike"
\t\t\t\t\t\tchildren =
\t\t\t\t\t\t[
{hb_block}
\t\t\t\t\t\t]
\t\t\t\t\t}},
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "PhysicsShapeList"
\t\t\t\tchildren =
\t\t\t\t[
{phys_block}
\t\t\t\t]
\t\t\t\tleave_body_collision_unmodified = false
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "PhysicsJointList"
\t\t\t\tchildren =
\t\t\t\t[
{joint_block}
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "PhysicsBodyMarkupList"
\t\t\t\tchildren =
\t\t\t\t[
{phys_markup_block}
\t\t\t\t]
\t\t\t}},
\t\t\t{{
\t\t\t\t_class = "AnimConstraintList"
\t\t\t\tchildren =
\t\t\t\t[
{twist_block}
\t\t\t\t]
\t\t\t}},
\t\t]
\t\tmodel_archetype = ""
\t\tprimary_associated_entity = ""
\t\tanim_graph_name = ""
\t\tdocument_sub_type = "ModelDocSubType_None"
\t}}
}}
'''


def build_character(cfg: dict, ref_data: dict, content_root: pathlib.Path, base_dir: pathlib.Path) -> None:
    cid = cfg["id"]
    pmx_path = pathlib.Path(cfg["pmx"])
    if not pmx_path.is_absolute():
        pmx_path = (base_dir / pmx_path).resolve()
    assert pmx_path.is_file(), f"PMX file not found: {pmx_path}"

    print(f"\n==================== Building {cid} ({cfg.get('display_name', cid)}) ====================")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    enable_mmd_tools()

    # 1 Blender unit = 1 cm FBX = 1 Source 2 inch with import_scale = 1.0
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 0.01

    bpy.ops.mmd_tools.import_model(
        filepath=str(pmx_path),
        scale=0.08,
        types={"MESH", "ARMATURE"},
        clean_model=False,
        remove_doubles=False,
        log_level="ERROR",
    )

    arm_mmd = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
    assert arm_mmd and mesh_objs, f"Failed to import {pmx_path}"

    bpy.ops.object.select_all(action="DESELECT")
    for mo in mesh_objs:
        mo.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objs[0]
    if len(mesh_objs) > 1:
        bpy.ops.object.join()
    mesh_obj = bpy.context.view_layer.objects.active
    root_obj = arm_mmd.parent if arm_mmd.parent else arm_mmd

    # Rotate +90 deg Z so character faces +X (CS2 forward), +Y left, +Z up
    root_obj.rotation_euler = Euler((0.0, 0.0, math.radians(90.0)), "XYZ")
    bpy.context.view_layer.update()

    drop_mats = set(cfg.get("drop_materials", []))
    drop_indices = set()
    for idx, mat in enumerate(mesh_obj.data.materials):
        if not mat:
            continue
        mname = mat.name
        mmd_alpha = float(getattr(getattr(mat, "mmd_material", None), "alpha", 1.0))
        if mmd_alpha <= 0.02 or mname in drop_mats or is_default_drop_material(mname):
            drop_indices.add(idx)

    if drop_indices:
        bm = bmesh.new()
        bm.from_mesh(mesh_obj.data)
        to_del = [f for f in bm.faces if f.material_index in drop_indices]
        if to_del:
            bmesh.ops.delete(bm, geom=to_del, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        bm.to_mesh(mesh_obj.data)
        bm.free()
        mesh_obj.data.update()

    # Height calibration via anatomical head-bone Z (67.80 in default), preventing tall hats from shrinking body.
    mw = mesh_obj.matrix_world
    zs = [(mw @ v.co).z for v in mesh_obj.data.vertices]
    cur_min_z, cur_max_z = min(zs), max(zs)
    pb_head = find_mmd_bone(arm_mmd, ["頭", "头", "head", "Head", "J_Bip_C_Head"])
    if pb_head is not None and "target_height_in" not in cfg:
        target_hz = float(cfg.get("target_head_z_in", 67.80))
        cur_hz = (arm_mmd.matrix_world @ pb_head.head).z - cur_min_z
        scale_factor = target_hz / max(cur_hz, 1e-4)
    else:
        scale_factor = float(cfg.get("target_height_in", 77.0)) / max(cur_max_z - cur_min_z, 1e-4)
    root_obj.scale = (scale_factor, scale_factor, scale_factor)
    bpy.context.view_layer.update()

    mw = mesh_obj.matrix_world
    new_min_z = min((mw @ v.co).z for v in mesh_obj.data.vertices)
    pb_pelvis = find_mmd_bone(arm_mmd, ["下半身", "腰", "センター", "hips", "Hips", "pelvis", "Pelvis", "J_Bip_C_Hips"])
    pelvis_x = (arm_mmd.matrix_world @ pb_pelvis.head).x if pb_pelvis else 0.0
    cs2_by_name = {b["name"]: b for b in ref_data["bones"]}
    root_obj.location.x += cs2_by_name["pelvis"]["world_pos"][0] - pelvis_x
    root_obj.location.z -= new_min_z
    bpy.context.view_layer.update()

    # Optional connected-component island removal (e.g., removing horns inside shared material slots).
    island_rules = cfg.get("drop_island_rules", [])
    if island_rules:
        mw_i = mesh_obj.matrix_world
        vg_names = [vg.name for vg in mesh_obj.vertex_groups]
        bm = bmesh.new()
        bm.from_mesh(mesh_obj.data)
        bm.faces.ensure_lookup_table()
        visited = set()
        del_faces = set()
        for f in bm.faces:
            if f.index in visited:
                continue
            m_obj = mesh_obj.data.materials[f.material_index] if f.material_index < len(mesh_obj.data.materials) else None
            mname = m_obj.name if m_obj else ""
            matching = [r for r in island_rules if r.get("mat") == mname]
            if not matching:
                visited.add(f.index)
                continue
            stack, comp = [f], []
            visited.add(f.index)
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for e in cur.edges:
                    for lf in e.link_faces:
                        if lf.index not in visited and lf.material_index == f.material_index:
                            visited.add(lf.index)
                            stack.append(lf)
            z_hi = max((mw_i @ v.co).z for cf in comp for v in cf.verts)
            drop_this = False
            for r in matching:
                if "z_max_gt" in r and z_hi > float(r["z_max_gt"]):
                    drop_this = True
                    break
                if "bone_prefixes" in r:
                    bpfx = tuple(r["bone_prefixes"])
                    vidxs = {v.index for cf in comp for v in cf.verts}
                    hit = sum(1 for vi in vidxs if any(g.weight > 0.25 and vg_names[g.group].startswith(bpfx) for g in mesh_obj.data.vertices[vi].groups))
                    if hit >= max(1, int(0.5 * len(vidxs))):
                        drop_this = True
                        break
            if drop_this:
                del_faces.update(comp)
        if del_faces:
            bmesh.ops.delete(bm, geom=list(del_faces), context="FACES")
            loose = [v for v in bm.verts if not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context="VERTS")
            bm.to_mesh(mesh_obj.data)
            mesh_obj.data.update()
        bm.free()

    # Reparent draped capes / hanging sleeves away from arms before posing.
    cape_reparents = cfg.get("reparent_cape_bones", [])
    if cape_reparents:
        j_to_bl = {getattr(getattr(pb, "mmd_bone", None), "name_j", ""): pb.name for pb in arm_mmd.pose.bones}
        bpy.context.view_layer.objects.active = arm_mmd
        bpy.ops.object.mode_set(mode="EDIT")
        for child_name, new_parent_name in cape_reparents:
            c_key = child_name if child_name in arm_mmd.data.edit_bones else j_to_bl.get(child_name, child_name)
            p_key = new_parent_name if new_parent_name in arm_mmd.data.edit_bones else j_to_bl.get(new_parent_name, new_parent_name)
            eb_c = arm_mmd.data.edit_bones.get(c_key)
            eb_p = arm_mmd.data.edit_bones.get(p_key)
            if eb_c and eb_p:
                eb_c.use_connect = False
                eb_c.inherit_scale = "NONE"
                eb_c.parent = eb_p
        bpy.ops.object.mode_set(mode="OBJECT")

    bpy.context.view_layer.objects.active = arm_mmd
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm_mmd.pose.bones:
        pb.lock_rotation = (False, False, False)
        pb.lock_rotation_w = False
        pb.lock_location = (False, False, False)
        pb.lock_scale = (False, False, False)

    align_neck_pivot_to_cs2(arm_mmd, root_obj, cs2_by_name)
    baked_arm_pts = {}
    elb_n = float(cfg.get("elbow_inward_n", -0.85))
    for jp, en in (("左", "L"), ("右", "R")):
        res = fit_arm_and_hand_to_cs2(arm_mmd, jp, en, cs2_by_name, elbow_inward_n=elb_n)
        if res is None:
            raise RuntimeError(
                f"Character '{cid}' is missing required {en}-side arm bones "
                f"(expected upper arm / elbow / wrist in JP/CN/EN naming)."
            )
        baked_arm_pts[en] = res
    fit_legs_to_cs2(arm_mmd, cs2_by_name)

    if cfg.get("curl_tail_chain"):
        t_prefix, t_count = cfg["curl_tail_chain"]
        t_bones = [arm_mmd.pose.bones.get(f"{t_prefix}{i}_1") for i in range(int(t_count))]
        t_bones = [b for b in t_bones if b is not None]
        for i in range(len(t_bones) - 1):
            frac = i / max(1, len(t_bones) - 2)
            if frac < 0.30:
                s = frac / 0.30
                tgt = Vector((-0.65 * (1.0 - 0.55 * s), -0.18 * s, -0.55 - 0.40 * s)).normalized()
            elif frac < 0.65:
                s = (frac - 0.30) / 0.35
                tgt = Vector((-0.25 * (1.0 - s) + 0.30 * s, -0.55 - 0.25 * math.sin(s * math.pi), -0.78 * (1.0 - s) + 0.15 * s)).normalized()
            else:
                s = (frac - 0.65) / 0.35
                tgt = Vector((0.32 * (1.0 - 0.5 * s), -0.35 * (1.0 - 1.4 * s), 0.45 + 0.45 * math.sin(s * math.pi * 0.85))).normalized()
            align_pose_bone_direction(arm_mmd, t_bones[i], t_bones[i + 1], tgt, max_deg=45.0)

    for bnames, tgt_xyz, max_d in cfg.get("drape_coat_chains", []):
        chain_pbs = [arm_mmd.pose.bones.get(bn) for bn in bnames]
        chain_pbs = [b for b in chain_pbs if b is not None]
        tgt_v = Vector(tgt_xyz).normalized()
        for i in range(len(chain_pbs) - 1):
            frac = i / max(1, len(chain_pbs) - 2)
            align_pose_bone_direction(arm_mmd, chain_pbs[i], chain_pbs[i + 1], tgt_v, max_deg=float(max_d) * (0.45 + 0.55 * frac))

    bpy.ops.object.mode_set(mode="OBJECT")

    # Classify PMX vertex groups to CS2 bones (skip non-bone metadata groups such as mmd_edge_scale).
    mmd_name_j = {pb.name: getattr(getattr(pb, "mmd_bone", None), "name_j", "") for pb in arm_mmd.pose.bones}
    mmd_bones = arm_mmd.data.bones
    cape_prefixes = tuple(cfg.get("cape_bone_prefixes", []))
    fp_excl_prefixes = tuple(cfg.get("exclude_fp_bone_prefixes", []))
    gloved_excl_prefixes = tuple(cfg.get("exclude_gloved_bone_prefixes", []))
    vg_to_cs2 = {}
    for vg in mesh_obj.vertex_groups:
        vn = vg.name
        if vn not in mmd_bones:
            continue
        nj = mmd_name_j.get(vn, "")
        low = f"{vn}|{nj}".lower()
        is_skirt = any(k in low for k in SKIRT_PHYS_KEYWORDS)
        is_cape = any(vn.startswith(p) for p in cape_prefixes)
        is_fp_excl = any(vn.startswith(p) for p in fp_excl_prefixes)
        is_gloved_excl = any(vn.startswith(p) for p in gloved_excl_prefixes)
        mapped = classify_mmd_to_cs2_bone(vn, nj)
        if mapped is None:
            cur = mmd_bones[vn].parent
            while cur is not None:
                c_nj = mmd_name_j.get(cur.name, "")
                c_low = f"{cur.name}|{c_nj}".lower()
                is_skirt = is_skirt or any(k in c_low for k in SKIRT_PHYS_KEYWORDS)
                is_cape = is_cape or any(cur.name.startswith(p) for p in cape_prefixes)
                is_fp_excl = is_fp_excl or any(cur.name.startswith(p) for p in fp_excl_prefixes)
                is_gloved_excl = is_gloved_excl or any(cur.name.startswith(p) for p in gloved_excl_prefixes)
                mapped = classify_mmd_to_cs2_bone(cur.name, c_nj)
                if mapped is not None:
                    break
                cur = cur.parent
        vg_to_cs2[vg.index] = (mapped or "pelvis", is_skirt, is_cape, is_fp_excl, is_gloved_excl)

    src_vg_count = len(mesh_obj.vertex_groups)
    orig_vert_weights = [
        [(g.group, g.weight) for g in v.groups if g.weight > 1e-5 and g.group < src_vg_count]
        for v in mesh_obj.data.vertices
    ]

    depsgraph = bpy.context.evaluated_depsgraph_get()
    baked_mesh = bpy.data.meshes.new_from_object(mesh_obj.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph)
    baked_obj = bpy.data.objects.new(f"{cid}_baked", baked_mesh)
    bpy.context.scene.collection.objects.link(baked_obj)
    baked_mesh.transform(mesh_obj.matrix_world)
    baked_obj.matrix_world = Matrix.Identity(4)

    z_shift = -min(v.co.z for v in baked_mesh.vertices)
    if abs(z_shift) > 1e-4:
        baked_mesh.transform(Matrix.Translation((0.0, 0.0, z_shift)))
        for side in list(baked_arm_pts.keys()):
            ps, pe, pw = baked_arm_pts[side]
            baked_arm_pts[side] = (ps + Vector((0, 0, z_shift)), pe + Vector((0, 0, z_shift)), pw + Vector((0, 0, z_shift)))

    bm_clr = bmesh.new()
    bm_clr.from_mesh(baked_mesh)
    if bm_clr.verts.layers.deform.active is not None:
        bm_clr.verts.layers.deform.remove(bm_clr.verts.layers.deform.active)
    bm_clr.to_mesh(baked_mesh)
    bm_clr.free()

    cs2_bone_names = [b["name"] for b in ref_data["bones"]]
    n_verts = len(baked_mesh.vertices)
    pelvis_z = cs2_by_name["pelvis"]["world_pos"][2]
    cs2_vgs = {n: baked_obj.vertex_groups.new(name=n) for n in cs2_bone_names}
    bone_to_idx = {n: i for i, n in enumerate(cs2_bone_names)}
    W = np.zeros((n_verts, len(cs2_bone_names)), dtype=np.float32)

    cape_vert_mask = np.zeros(n_verts, dtype=bool)
    exclude_vert_mask = np.zeros(n_verts, dtype=bool)
    gloved_excl_bone_mask = np.zeros(n_verts, dtype=bool)
    collar_vert_mask = np.zeros(n_verts, dtype=bool)

    exclude_fp_mats = {i for i, m in enumerate(baked_mesh.materials) if m and m.name in set(cfg.get("exclude_fp_materials", []))}
    exclude_gloved_mats = {i for i, m in enumerate(baked_mesh.materials) if m and m.name in set(cfg.get("exclude_gloved_materials", []))}
    trim_wrist_mats = {i: float(cfg["trim_wrist_materials"][m.name]) for i, m in enumerate(baked_mesh.materials) if m and m.name in cfg.get("trim_wrist_materials", {})}
    collar_mats = {i for i, m in enumerate(baked_mesh.materials) if m and m.name in set(cfg.get("collar_materials", []))}

    for poly in baked_mesh.polygons:
        if poly.material_index in exclude_fp_mats:
            for vi in poly.vertices:
                exclude_vert_mask[vi] = True
        if poly.material_index in collar_mats:
            for vi in poly.vertices:
                collar_vert_mask[vi] = True

    for vi, v in enumerate(baked_mesh.vertices):
        acc: dict[str, float] = {}
        skirt_w = cape_w = fpexcl_w = gexcl_w = 0.0
        for g_idx, g_w in orig_vert_weights[vi]:
            if g_idx not in vg_to_cs2:
                continue
            target_bone, is_skirt, is_cape, is_fpexcl, is_gexcl = vg_to_cs2[g_idx]
            if is_cape:
                cape_w += g_w
            if is_fpexcl:
                fpexcl_w += g_w
            if is_gexcl:
                gexcl_w += g_w
            if is_skirt:
                skirt_frac = 1.0 - smoothstep(pelvis_z - 1.5, pelvis_z + 7.0, v.co.z)
                skirt_w += g_w * skirt_frac
                rem_w = g_w * (1.0 - skirt_frac)
                if rem_w > 1e-5:
                    if target_bone == "spine_3" and v.co.z < 55.0:
                        t_sp = smoothstep(pelvis_z + 0.5, 54.5, v.co.z)
                        if t_sp >= 0.66:
                            u = (t_sp - 0.66) / 0.34
                            acc["spine_3"] = acc.get("spine_3", 0.0) + rem_w * u
                            acc["spine_2"] = acc.get("spine_2", 0.0) + rem_w * (1.0 - u)
                        elif t_sp >= 0.33:
                            u = (t_sp - 0.33) / 0.33
                            acc["spine_2"] = acc.get("spine_2", 0.0) + rem_w * u
                            acc["spine_1"] = acc.get("spine_1", 0.0) + rem_w * (1.0 - u)
                        else:
                            u = t_sp / 0.33
                            acc["spine_1"] = acc.get("spine_1", 0.0) + rem_w * u
                            acc["pelvis"] = acc.get("pelvis", 0.0) + rem_w * (1.0 - u)
                    else:
                        acc[target_bone] = acc.get(target_bone, 0.0) + rem_w
            else:
                acc[target_bone] = acc.get(target_bone, 0.0) + g_w
        if cape_w > 0.35:
            cape_vert_mask[vi] = True
        if fpexcl_w > 0.35:
            exclude_vert_mask[vi] = True
        if gexcl_w > 0.35:
            gloved_excl_bone_mask[vi] = True

        if skirt_w > 1e-5:
            drop = smoothstep(pelvis_z - 1.5, pelvis_z - 14.5, v.co.z)
            side_t = max(-1.0, min(1.0, v.co.y / 5.5))
            w_l = drop * max(0.0, (side_t + 0.35) / 1.35) * 0.72
            w_r = drop * max(0.0, (-side_t + 0.35) / 1.35) * 0.72
            w_p = max(0.20, 1.0 - w_l - w_r)
            sn = w_p + w_l + w_r
            acc["pelvis"] = acc.get("pelvis", 0.0) + skirt_w * (w_p / sn)
            if w_l > 1e-4:
                acc["leg_upper_L"] = acc.get("leg_upper_L", 0.0) + skirt_w * (w_l / sn)
            if w_r > 1e-4:
                acc["leg_upper_R"] = acc.get("leg_upper_R", 0.0) + skirt_w * (w_r / sn)

        if not acc:
            acc["head_0" if v.co.z > 62.0 else ("spine_2" if v.co.z > 44.0 else "pelvis")] = 1.0
        tot = sum(acc.values())
        for bn, w in acc.items():
            W[vi, bone_to_idx[bn]] = w / tot

    # Build edge graph for Laplacian smoothing
    e0_list, e1_list = [], []
    for poly in baked_mesh.polygons:
        vs = poly.vertices
        nv = len(vs)
        for k in range(nv):
            a, b = vs[k], vs[(k + 1) % nv]
            e0_list.append(a); e1_list.append(b)
            e0_list.append(b); e1_list.append(a)
    e0 = np.array(e0_list, dtype=np.int32)
    e1 = np.array(e1_list, dtype=np.int32)
    deg = np.bincount(e0, minlength=n_verts).astype(np.float32)

    head_i, neck_i, sp3_i = bone_to_idx["head_0"], bone_to_idx["neck_0"], bone_to_idx["spine_3"]
    hair_head_mats = {
        i for i, m in enumerate(baked_mesh.materials)
        if m and m.name not in set(cfg.get("collar_materials", []))
        and is_hair_head_material(m.name)
    }
    hair_head_mask = np.zeros(n_verts, dtype=bool)
    for poly in baked_mesh.polygons:
        if poly.material_index in hair_head_mats:
            for vi in poly.vertices:
                hair_head_mask[vi] = True
    crisp_face_mask = np.array([
        (hair_head_mask[vi] and W[vi, head_i] >= 0.45 and v.co.z >= 61.0)
        or (W[vi, head_i] >= 0.50 and v.co.z >= 67.0)
        for vi, v in enumerate(baked_mesh.vertices)
    ], dtype=bool)
    W[crisp_face_mask] = 0.0
    W[crisp_face_mask, head_i] = 1.0

    # 2-stage coaxial neck/collar gradient
    for vi, v in enumerate(baked_mesh.vertices):
        if crisp_face_mask[vi] or cape_vert_mask[vi]:
            continue
        if 63.0 <= v.co.z <= 67.5 and abs(v.co.y) < 4.8:
            nk_sum = W[vi, sp3_i] + W[vi, neck_i] + W[vi, head_i]
            if nk_sum > 0.65 and (W[vi, neck_i] > 0.02 or (W[vi, head_i] > 0.02 and v.co.z < 67.1)):
                if collar_vert_mask[vi] and v.co.z <= 66.5:
                    w_nk = 0.14 * smoothstep(64.8, 66.4, v.co.z)
                    W[vi, sp3_i] = nk_sum * (1.0 - w_nk)
                    W[vi, neck_i] = nk_sum * w_nk
                    W[vi, head_i] = 0.0
                elif not collar_vert_mask[vi] and 63.8 <= v.co.z <= 67.1:
                    if v.co.z <= 65.4:
                        t = smoothstep(63.8, 65.4, v.co.z)
                        W[vi, sp3_i] = nk_sum * (1.0 - t)
                        W[vi, neck_i] = nk_sum * t
                        W[vi, head_i] = 0.0
                    else:
                        t = smoothstep(65.4, 67.0, v.co.z)
                        W[vi, sp3_i] = 0.0
                        W[vi, neck_i] = nk_sum * (1.0 - t)
                        W[vi, head_i] = nk_sum * t

    # Continuous 4-bone spine bridge
    pel_i, sp0_i, sp1_i, sp2_i = bone_to_idx["pelvis"], bone_to_idx["spine_0"], bone_to_idx["spine_1"], bone_to_idx["spine_2"]
    torso_idxs = (pel_i, sp0_i, sp1_i, sp2_i, sp3_i)
    for vi, v in enumerate(baked_mesh.vertices):
        if crisp_face_mask[vi] or collar_vert_mask[vi] or cape_vert_mask[vi]:
            continue
        t_sum = float(sum(W[vi, ti] for ti in torso_idxs))
        if t_sum > 0.05 and 41.5 <= v.co.z <= 61.5:
            z = float(v.co.z)
            for ti in torso_idxs:
                W[vi, ti] = 0.0
            if z <= 43.2:
                W[vi, pel_i] = t_sum
            elif z <= 48.0:
                u = smoothstep(43.2, 48.0, z)
                W[vi, pel_i], W[vi, sp1_i] = t_sum * (1.0 - u), t_sum * u
            elif z <= 53.0:
                u = smoothstep(48.0, 53.0, z)
                W[vi, sp1_i], W[vi, sp2_i] = t_sum * (1.0 - u), t_sum * u
            elif z <= 58.0:
                u = smoothstep(53.0, 58.0, z)
                W[vi, sp2_i], W[vi, sp3_i] = t_sum * (1.0 - u), t_sum * u
            else:
                W[vi, sp3_i] = t_sum

    # Anatomical knee & ankle blending
    lu_l, ll_l, an_l = bone_to_idx["leg_upper_L"], bone_to_idx["leg_lower_L"], bone_to_idx["ankle_L"]
    lu_r, ll_r, an_r = bone_to_idx["leg_upper_R"], bone_to_idx["leg_lower_R"], bone_to_idx["ankle_R"]
    knee_x = cs2_by_name["leg_lower_L"]["world_pos"][0]
    knee_z = cs2_by_name["leg_lower_L"]["world_pos"][2]
    ankle_z = cs2_by_name["ankle_L"]["world_pos"][2]
    for vi, v in enumerate(baked_mesh.vertices):
        if cape_vert_mask[vi]:
            continue
        for lu, ll, an in ((lu_l, ll_l, an_l), (lu_r, ll_r, an_r)):
            leg_sum = float(W[vi, lu] + W[vi, ll])
            if leg_sum > 0.45:
                if v.co.z >= knee_z + 2.6:
                    W[vi, lu], W[vi, ll] = leg_sum, 0.0
                elif abs(v.co.z - knee_z) <= 3.2:
                    front_t = smoothstep(knee_x - 1.5, knee_x + 1.5, float(v.co.x))
                    half_w = 1.70 * (1.0 - front_t) + 2.20 * front_t
                    t_sm = smoothstep(knee_z - half_w, knee_z + half_w, float(v.co.z))
                    W[vi, lu], W[vi, ll] = leg_sum * t_sm, leg_sum * (1.0 - t_sm)
            ank_sum = float(W[vi, ll] + W[vi, an])
            if ank_sum > 0.50 and abs(v.co.z - ankle_z) <= 2.0:
                t_ank = smoothstep(ankle_z - 1.15, ankle_z + 1.15, float(v.co.z))
                W[vi, ll], W[vi, an] = ank_sum * t_ank, ank_sum * (1.0 - t_ank)

    gloved_excl_vert_mask = gloved_excl_bone_mask.copy()
    for poly in baked_mesh.polygons:
        if poly.material_index in exclude_gloved_mats:
            for vi in poly.vertices:
                gloved_excl_vert_mask[vi] = True

    sculpt_arms_for_glove_cuffs(
        baked_mesh, baked_arm_pts, cs2_by_name, cape_vert_mask, exclude_vert_mask, gloved_excl_vert_mask,
        slim_mid_arm_max_r=float(cfg.get("slim_mid_arm_max_r", 1.46)),
        max_wrist_cuff_r=float(cfg.get("max_wrist_cuff_r", 1.16)),
    )

    pre_sculpt_y = np.array([v.co.y for v in baked_mesh.vertices], dtype=np.float32)
    sculpt_shoulders(
        baked_mesh, W, bone_to_idx, cape_vert_mask,
        tuck_y=float(cfg.get("shoulder_tuck_y", -0.35)),
        tuck_z=float(cfg.get("shoulder_tuck_z", -0.55)),
    )

    # Coplanar normal offsets (prevents Z-fighting on inner linings and lace decals)
    normal_offsets = cfg.get("normal_offset_materials", {})
    if normal_offsets:
        offset_by_idx = {i: float(normal_offsets[m.name]) for i, m in enumerate(baked_mesh.materials) if m and m.name in normal_offsets}
        if offset_by_idx:
            v_mats = [set() for _ in range(n_verts)]
            for poly in baked_mesh.polygons:
                for vi in poly.vertices:
                    v_mats[vi].add(poly.material_index)
            v_nacc: dict[int, Vector] = {}
            for poly in baked_mesh.polygons:
                if poly.material_index in offset_by_idx:
                    for vi in poly.vertices:
                        if v_mats[vi].issubset(offset_by_idx.keys()):
                            v_nacc[vi] = v_nacc.get(vi, Vector((0, 0, 0))) + poly.normal
            for vi, nv in v_nacc.items():
                if nv.length > 1e-5:
                    baked_mesh.vertices[vi].co += nv.normalized() * max(offset_by_idx[mi] for mi in v_mats[vi])
            baked_mesh.update()

    # Capped clavicle shoulder bridge + forearm-to-wrist blend
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        cl_i, au_i = bone_to_idx[f"clavicle_{side}"], bone_to_idx[f"arm_upper_{side}"]
        al_i, hd_i = bone_to_idx[f"arm_lower_{side}"], bone_to_idx[f"hand_{side}"]
        _, p_elb, p_wri = baked_arm_pts[side]
        f_seg = p_wri - p_elb
        f_len, f_ax = f_seg.length, f_seg.normalized()
        for vi, v in enumerate(baked_mesh.vertices):
            y_abs = float(pre_sculpt_y[vi]) * sgn
            if not cape_vert_mask[vi] and v.co.z > 53.5 and 2.5 < y_abs < 9.2 and (W[vi, head_i] + W[vi, neck_i]) < 0.25:
                sh_sum = W[vi, sp3_i] + W[vi, cl_i] + W[vi, au_i]
                if sh_sum > 0.55 and (W[vi, au_i] > 0.02 or W[vi, cl_i] > 0.02 or y_abs > 4.2):
                    w_sp = 1.0 - smoothstep(4.0, 6.8, y_abs)
                    w_au = smoothstep(4.8, 7.6, y_abs)
                    w_cl = max(0.0, 1.0 - w_sp - w_au)
                    s_tot = w_sp + w_cl + w_au
                    W[vi, sp3_i] = sh_sum * (w_sp / s_tot)
                    W[vi, cl_i] = sh_sum * (w_cl / s_tot)
                    W[vi, au_i] = sh_sum * (w_au / s_tot)
            if not cape_vert_mask[vi] and not exclude_vert_mask[vi]:
                arm_sum = W[vi, al_i] + W[vi, hd_i]
                if arm_sum > 0.55:
                    d = v.co - p_elb
                    s = d.dot(f_ax) / f_len
                    rad = (d - f_ax * d.dot(f_ax)).length
                    if 0.62 <= s <= 1.06 and rad < 3.5:
                        t_hd = smoothstep(0.68, 1.00, s)
                        W[vi, hd_i], W[vi, al_i] = arm_sum * t_hd, arm_sum * (1.0 - t_hd)

    # 4-level gravity-drape cape weights
    cape_drape_mats = {i for i, m in enumerate(baked_mesh.materials) if m and m.name in set(cfg.get("cape_drape_materials", []))}
    if cape_drape_mats:
        cape_drape_mask = np.zeros(n_verts, dtype=bool)
        for poly in baked_mesh.polygons:
            if poly.material_index in cape_drape_mats:
                for vi in poly.vertices:
                    cape_drape_mask[vi] = True
        for vi, v in enumerate(baked_mesh.vertices):
            if not cape_drape_mask[vi]:
                continue
            z = float(v.co.z)
            W[vi, :] = 0.0
            if z >= 58.0:
                W[vi, sp3_i] = 1.0
            elif z >= 51.5:
                u = smoothstep(51.5, 58.0, z)
                W[vi, sp3_i], W[vi, sp2_i] = u, 1.0 - u
            elif z >= 45.0:
                u = smoothstep(45.0, 51.5, z)
                W[vi, sp2_i], W[vi, sp1_i] = u, 1.0 - u
            else:
                u = smoothstep(37.5, 45.0, z)
                w_sp1 = 0.15 + 0.85 * u
                w_pel = 1.0 - w_sp1
                side_t = max(-1.0, min(1.0, float(v.co.y) / 7.5))
                drop_h = 1.0 - smoothstep(35.0, 41.5, z)
                w_ll = drop_h * max(0.0, side_t) * 0.10
                w_lr = drop_h * max(0.0, -side_t) * 0.10
                W[vi, sp1_i] = w_sp1
                W[vi, pel_i] = max(0.0, w_pel - w_ll - w_lr)
                if w_ll > 1e-4:
                    W[vi, lu_l] = w_ll
                if w_lr > 1e-4:
                    W[vi, lu_r] = w_lr
        dm = (deg > 0) & cape_drape_mask
        for _ in range(3):
            nb_sum = np.zeros_like(W)
            np.add.at(nb_sum, e0, W[e1])
            W[dm] = 0.65 * W[dm] + 0.35 * (nb_sum[dm] / deg[dm, None])
            W /= np.maximum(np.sum(W, axis=1, keepdims=True), 1e-8)

    smooth_mask = (deg > 0) & (~crisp_face_mask) & (~cape_vert_mask)
    for _ in range(4):
        nb_sum = np.zeros_like(W)
        np.add.at(nb_sum, e0, W[e1])
        W[smooth_mask] = 0.58 * W[smooth_mask] + 0.42 * (nb_sum[smooth_mask] / deg[smooth_mask, None])
        W /= np.maximum(np.sum(W, axis=1, keepdims=True), 1e-8)

    weld_coincident_seam_weights(baked_mesh, W, cape_vert_mask, sp3_i, neck_i, head_i)

    # Distribute arm_upper_L/R weights onto arm_upper_*_TWIST / TWIST1
    for side in ("L", "R"):
        au_i = bone_to_idx[f"arm_upper_{side}"]
        tw0_i = bone_to_idx[f"arm_upper_{side}_TWIST"]
        tw1_i = bone_to_idx[f"arm_upper_{side}_TWIST1"]
        p_sh, p_elb, _ = baked_arm_pts[side]
        u_seg = p_elb - p_sh
        u_len, u_ax = u_seg.length, u_seg.normalized()
        for vi, v in enumerate(baked_mesh.vertices):
            w_au = float(W[vi, au_i])
            if w_au > 1e-5:
                u_s = (v.co - p_sh).dot(u_ax) / u_len
                if u_s <= 0.42:
                    W[vi, tw0_i] += w_au
                    W[vi, au_i] = 0.0
                elif u_s <= 0.72:
                    t = smoothstep(0.42, 0.72, u_s)
                    W[vi, tw0_i] += w_au * (1.0 - t)
                    W[vi, tw1_i] += w_au * t
                    W[vi, au_i] = 0.0
                elif u_s <= 0.96:
                    t = smoothstep(0.72, 0.96, u_s)
                    W[vi, tw1_i] += w_au * (1.0 - t)
                    W[vi, au_i] = w_au * t

    hand_bone_set = {n for n in cs2_bone_names if n.startswith(("hand_", "finger_"))}
    vert_hand_weight = np.zeros(n_verts, dtype=np.float32)
    bone_hit_counts: dict[str, int] = {}
    for vi in range(n_verts):
        row = W[vi]
        nz = np.where(row > 1e-4)[0]
        top = nz[np.argsort(-row[nz])[:4]] if len(nz) > 4 else nz
        vals = row[top]
        tot = float(np.sum(vals))
        for bi, w in zip(top, vals):
            bn = cs2_bone_names[int(bi)]
            nw = float(w) / tot
            cs2_vgs[bn].add([vi], nw, "REPLACE")
            bone_hit_counts[bn] = bone_hit_counts.get(bn, 0) + 1
            if bn in hand_bone_set:
                vert_hand_weight[vi] += nw

    # BodyGroup face classification along CS2 exact arm_lower -> hand axis
    arm_geom = {}
    for side in ("L", "R"):
        pu, _, _ = baked_arm_pts[side]
        pl = Vector(cs2_by_name[f"arm_lower_{side}"]["world_pos"])
        ph = Vector(cs2_by_name[f"hand_{side}"]["world_pos"])
        arm_geom[side] = (pu, pl, ph, (pl - pu), (ph - pl))

    keep_tp_body, keep_tp_gloves, keep_fp_sleeves, keep_fp_gloves = [], [], [], []
    excl_wrist_regs = cfg.get("exclude_gloved_wrist_regions", [])
    for poly in baked_mesh.polygons:
        c = poly.center
        is_excl_mat = (poly.material_index in exclude_fp_mats) or any(exclude_vert_mask[vi] for vi in poly.vertices)
        is_gloved_excl = (poly.material_index in exclude_gloved_mats) or any(gloved_excl_bone_mask[vi] for vi in poly.vertices)
        is_cape_p = any(cape_vert_mask[vi] for vi in poly.vertices)
        hw = sum(vert_hand_weight[vi] for vi in poly.vertices) / len(poly.vertices)

        in_hand_zone = in_hand_overlap = in_fp_sleeve = in_fp_hand_band = False
        for side in ("L", "R"):
            pu, pl, _ph, u_seg, f_seg = arm_geom[side]
            f_len, f_ax = f_seg.length, f_seg.normalized()
            u_len, u_ax = u_seg.length, u_seg.normalized()

            df_c = c - pl
            sf_c = df_c.dot(f_ax) / f_len
            rf_c = (df_c - f_ax * df_c.dot(f_ax)).length
            sf_max = max(((baked_mesh.vertices[vi].co - pl).dot(f_ax) / f_len) for vi in poly.vertices)

            du_c = c - pu
            su_c = du_c.dot(u_ax) / u_len
            ru_c = (du_c - u_ax * du_c.dot(u_ax)).length

            if not is_cape_p:
                wrist_cut = min(trim_wrist_mats.get(poly.material_index, 0.935), 0.935)
                is_wide_cuff = (sf_c > 0.82 and rf_c > 1.32)
                if ((sf_max > wrist_cut or sf_c > (wrist_cut - 0.015)) and rf_c < 5.8) or (is_wide_cuff and rf_c < 5.8):
                    in_hand_zone = True
                if sf_max > 0.920 and rf_c < 5.5:
                    in_hand_overlap = True
                if not is_excl_mat and ((0.16 <= su_c <= 1.08 and ru_c <= 3.05) or (-0.06 <= sf_c <= 0.915 and sf_max <= 0.922 and rf_c <= 2.95)) and not in_hand_zone:
                    in_fp_sleeve = True
                elif not is_excl_mat and (sf_c > 0.915 or sf_max > 0.922) and sf_c <= wrist_cut and rf_c <= 2.95:
                    in_fp_hand_band = True

        if excl_wrist_regs and not in_hand_zone:
            pm_name = baked_mesh.materials[poly.material_index].name if poly.material_index < len(baked_mesh.materials) and baked_mesh.materials[poly.material_index] else ""
            for reg in excl_wrist_regs:
                if pm_name in reg["mats"]:
                    _, r_pl, _, _, r_fseg = arm_geom[reg["side"]]
                    r_flen, r_fax = r_fseg.length, r_fseg.normalized()
                    r_df = c - r_pl
                    r_s = r_df.dot(r_fax) / r_flen
                    r_rad = (r_df - r_fax * r_df.dot(r_fax)).length
                    if reg["s_min"] <= r_s <= reg["s_max"] and r_rad <= reg["r_max"]:
                        in_hand_zone = True
                        in_fp_sleeve = False
                        break

        if is_gloved_excl:
            in_hand_zone = True
            in_fp_sleeve = False
        if not is_excl_mat and not is_cape_p and hw >= 0.95 and in_hand_overlap:
            in_hand_zone = True

        keep_tp_body.append(not in_hand_zone)
        keep_tp_gloves.append(in_hand_zone)
        keep_fp_sleeves.append(in_fp_sleeve and not in_hand_zone)
        keep_fp_gloves.append(in_hand_zone or (in_fp_hand_band and not in_fp_sleeve))

    # Optional asymmetric hollow-forearm skin bridge
    bfg_cfg = cfg.get("bridge_forearm_gap")
    if bfg_cfg:
        side = bfg_cfg["side"]
        target_mat = bfg_cfg["mat"]
        mat_idx_bfg = next((i for i, m in enumerate(baked_mesh.materials) if m and m.name == target_mat), None)
        if mat_idx_bfg is not None:
            _, pl, _, _, f_seg = arm_geom[side]
            f_len, f_ax = f_seg.length, f_seg.normalized()
            ref_up = Vector((1.0, 0.0, 0.0)) if abs(f_ax.z) > 0.9 else Vector((0.0, 0.0, 1.0))
            e1_v = f_ax.cross(ref_up).normalized()
            e2_v = f_ax.cross(e1_v).normalized()

            bm_b = bmesh.new()
            bm_b.from_mesh(baked_mesh)
            dlayer_b = bm_b.verts.layers.deform.verify()
            uv_b = bm_b.loops.layers.uv.verify()

            def _collect_ring(s_rng):
                pts = []
                for ed in bm_b.edges:
                    if not ed.is_boundary or not any(f.material_index == mat_idx_bfg for f in ed.link_faces):
                        continue
                    for bv in ed.verts:
                        d = bv.co - pl
                        s = d.dot(f_ax) / f_len
                        rv = d - f_ax * (s * f_len)
                        if s_rng[0] <= s <= s_rng[1] and 0.25 <= rv.length <= bfg_cfg["r_max"]:
                            th = math.atan2(rv.dot(e2_v), rv.dot(e1_v))
                            uv_pt = next(
                                ((float(lp[uv_b].uv.x), float(lp[uv_b].uv.y))
                                 for lf in bv.link_faces if lf.material_index == mat_idx_bfg
                                 for lp in lf.loops if lp.vert == bv),
                                None,
                            )
                            if uv_pt is not None:
                                pts.append((th, s, rv.length, uv_pt[0], uv_pt[1]))
                pts.sort(key=lambda x: x[0])
                return pts

            r_lo, r_hi = _collect_ring(bfg_cfg["s_lo_range"]), _collect_ring(bfg_cfg["s_hi_range"])
            if len(r_lo) >= 6 and len(r_hi) >= 6:
                def _interp(ring, th):
                    ths = [p[0] - 2 * math.pi for p in ring] + [p[0] for p in ring] + [p[0] + 2 * math.pi for p in ring]
                    vals = ring + ring + ring
                    for k in range(len(ths) - 1):
                        if ths[k] <= th <= ths[k + 1]:
                            t = (th - ths[k]) / max(ths[k + 1] - ths[k], 1e-6)
                            a, b = vals[k], vals[k + 1]
                            return tuple(a[m] * (1.0 - t) + b[m] * t for m in (1, 2, 3, 4))
                    return ring[0][1], ring[0][2], ring[0][3], ring[0][4]

                vg_al = baked_obj.vertex_groups[f"arm_lower_{side}"].index
                vg_hd = baked_obj.vertex_groups[f"hand_{side}"].index
                for bv in bm_b.verts:
                    if not any(f.material_index == mat_idx_bfg for f in bv.link_faces):
                        continue
                    d_ex = bv.co - pl
                    s_ex = d_ex.dot(f_ax) / f_len
                    r_ex = (d_ex - f_ax * (s_ex * f_len)).length
                    if 0.64 <= s_ex <= 0.98 and r_ex <= bfg_cfg["r_max"] + 0.35:
                        dv_ex = bv[dlayer_b]
                        w_sum = dv_ex.get(vg_al, 0.0) + dv_ex.get(vg_hd, 0.0)
                        if w_sum > 0.50:
                            t_u = smoothstep(0.68, 1.00, s_ex)
                            dv_ex[vg_al], dv_ex[vg_hd] = w_sum * (1.0 - t_u), w_sum * t_u

                n_sec, n_rings = 24, 6
                grid_v, grid_uv = [], []
                for ri in range(n_rings):
                    frac = -0.08 + 1.16 * (ri / (n_rings - 1))
                    frac_uv = ri / (n_rings - 1)
                    rv_row, ruv_row = [], []
                    for si in range(n_sec):
                        th = -math.pi + 2 * math.pi * (si / n_sec)
                        s0, rad0, u0, v0 = _interp(r_lo, th)
                        s1, rad1, u1, v1 = _interp(r_hi, th)
                        s_cur = s0 + (s1 - s0) * frac
                        r_cur = rad0 + (rad1 - rad0) * frac_uv
                        co = pl + f_ax * (s_cur * f_len) + (e1_v * math.cos(th) + e2_v * math.sin(th)) * r_cur
                        bv = bm_b.verts.new(co)
                        w_hd = smoothstep(0.68, 1.00, s_cur)
                        bv[dlayer_b][vg_al] = max(0.0, 1.0 - w_hd)
                        if w_hd > 1e-4:
                            bv[dlayer_b][vg_hd] = w_hd
                        rv_row.append(bv)
                        ruv_row.append((u0 + (u1 - u0) * frac_uv, v0 + (v1 - v0) * frac_uv))
                    grid_v.append(rv_row)
                    grid_uv.append(ruv_row)

                for ri in range(n_rings - 1):
                    for si in range(n_sec):
                        sn = (si + 1) % n_sec
                        vs_q = (grid_v[ri][si], grid_v[ri][sn], grid_v[ri + 1][sn], grid_v[ri + 1][si])
                        uvs_q = (grid_uv[ri][si], grid_uv[ri][sn], grid_uv[ri + 1][sn], grid_uv[ri + 1][si])
                        fc = (vs_q[0].co + vs_q[1].co + vs_q[2].co + vs_q[3].co) * 0.25
                        rad_out = (fc - pl) - f_ax * (fc - pl).dot(f_ax)
                        if (vs_q[1].co - vs_q[0].co).cross(vs_q[2].co - vs_q[0].co).dot(rad_out) < 0.0:
                            vs_q, uvs_q = vs_q[::-1], uvs_q[::-1]
                        nf = bm_b.faces.new(vs_q)
                        nf.material_index = mat_idx_bfg
                        nf.smooth = True
                        for lp, uv_pt in zip(nf.loops, uvs_q):
                            lp[uv_b].uv = uv_pt
                        keep_tp_body.append(True); keep_tp_gloves.append(False)
                        keep_fp_sleeves.append(True); keep_fp_gloves.append(False)
                bm_b.normal_update()
                bm_b.to_mesh(baked_mesh)
                baked_mesh.update()
            bm_b.free()

    # Optional BVHTree harmonic scalp cavity plug (seals horn/ear sockets cleanly without a swim-cap bulge).
    fsc_cfg = cfg.get("fill_scalp_cavities")
    if fsc_cfg:
        hair_idxs = {i for i, m in enumerate(baked_mesh.materials) if m and m.name in set(fsc_cfg["mats"])}
        if hair_idxs:
            primary_h = min(hair_idxs)
            ctr = Vector(fsc_cfg["head_ctr"])
            z_min_sc = float(fsc_cfg.get("z_min", 74.8))
            x_front = float(fsc_cfg.get("x_front_limit", -0.55))

            bm_sc = bmesh.new()
            bm_sc.from_mesh(baked_mesh)
            bm_h = bmesh.new()
            vmap_h = {}
            for f in bm_sc.faces:
                if f.material_index not in hair_idxs or f.calc_center_median().z < 72.2:
                    continue
                fvs = [vmap_h.setdefault(v.index, bm_h.verts.new(v.co)) for v in f.verts]
                try:
                    bm_h.faces.new(fvs)
                except ValueError:
                    pass
            bm_h.normal_update()
            hair_bvh = BVHTree.FromBMesh(bm_h)
            bm_h.free()

            n_az, n_el = 72, 26
            el_min, el_max = math.radians(float(fsc_cfg.get("el_min_deg", 20.0))), math.radians(88.0)
            u0, u1 = fsc_cfg["uv_u_range"]
            v0, v1 = fsc_cfg["uv_v_range"]
            dirs = np.zeros((n_el, n_az, 3), dtype=np.float64)
            is_hole = np.zeros((n_el, n_az), dtype=bool)
            r_hit = np.full((n_el, n_az), np.nan, dtype=np.float64)
            for ei in range(n_el):
                el = el_min + (el_max - el_min) * (ei / (n_el - 1))
                ce, se = math.cos(el), math.sin(el)
                for ai in range(n_az):
                    az = -math.pi + 2 * math.pi * (ai / n_az)
                    dv = Vector((ce * math.cos(az), ce * math.sin(az), se))
                    dirs[ei, ai] = (dv.x, dv.y, dv.z)
                    loc, _, _, dist = hair_bvh.ray_cast(ctr, dv, 6.8)
                    if loc is not None and 2.5 <= dist <= 6.2:
                        r_hit[ei, ai] = float(dist)
                    else:
                        est_p = ctr + dv * 4.7
                        if est_p.x <= x_front and est_p.z >= z_min_sc:
                            is_hole[ei, ai] = True
                        else:
                            r_hit[ei, ai] = 4.6

            valid_rs = r_hit[~np.isnan(r_hit)]
            r_grid = np.where(np.isnan(r_hit), float(np.median(valid_rs)) if len(valid_rs) else 4.7, r_hit).copy()
            for _ in range(50):
                nxt = r_grid.copy()
                for ei in range(n_el):
                    for ai in range(n_az):
                        if is_hole[ei, ai]:
                            nxt[ei, ai] = 0.25 * (
                                r_grid[ei, (ai - 1) % n_az] + r_grid[ei, (ai + 1) % n_az]
                                + r_grid[max(0, ei - 1), ai] + r_grid[min(n_el - 1, ei + 1), ai]
                            )
                r_grid = nxt

            def _dilate(mask):
                out = mask.copy()
                for ei in range(n_el):
                    for ai in range(n_az):
                        if mask[ei, ai]:
                            out[max(0, ei - 1):min(n_el, ei + 2), (ai - 1) % n_az] = True
                            out[max(0, ei - 1):min(n_el, ei + 2), ai] = True
                            out[max(0, ei - 1):min(n_el, ei + 2), (ai + 1) % n_az] = True
                return out

            near1 = _dilate(is_hole)
            near2 = _dilate(near1)
            r_final = r_grid.copy()
            r_final[is_hole] += 0.015
            r_final[(~is_hole) & near1] -= 0.08
            r_final[(~near1) & near2] -= 0.18

            dlayer_s = bm_sc.verts.layers.deform.verify()
            uv_s = bm_sc.loops.layers.uv.verify()
            vg_head = baked_obj.vertex_groups["head_0"].index
            vgrid = [[None] * n_az for _ in range(n_el)]
            uvgrid = [[None] * n_az for _ in range(n_el)]
            for ei in range(n_el):
                for ai in range(n_az):
                    if not near2[ei, ai]:
                        continue
                    dv = Vector(dirs[ei, ai].tolist())
                    co = ctr + dv * float(r_final[ei, ai])
                    bv = bm_sc.verts.new(co)
                    bv[dlayer_s][vg_head] = 1.0
                    vgrid[ei][ai] = bv
                    zt = smoothstep(z_min_sc, 78.8, float(co.z))
                    ut = max(0.0, min(1.0, 0.5 + 0.40 * float(dv.y)))
                    uvgrid[ei][ai] = (u0 + (u1 - u0) * ut, v0 + (v1 - v0) * zt)
            for ei in range(n_el - 1):
                for ai in range(n_az):
                    an = (ai + 1) % n_az
                    if not (near1[ei, ai] or near1[ei, an] or near1[ei + 1, an] or near1[ei + 1, ai]):
                        continue
                    vs_q = (vgrid[ei][ai], vgrid[ei][an], vgrid[ei + 1][an], vgrid[ei + 1][ai])
                    if any(v is None for v in vs_q):
                        continue
                    uvs_q = (uvgrid[ei][ai], uvgrid[ei][an], uvgrid[ei + 1][an], uvgrid[ei + 1][ai])
                    fc = (vs_q[0].co + vs_q[1].co + vs_q[2].co + vs_q[3].co) * 0.25
                    if (vs_q[1].co - vs_q[0].co).cross(vs_q[2].co - vs_q[0].co).dot(fc - ctr) < 0.0:
                        vs_q, uvs_q = vs_q[::-1], uvs_q[::-1]
                    nf = bm_sc.faces.new(vs_q)
                    nf.material_index = primary_h
                    nf.smooth = True
                    for lp, uv_pt in zip(nf.loops, uvs_q):
                        lp[uv_s].uv = uv_pt
                    keep_tp_body.append(True); keep_tp_gloves.append(False)
                    keep_fp_sleeves.append(False); keep_fp_gloves.append(False)
            bm_sc.normal_update()
            bm_sc.to_mesh(baked_mesh)
            baked_mesh.update()
            bm_sc.free()

    # Anchor ALL remaining unskinned CS2 bones (wpnPivot, fingers, *_TWIST) with single-bone 0.0001-in triangles -> 94/94 FbxClusters!
    unskinned = [bn for bn in cs2_bone_names if bone_hit_counts.get(bn, 0) == 0]
    if unskinned:
        bm_anc = bmesh.new()
        bm_anc.from_mesh(baked_mesh)
        dlayer = bm_anc.verts.layers.deform.verify()
        vg_idx_map = {bn: baked_obj.vertex_groups[bn].index for bn in cs2_bone_names}
        valid_mat = next(iter({p.material_index for p in baked_mesh.polygons}), 0)
        for bn in unskinned:
            bp = Vector(cs2_by_name[bn]["world_pos"])
            v0 = bm_anc.verts.new((bp.x, bp.y, bp.z))
            v1 = bm_anc.verts.new((bp.x + 0.0001, bp.y, bp.z))
            v2 = bm_anc.verts.new((bp.x, bp.y + 0.0001, bp.z))
            vgi = vg_idx_map[bn]
            v0[dlayer][vgi] = 1.0
            v1[dlayer][vgi] = 1.0
            v2[dlayer][vgi] = 1.0
            f = bm_anc.faces.new((v0, v1, v2))
            f.material_index = valid_mat
            keep_tp_body.append(True); keep_tp_gloves.append(False)
            keep_fp_sleeves.append(False); keep_fp_gloves.append(False)
        bm_anc.to_mesh(baked_mesh)
        bm_anc.free()
        baked_mesh.update()

    # Lossless identical-signature material slot merging + 5-tier PBR VMAT generation
    rel_mat_dir = f"materials/custom_agents/{cid}"
    mat_dir = content_root / rel_mat_dir
    if mat_dir.is_dir():
        for stale in mat_dir.glob(f"{cid}_mat_*.vmat"):
            stale.unlink(missing_ok=True)

    alpha_test_mats = set(cfg.get("alpha_test_materials", []))
    translucent_mats = set(cfg.get("translucent_materials", []))
    single_sided_mats = set(cfg.get("single_sided_materials", []))
    comp_skin_map = cfg.get("alpha_composite_skin_materials", {})

    used_mat_indices = {p.material_index for p in baked_mesh.polygons}
    sig_to_merged: dict[tuple, int] = {}
    old_to_merged: dict[int, int] = {}
    merged_records: list[dict] = []
    mat_remaps: list[tuple[str, str]] = []

    for idx, mat in enumerate(baked_mesh.materials):
        if mat is None or idx not in used_mat_indices:
            continue
        orig_name = mat.name
        tex_path = ""
        base_tint = (0.92, 0.90, 0.89)
        mmd_mat = getattr(mat, "mmd_material", None)
        if mmd_mat is not None and hasattr(mmd_mat, "diffuse_color"):
            dc = mmd_mat.diffuse_color
            base_tint = (round(float(dc[0]), 3), round(float(dc[1]), 3), round(float(dc[2]), 3))
        if mat.use_nodes and mat.node_tree:
            for nd in mat.node_tree.nodes:
                if nd.type == "TEX_IMAGE" and nd.image is not None:
                    fp = bpy.path.abspath(nd.image.filepath)
                    if nd.name == "mmd_base_tex" and os.path.exists(fp):
                        tex_path = fp
                        break
                    if not tex_path and "toon" not in nd.name.lower() and "sphere" not in nd.name.lower() and os.path.exists(fp):
                        tex_path = fp

        comp_skin = comp_skin_map.get(orig_name)
        if comp_skin is not None:
            alpha_mode = "opaque"
        elif orig_name in translucent_mats:
            alpha_mode = "translucent"
        elif orig_name in alpha_test_mats:
            alpha_mode = "alpha_test"
        else:
            alpha_mode = "opaque"

        pbr_tier = classify_pbr_tier(orig_name, cfg)
        render_bf = orig_name not in single_sided_mats
        norm_path = resolve_ue4_normal_path(cfg, str(pmx_path), tex_path)
        tex_hash = hashlib.md5(os.path.abspath(tex_path).encode("utf-8")).hexdigest()[:8] if (tex_path and os.path.exists(tex_path)) else ""
        norm_hash = hashlib.md5(os.path.abspath(norm_path).encode("utf-8")).hexdigest()[:8] if norm_path else ""

        sig = (tex_hash if tex_hash else ("SOLID", base_tint), norm_hash, pbr_tier, alpha_mode, render_bf, tuple(comp_skin) if comp_skin else None)
        if sig not in sig_to_merged:
            m_idx = len(merged_records)
            sig_to_merged[sig] = m_idx
            slot_name = f"{cid}_mat_{m_idx:02d}"
            vmat_rel = write_tga_and_vmat(
                content_root, mat_dir, rel_mat_dir, slot_name, tex_path, alpha_mode, pbr_tier,
                base_tint=base_tint, render_backfaces=render_bf, src_norm_path=norm_path, composite_skin_rgb=comp_skin,
            )
            mat_remaps.append((slot_name, vmat_rel))
            merged_records.append({
                "slot_index": m_idx, "slot_name": slot_name, "vmat_rel": vmat_rel,
                "pbr_tier": pbr_tier, "alpha_mode": alpha_mode, "render_backfaces": render_bf,
                "pmx_mat_names": [orig_name],
            })
        else:
            m_idx = sig_to_merged[sig]
            merged_records[m_idx]["pmx_mat_names"].append(orig_name)
        old_to_merged[idx] = m_idx

    # Blender 4.2 safety: snapshot material_index BEFORE materials.clear(), then restore via foreach_set!
    poly_new_mi = [old_to_merged.get(p.material_index, 0) for p in baked_mesh.polygons]
    baked_mesh.materials.clear()
    for rec in merged_records:
        baked_mesh.materials.append(bpy.data.materials.new(name=rec["slot_name"]))
    if poly_new_mi:
        baked_mesh.polygons.foreach_set("material_index", poly_new_mi)
    baked_mesh.update()
    print(f"  [MatMerge] {len(used_mat_indices)} raw PMX slots -> {len(merged_records)} merged PBR slots")

    # Clear inverted PMX custom split normals for clean PBR shading
    if baked_mesh.has_custom_normals:
        bpy.context.view_layer.objects.active = baked_obj
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
        for p in baked_mesh.polygons:
            p.use_smooth = True
        baked_mesh.update()

    # Pre-rotate mesh & CS2 armature -90 deg Z to cancel Source 2 FBX +90 deg Z import
    baked_mesh.transform(Matrix.Rotation(math.radians(-90.0), 4, "Z"))
    baked_mesh.update()
    for o in list(bpy.data.objects):
        if o != baked_obj:
            bpy.data.objects.remove(o, do_unlink=True)

    cs2_arm = build_cs2_armature(ref_data["bones"], name="root", pre_rot_z_deg=-90.0)
    tp_body = duplicate_filtered_mesh(baked_obj, cs2_arm, "thirdperson_body", lambda p: keep_tp_body[p.index])
    tp_gloves = duplicate_filtered_mesh(baked_obj, cs2_arm, "thirdperson_default_gloves", lambda p: keep_tp_gloves[p.index])
    fp_sleeves = duplicate_filtered_mesh(baked_obj, cs2_arm, "firstperson_sleeves", lambda p: keep_fp_sleeves[p.index])
    fold_arm_twist_weights(fp_sleeves)
    fp_gloves = duplicate_filtered_mesh(baked_obj, cs2_arm, "firstperson_default_gloves_arms", lambda p: keep_fp_gloves[p.index])
    fold_arm_twist_weights(fp_gloves)

    rel_model_dir = f"agents/models/{cid}"
    model_dir = content_root / rel_model_dir
    # Invalidate any prior leg-warp state marker because thirdperson_body.fbx is rebuilt fresh here.
    leg_marker = model_dir / ".coaxial_leg_rig.json"
    if leg_marker.exists():
        leg_marker.unlink()
    export_submesh_fbx(cs2_arm, tp_body, model_dir / "thirdperson_body.fbx")
    export_submesh_fbx(cs2_arm, tp_gloves, model_dir / "thirdperson_default_gloves.fbx")
    export_submesh_fbx(cs2_arm, fp_sleeves, model_dir / "firstperson_sleeves.fbx")
    export_submesh_fbx(cs2_arm, fp_gloves, model_dir / "firstperson_default_gloves_arms.fbx")

    (model_dir / "slot_manifest.json").write_text(
        json.dumps({"character_id": cid, "raw_pmx_slots": len(used_mat_indices), "merged_slots": len(merged_records), "slots": merged_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    vmdl_text = generate_vmdl(rel_model_dir, mat_remaps, ref_data, import_scale=1.0)
    (model_dir / f"{cid}.vmdl").write_text(vmdl_text, encoding="utf-8")
    print(f"  [OK] Exported {cid}.vmdl + 4 BodyGroup FBXs ({len(mat_remaps)} PBR slots, 94/94 bones)")


def build_hidden_bare_arm_materials(content_root: pathlib.Path) -> None:
    """Generate 12 invisible bare_arm_*.vmat overrides so untouched Valve glove_*.vmdl_c hides male forearms cleanly."""
    bare_arm_names = [
        "bare_arm_44", "bare_arm_55", "bare_arm_66", "bare_arm_78",
        "bare_arm_103", "bare_arm_107", "bare_arm_113", "bare_arm_125",
        "bare_arm_133", "bare_arm_135", "bare_arm_jngl_vare", "bare_arm_pro_varf",
    ]
    mat_dir = content_root / "characters/models/shared/arms/bare_arms/materials"
    mat_dir.mkdir(parents=True, exist_ok=True)
    write_raw_tga(mat_dir / "bare_arm_hidden_trans.tga", 4, 4, bytes([0]) * 16, 8)
    write_solid_tga(mat_dir / "bare_arm_hidden_color.tga", 4, 4, (0, 0, 0))

    vmat_tpl = (
        "Layer0\n{\n"
        '\tshader "csgo_unlitgeneric.vfx"\n'
        "\tF_BLEND_MODE 2\n"
        "\tF_DISABLE_Z_BUFFERING 1\n"
        "\tF_DISABLE_Z_PREPASS 1\n"
        '\tg_bFogEnabled "1"\n'
        '\tg_flAlphaTestReference "0.500"\n'
        '\tg_flAntiAliasedEdgeStrength "1.000"\n'
        '\tg_flModelTintAmount "1.000"\n'
        '\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"\n'
        '\tTextureColor "characters/models/shared/arms/bare_arms/materials/bare_arm_hidden_color.tga"\n'
        '\tTextureTranslucency "characters/models/shared/arms/bare_arms/materials/bare_arm_hidden_trans.tga"\n'
        "}\n"
    )
    for name in bare_arm_names:
        (mat_dir / f"{name}.vmat").write_text(vmat_tpl, encoding="utf-8")
    print(f"[BareArmHide] Generated {len(bare_arm_names)} invisible bare_arm_*.vmat sources.")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description="Convert PMX character models to CS2 ModelDoc36 sources.")
    parser.add_argument("--config", type=pathlib.Path, required=True, help="Path to character config JSON")
    parser.add_argument("--only", type=str, default="", help="Optional comma-separated character IDs")
    args = parser.parse_args(argv)

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    content_root = (base_dir / doc["content_root"]).resolve()
    ref_json = (base_dir / doc["ref_json"]).resolve()
    ref_data = json.loads(ref_json.read_text(encoding="utf-8"))

    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    built = 0
    for ch in doc["characters"]:
        if only and ch["id"] not in only:
            continue
        build_character(ch, ref_data, content_root, base_dir)
        built += 1
    build_hidden_bare_arm_materials(content_root)
    print(f"\nCompleted {built} character model build(s).")


if __name__ == "__main__":
    main()
