#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
bone_classifier.py
Multilingual (Japanese / Chinese / English) PMX -> Counter-Strike 2 (Source 2)
94-bone skeleton classifier with strict priority and substring disambiguation.
"""
from __future__ import annotations

import re

# Clothing opening keywords that contain '口' (mouth) in Chinese/Japanese;
# must never be misclassified as head_0.
CLOTH_OPENING_WORDS = (
    "袖口", "领口", "領口", "胸口", "裙口", "裤口", "褲口", "衣口", "袋口",
)

# Chinese wrist-ornament keywords containing '腕' (which means upper-arm in Japanese MMD);
# returning None lets them fall back to their actual parent bone (forearm/wrist).
WRIST_ORNAMENT_WORDS = (
    "腕花", "手腕", "腕带", "腕帶", "腕环", "腕環", "腕饰", "腕飾", "腕表", "腕錶",
)

# Knee helper bones that should inherit their true parent bone rather than forcing leg_lower.
KNEE_HELPER_WORDS = (
    "ひざ補助", "膝補助", "膝辅", "膝輔",
)

SKIRT_PHYS_KEYWORDS = (
    "スカート", "skirt", "裙", "コート", "coat", "マント", "裾", "dress", "外套",
    "リボン", "帯", "带", "下擺", "下条带", "後擺", "后摆", "百褶", "飘带", "飄帶", "前带子",
)


def classify_mmd_to_cs2_bone(bname: str, name_j: str = "") -> str | None:
    """
    Map an MMD/PMX bone name (Blender .L/.R name and/or original Japanese/Chinese name_j)
    to its canonical CS2 worldmodel bone name, or return None to traverse up the parent chain.

    Priority order:
      1. Head / face / hair / earrings / hats (checked before side/finger rules so
         names like 'Ctr_R_Earring' never match 'ring', while guarding '袖口'/'领口' against '口').
      2. Neck ('首' excluding '手首' wrist and '足首' ankle).
      3. Sided limbs:
         - Fingers -> hand_{L/R} (keeps slender anime fingers clean on 3P weapon grips)
         - Forearm twist & elbows ('手捩', 'HandTwist', 'ひじ') -> arm_lower_{L/R}
         - Wrists ('手首', 'hand') -> hand_{L/R}
         - Pauldrons / shoulder armor ('腕甲', '肩甲') -> clavicle_{L/R}
         - Chinese wrist ornaments ('腕花', '手腕', ...) -> None (inherit parent)
         - Upper arm ('腕', 'arm') -> arm_upper_{L/R}
         - Clavicle ('肩') -> clavicle_{L/R}
         - Knee helpers ('ひざ補助') -> None (inherit parent)
         - Toes / ankles / knees / thighs -> ball / ankle / leg_lower / leg_upper
      4. Spine / torso / pelvis.
    """
    s = f"{bname}|{name_j}"
    low = s.lower()

    is_cloth_opening = any(w in s for w in CLOTH_OPENING_WORDS)
    if any(k in s or k in low for k in (
        "頭", "head", "髪", "髮", "发", "hair", "目", "eye", "眉", "舌", "tongue",
        "歯", "齿", "teeth", "耳", "earring", "イヤリング", "眼鏡", "眼镜", "帽", "hat",
        "ahoge", "前髪", "後髪", "横髪", "もみあげ", "头纱", "頭巾", "头巾", "发带", "劉海", "刘海", "馬尾",
    )) or ("口" in s and not is_cloth_opening):
        return "head_0"

    if ("首" in s and "手首" not in s and "足首" not in s) or any(
        k in s or k in low for k in ("neck", "襟", "collar", "choker")
    ):
        return "neck_0"

    clean = re.sub(r"^(_dummy_|_shadow_|\+)", "", bname)
    low_clean = clean.lower()
    is_l = (
        clean.endswith(".L")
        or "左" in s
        or bool(re.search(r"(?:^|[._\-\s|])(l|left)(?:$|[._\-\s|])", low))
        or low_clean.startswith(("l_", "left_"))
    )
    is_r = (
        clean.endswith(".R")
        or "右" in s
        or bool(re.search(r"(?:^|[._\-\s|])(r|right)(?:$|[._\-\s|])", low))
        or low_clean.startswith(("r_", "right_"))
    )
    side = "L" if (is_l and not is_r) else ("R" if (is_r and not is_l) else None)

    if side:
        if any(k in s or k in low for k in (
            "親指", "人指", "中指", "薬指", "小指", "thumb", "index", "middle", "pinky", "little",
        )) or re.search(r"(?:^|[^a-z])ring(?:[^a-z]|$)", low):
            return f"hand_{side}"

        if any(k in s or k in low for k in (
            "腕捩", "upperarmtwist", "upper_arm_twist",
        )):
            return f"arm_upper_{side}"

        if any(k in s or k in low for k in (
            "手捩", "handtwist", "forearmtwist", "forearm_twist", "ひじ", "肘",
            "elbow", "forearm", "lowerarm", "lower_arm", "前腕",
        )):
            return f"arm_lower_{side}"

        if any(k in s or k in low for k in ("手首", "wrist", "hand")):
            return f"hand_{side}"

        if any(k in s or k in low for k in ("腕甲", "肩甲", "pauldron", "荷叶边", "肩輔", "肩亲")):
            return f"clavicle_{side}"

        if any(w in s for w in WRIST_ORNAMENT_WORDS):
            return None

        if any(k in s or k in low for k in ("腕", "upperarm", "upper_arm", "arm")):
            return f"arm_upper_{side}"

        if any(k in s or k in low for k in ("肩", "shoulder", "clavicle")):
            return f"clavicle_{side}"

        if any(w in s for w in KNEE_HELPER_WORDS):
            return None

        if any(k in s or k in low for k in ("つま先", "足先", "toe")):
            return f"ball_{side}"

        if any(k in s or k in low for k in ("足首", "ankle", "foot")):
            return f"ankle_{side}"

        if any(k in s or k in low for k in ("ひざ", "膝", "knee", "calf", "shin", "lowerleg", "lower_leg", "すね")):
            return f"leg_lower_{side}"

        if any(k in s or k in low for k in ("足", "もも", "腿", "thigh", "upperleg", "upper_leg", "leg")):
            return f"leg_upper_{side}"

    if any(k in s or k in low for k in ("上半身2", "上半身２", "chest", "spine3", "spine_3", "胸")):
        return "spine_3"
    if any(k in s or k in low for k in ("上半身1", "上半身１", "spine2", "spine_2")):
        return "spine_2"
    if any(k in s or k in low for k in ("上半身", "torso", "spine1", "spine_1")):
        return "spine_1"
    if any(k in s or k in low for k in ("下半身", "腰", "センター", "グルーブ", "pelvis", "hips", "hip", "spine0", "spine_0")):
        return "pelvis"

    return None


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if abs(edge1 - edge0) < 1e-6:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def linear_coaxial_warp_z(
    z: float,
    crotch_z: float,
    target_crotch_z: float,
    knee_z: float = 21.17,
    z_high: float = 56.0,
) -> float:
    """
    Constant-slope piecewise-linear vertical coaxial alignment from anatomical crotch_z
    to CS2 hip pivot target_crotch_z (~39.3..39.7 in), preserving knee_z and upper torso.
    Constant slope avoids mid-thigh radial bulges or nonlinear curvature artifacts.
    """
    if z <= knee_z or z >= z_high:
        return z
    dz = target_crotch_z - crotch_z
    if z <= crotch_z:
        return z + dz * ((z - knee_z) / (crotch_z - knee_z))
    return z + dz * ((z_high - z) / (z_high - crotch_z))
