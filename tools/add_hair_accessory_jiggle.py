#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
add_hair_accessory_jiggle.py
Adds native CS2 Source 2 `FeModel` / `JiggleBone` softbody physics + 5 anatomical
`ClothShapeCapsule` body colliders to custom character models for flowing long hair
(`jiggle_hair_L/C/R`) and optional hanging tail/ribbon accessories (`jiggle_tail`).

Key invariants:
  - Preserves all 94 core CS2 bones identically (total 94 + N jiggle bones).
  - Strictly enforces <= 4 normalized bone weights per vertex (zero resourcecompiler warnings).
  - Idempotent: strips and rebuilds jiggle_* vertex groups and ModelDoc36 softbody blocks cleanly.

Usage:
  blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/character.example.json
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bone_classifier import smoothstep

CUSTOM_JIGGLE_PREFIXES = ("jiggle_hair_",)


def fbx_to_cs2(v: Vector) -> Vector:
    return Vector((-v.y, v.x, v.z))


def cs2_to_fbx(v: Vector) -> Vector:
    return Vector((v.y, -v.x, v.z))


def is_managed_jiggle(name: str) -> bool:
    return name.startswith(CUSTOM_JIGGLE_PREFIXES) or name == "jiggle_tail"


def canonicalize_mesh_materials(obj) -> None:
    """Merge duplicate .001/.002 Blender material suffixes safely (snapshots material_index before clear)."""
    me = obj.data
    base_names = []
    for m in me.materials:
        if m is None:
            base_names.append("")
        else:
            nm = m.name
            while "." in nm and nm.rsplit(".", 1)[1].isdigit():
                nm = nm.rsplit(".", 1)[0]
            base_names.append(nm)
    uniq, idx_remap = [], {}
    for old_i, bn in enumerate(base_names):
        if not bn:
            idx_remap[old_i] = 0
            continue
        if bn not in uniq:
            uniq.append(bn)
        idx_remap[old_i] = uniq.index(bn)
    new_indices = [idx_remap.get(p.material_index, 0) for p in me.polygons]
    me.materials.clear()
    for bn in uniq:
        me.materials.append(bpy.data.materials.get(bn) or bpy.data.materials.new(bn))
    if new_indices:
        me.polygons.foreach_set("material_index", new_indices)
    me.update()


def import_fbx_clean(fbx_path: pathlib.Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 0.01
    bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    assert len(meshes) == 1, f"Expected 1 mesh in {fbx_path}, got {len(meshes)}"
    had_managed_bones = bool(
        arms and any(is_managed_jiggle(b.name) for b in arms[0].data.bones)
    )
    obj = meshes[0]
    had_managed_vgs = any(is_managed_jiggle(vg.name) for vg in obj.vertex_groups)
    me = obj.data
    me.transform(obj.matrix_world.copy())
    obj.matrix_world = Matrix.Identity(4)
    obj.parent = None
    for m in list(obj.modifiers):
        obj.modifiers.remove(m)
    for o in list(bpy.data.objects):
        if o != obj:
            bpy.data.objects.remove(o, do_unlink=True)
    me.update()
    canonicalize_mesh_materials(obj)
    return obj, (had_managed_bones or had_managed_vgs)


def strip_managed_jiggle_weights(obj) -> None:
    to_del = [vg for vg in obj.vertex_groups if is_managed_jiggle(vg.name)]
    for vg in to_del:
        obj.vertex_groups.remove(vg)
    idx_to_vg = {vg.index: vg for vg in obj.vertex_groups}
    for v in obj.data.vertices:
        gs = [(g.group, g.weight) for g in v.groups if g.weight > 1e-5]
        if gs:
            tot = sum(w for _, w in gs)
            if abs(tot - 1.0) > 1e-3:
                for gi, w in gs:
                    idx_to_vg[gi].add([v.index], w / tot, "REPLACE")


def _in_tail_region(c: Vector, tail_reg: dict) -> bool:
    return (
        c.x < float(tail_reg.get("x_max", -6.2))
        and float(tail_reg.get("y_min", -14.0)) <= c.y <= float(tail_reg.get("y_max", 14.0))
        and float(tail_reg.get("z_min", 16.0)) <= c.z <= float(tail_reg.get("z_max", 41.5))
    )


def detect_hair_and_tail_bones(obj, enable_hair: bool, enable_tail: bool, tail_reg: dict | None = None) -> list[dict]:
    tail_reg = tail_reg or {}
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
    hair_l, hair_c, hair_r, tail_pts = [], [], [], []
    for v in obj.data.vertices:
        c = fbx_to_cs2(v.co)
        ws = {idx_to_name[g.group]: g.weight for g in v.groups if g.weight > 0.03 and g.group in idx_to_name}
        if enable_tail and ws.get("pelvis", 0.0) >= 0.72 and _in_tail_region(c, tail_reg):
            tail_pts.append(c)
            continue
        if enable_hair and ws.get("head_0", 0.0) >= 0.85 and c.z < 63.2 and c.x < -2.6:
            if c.y > 1.6:
                hair_l.append(c)
            elif c.y < -1.6:
                hair_r.append(c)
            else:
                hair_c.append(c)

    defs: list[dict] = []
    for zone, pts in (("L", hair_l), ("C", hair_c), ("R", hair_r)):
        if len(pts) < 80:
            continue
        arr = np.array([[p.x, p.y, p.z] for p in pts])
        z_hi = min(63.5, float(np.percentile(arr[:, 2], 92)))
        z_lo = float(np.percentile(arr[:, 2], 8))
        hlen = max(6.0, min(18.0, z_hi - z_lo))
        if hlen < 4.5:
            continue
        defs.append({
            "kind": "hair",
            "zone": zone,
            "bone_name": f"jiggle_hair_{zone}",
            "parent_bone": "head_0",
            "pos_cs2": [round(min(-3.8, float(np.median(arr[:, 0]))), 3), round(float(np.median(arr[:, 1])), 3), round(z_hi, 3)],
            "cX_cs2": [0.0, 0.0, -1.0], "cY_cs2": [0.0, 1.0, 0.0], "cZ_cs2": [1.0, 0.0, 0.0],
            "length": round(hlen, 2), "tip_mass": 2.4, "jiggle_type": 0,
            "min_yaw": -22.0, "max_yaw": 22.0, "yaw_stiffness": 64.0, "yaw_damping": 6.4, "yaw_bounce": 0.10,
            "min_pitch": -28.0, "max_pitch": 30.0, "pitch_stiffness": 58.0, "pitch_damping": 6.2, "pitch_bounce": 0.10,
            "angle_limit": 34.0, "along_stiffness": 150.0, "along_damping": 7.5,
            "has_collision": True, "radius0": 0.65, "radius1": 0.95,
        })

    if enable_tail and len(tail_pts) >= 50:
        tarr = np.array([[p.x, p.y, p.z] for p in tail_pts])
        root_pos = Vector((
            float(np.percentile(tarr[:, 0], 85)),
            float(np.median(tarr[:, 1])),
            float(np.percentile(tarr[:, 2], 85)),
        ))
        tip_pos = Vector((
            float(np.percentile(tarr[:, 0], 12)),
            float(np.median(tarr[:, 1])),
            float(np.percentile(tarr[:, 2], 12)),
        ))
        t_seg = tip_pos - root_pos
        tx = t_seg.normalized() if t_seg.length > 1.0 else Vector((-0.82, 0.0, -0.57)).normalized()
        up_ref = Vector((0.0, 0.0, 1.0)) if abs(tx.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        ty = up_ref.cross(tx).normalized()
        tz = tx.cross(ty).normalized()
        t_len = max(5.0, min(14.0, t_seg.length if t_seg.length > 1.0 else 7.5))
        defs.append({
            "kind": "tail",
            "bone_name": "jiggle_tail",
            "parent_bone": "pelvis",
            "pos_cs2": [round(root_pos.x, 3), round(root_pos.y, 3), round(root_pos.z, 3)],
            "cX_cs2": [round(tx.x, 4), round(tx.y, 4), round(tx.z, 4)],
            "cY_cs2": [round(ty.x, 4), round(ty.y, 4), round(ty.z, 4)],
            "cZ_cs2": [round(tz.x, 4), round(tz.y, 4), round(tz.z, 4)],
            "length": round(t_len, 2), "tip_mass": 1.4, "jiggle_type": 0,
            "min_yaw": -18.0, "max_yaw": 18.0, "yaw_stiffness": 225.0, "yaw_damping": 8.0, "yaw_bounce": 0.22,
            "min_pitch": -12.0, "max_pitch": 14.0, "pitch_stiffness": 245.0, "pitch_damping": 8.4, "pitch_bounce": 0.20,
            "angle_limit": 20.0, "along_stiffness": 180.0, "along_damping": 8.0,
            "has_collision": True, "radius0": 0.8, "radius1": 1.0,
        })
    return defs


def compute_weights(obj, jiggle_defs: list[dict], tail_reg: dict | None = None) -> dict[int, dict[str, float]]:
    tail_reg = tail_reg or {}
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
    hair_zones = {jd["zone"]: jd for jd in jiggle_defs if jd["kind"] == "hair"}
    tail_def = next((jd for jd in jiggle_defs if jd["bone_name"] == "jiggle_tail"), None)
    tail_root = Vector(tail_def["pos_cs2"]) if tail_def is not None else None
    tail_len = float(tail_def["length"]) if tail_def is not None else 7.5
    out: dict[int, dict[str, float]] = {}
    for vi, v in enumerate(obj.data.vertices):
        c = fbx_to_cs2(v.co)
        ws = {idx_to_name[g.group]: g.weight for g in v.groups if g.weight > 0.03 and g.group in idx_to_name}
        if tail_root is not None and ws.get("pelvis", 0.0) >= 0.72 and _in_tail_region(c, tail_reg):
            x_max = float(tail_reg.get("x_max", -6.2))
            z_max = float(tail_reg.get("z_max", 41.5))
            t_dist = smoothstep(x_max, x_max - 4.3, c.x) * smoothstep(z_max, z_max - 7.0, c.z)
            root_d = (c - tail_root).length
            w_t = 0.58 * smoothstep(1.8, max(5.5, tail_len * 1.15), root_d) * max(0.30, t_dist)
            if w_t > 0.02:
                out[vi] = {"jiggle_tail": w_t}
                continue
        if hair_zones and ws.get("head_0", 0.0) >= 0.85 and c.z < 63.4 and c.x < -2.6:
            z_ramp = max(smoothstep(63.4, 53.0, c.z), smoothstep(63.2, 57.0, c.z) * 0.65)
            jb_h: dict[str, float] = {}
            if "L" in hair_zones and c.y > 0.8:
                jb_h["jiggle_hair_L"] = smoothstep(0.8, 2.4, c.y)
            if "R" in hair_zones and c.y < -0.8:
                jb_h["jiggle_hair_R"] = smoothstep(-0.8, -2.4, c.y)
            if "C" in hair_zones and abs(c.y) < 3.0:
                jb_h["jiggle_hair_C"] = 1.0 - smoothstep(1.2, 3.0, abs(c.y))
            if not jb_h:
                best_k = min(hair_zones.keys(), key=lambda z: abs(c.y - hair_zones[z]["pos_cs2"][1]))
                jb_h[f"jiggle_hair_{best_k}"] = 1.0
            s = sum(jb_h.values())
            w_tot = 0.78 * z_ramp
            if w_tot > 0.02 and s > 1e-4:
                out[vi] = {k: (val / s) * w_tot for k, val in jb_h.items() if (val / s) * w_tot > 0.015}
    return out


def apply_weights_max4(obj, w_map: dict[int, dict[str, float]]) -> int:
    vg_by_name = {vg.name: vg for vg in obj.vertex_groups}
    for d in w_map.values():
        for bn in d:
            if bn not in vg_by_name:
                vg_by_name[bn] = obj.vertex_groups.new(name=bn)
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
    modified = 0
    for vi, jb_dict in w_map.items():
        v = obj.data.vertices[vi]
        old_gs = [g.group for g in v.groups]
        core = {idx_to_name[g.group]: g.weight for g in v.groups if g.weight > 1e-5 and g.group in idx_to_name and not is_managed_jiggle(idx_to_name[g.group])}
        ctot = sum(core.values())
        if ctot <= 1e-6:
            continue
        core = {k: val / ctot for k, val in core.items()}
        jb_sum = sum(jb_dict.values())
        if jb_sum > 0.90:
            jb_dict = {k: val * (0.90 / jb_sum) for k, val in jb_dict.items()}
            jb_sum = 0.90
        merged = {k: val * (1.0 - jb_sum) for k, val in core.items()}
        for k, val in jb_dict.items():
            merged[k] = merged.get(k, 0.0) + val
        top4 = sorted(merged.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(w for _, w in top4)
        for gi in old_gs:
            obj.vertex_groups[gi].remove([vi])
        for bn, w in top4:
            if w / tot > 1e-4:
                vg_by_name[bn].add([vi], w / tot, "REPLACE")
        modified += 1
    return modified


def build_armature_with_jiggle(cs2_bones: list[dict], jiggle_defs: list[dict]):
    arm_data = bpy.data.armatures.new("root")
    arm_obj = bpy.data.objects.new("root", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    q_pre = Quaternion((0.0, 0.0, 1.0), math.radians(-90.0))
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
        qx, qy, qz, qw = b["world_rot_xyzw"]
        wq = (q_pre @ Quaternion((qw, qx, qy, qz)).normalized()).normalized()
        rot3 = wq.to_matrix()
        cY, cZ = rot3.col[1].normalized(), rot3.col[2].normalized()
        ch = children_by_parent.get(b["index"], [])
        blen = 2.0
        if ch:
            dists = [((m_pre @ Vector(cs2_bones[ci]["world_pos"])) - wp).length for ci in ch]
            blen = max(0.5, min(min((x for x in dists if x > 0.2), default=2.0), 4.0))
        eb.head = wp
        eb.tail = wp + cY * blen
        eb.align_roll(cZ)
        edit_bones[b["name"]] = eb

    for b in cs2_bones:
        if b["parent"] >= 0:
            edit_bones[b["name"]].parent = edit_bones[cs2_bones[b["parent"]]["name"]]

    for jd in jiggle_defs:
        eb = arm_data.edit_bones.new(jd["bone_name"])
        eb.use_connect = False
        eb.parent = edit_bones[jd["parent_bone"]]
        pos_fbx = cs2_to_fbx(Vector(jd["pos_cs2"]))
        cY_fbx = cs2_to_fbx(Vector(jd["cY_cs2"])).normalized()
        cZ_fbx = cs2_to_fbx(Vector(jd["cZ_cs2"])).normalized()
        eb.head = pos_fbx
        eb.tail = pos_fbx + cY_fbx * 2.5
        eb.align_roll(cZ_fbx)

    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def world_capsule_to_local(cs2_by_name: dict, parent_bone: str, p0_w: list[float], p1_w: list[float]):
    b = cs2_by_name[parent_bone]
    bp = Vector(b["world_pos"])
    qx, qy, qz, qw = b["world_rot_xyzw"]
    bq_inv = Quaternion((qw, qx, qy, qz)).normalized().inverted()
    lp0 = bq_inv @ (Vector(p0_w) - bp)
    lp1 = bq_inv @ (Vector(p1_w) - bp)
    return [round(lp0.x, 4), round(lp0.y, 4), round(lp0.z, 4)], [round(lp1.x, 4), round(lp1.y, 4), round(lp1.z, 4)]


def build_vmdl_softbody_blocks(jiggle_defs: list[dict], cs2_by_name: dict) -> str:
    jb_entries = []
    for jd in jiggle_defs:
        lines = [
            "\t\t\t\t\t{",
            '\t\t\t\t\t\t_class = "JiggleBone"',
            f'\t\t\t\t\t\tname = "jb_{jd["bone_name"]}"',
            f'\t\t\t\t\t\tjiggle_root_bone = "{jd["bone_name"]}"',
            f'\t\t\t\t\t\tjiggle_type = {jd["jiggle_type"]}',
            f'\t\t\t\t\t\tlength = {jd["length"]:.3f}',
            f'\t\t\t\t\t\ttip_mass = {jd["tip_mass"]:.3f}',
            "\t\t\t\t\t\thas_yaw_constraint = true",
            f'\t\t\t\t\t\tmin_yaw = {jd["min_yaw"]:.2f}',
            f'\t\t\t\t\t\tmax_yaw = {jd["max_yaw"]:.2f}',
            f'\t\t\t\t\t\tyaw_stiffness = {jd["yaw_stiffness"]:.2f}',
            f'\t\t\t\t\t\tyaw_damping = {jd["yaw_damping"]:.2f}',
            f'\t\t\t\t\t\tyaw_bounce = {jd["yaw_bounce"]:.2f}',
            "\t\t\t\t\t\tyaw_friction = 0.0",
            "\t\t\t\t\t\thas_pitch_constraint = true",
            f'\t\t\t\t\t\tmin_pitch = {jd["min_pitch"]:.2f}',
            f'\t\t\t\t\t\tmax_pitch = {jd["max_pitch"]:.2f}',
            f'\t\t\t\t\t\tpitch_stiffness = {jd["pitch_stiffness"]:.2f}',
            f'\t\t\t\t\t\tpitch_damping = {jd["pitch_damping"]:.2f}',
            f'\t\t\t\t\t\tpitch_bounce = {jd["pitch_bounce"]:.2f}',
            "\t\t\t\t\t\tpitch_friction = 0.0",
            "\t\t\t\t\t\thas_angle_constraint = true",
            f'\t\t\t\t\t\tangle_limit = {jd["angle_limit"]:.2f}',
            "\t\t\t\t\t\tallow_flex_length = false",
            f'\t\t\t\t\t\talong_stiffness = {jd["along_stiffness"]:.2f}',
            f'\t\t\t\t\t\talong_damping = {jd["along_damping"]:.2f}',
            "\t\t\t\t\t\thas_base_spring = false",
            "\t\t\t\t\t\thas_collision = true",
            "\t\t\t\t\t\tcloth_collision_layer0 = true",
            f'\t\t\t\t\t\tradius0 = {jd["radius0"]:.2f}',
            f'\t\t\t\t\t\tradius1 = {jd["radius1"]:.2f}',
            "\t\t\t\t\t},",
        ]
        jb_entries.append("\n".join(lines))

    capsule_specs = [
        ("col_torso",   "spine_2",     [-2.4,  0.0, 48.5], [-2.2,  0.0, 60.5], 3.7, 3.9),
        ("col_pelvis",  "pelvis",      [-2.5,  0.0, 39.5], [-2.5,  0.0, 47.0], 4.2, 3.8),
        ("col_thigh_L", "leg_upper_L", [-2.0,  4.0, 38.0], [-1.6,  4.3, 22.5], 2.8, 2.1),
        ("col_thigh_R", "leg_upper_R", [-2.0, -4.0, 38.0], [-1.6, -4.3, 22.5], 2.8, 2.1),
        ("col_head",    "head_0",      [-2.5,  0.0, 67.0], [-2.5,  0.0, 71.5], 3.3, 3.5),
    ]
    cap_entries = []
    for cname, pbone, p0w, p1w, r0, r1 in capsule_specs:
        lp0, lp1 = world_capsule_to_local(cs2_by_name, pbone, p0w, p1w)
        cap_entries.append(
            "\t\t\t\t\t{\n"
            '\t\t\t\t\t\t_class = "ClothShapeCapsule"\n'
            f'\t\t\t\t\t\tname = "{cname}"\n'
            f'\t\t\t\t\t\tparent_bone = "{pbone}"\n'
            f'\t\t\t\t\t\tpoint0 = [ {lp0[0]:.4f}, {lp0[1]:.4f}, {lp0[2]:.4f} ]\n'
            f'\t\t\t\t\t\tpoint1 = [ {lp1[0]:.4f}, {lp1[1]:.4f}, {lp1[2]:.4f} ]\n'
            f'\t\t\t\t\t\tradius0 = {r0:.2f}\n'
            f'\t\t\t\t\t\tradius1 = {r1:.2f}\n'
            "\t\t\t\t\t\tcollision_layer_0 = true\n"
            "\t\t\t\t\t},"
        )

    return (
        "\t\t\t{\n\t\t\t\t_class = \"JiggleBoneList\"\n\t\t\t\tchildren =\n\t\t\t\t[\n"
        + "\n".join(jb_entries)
        + "\n\t\t\t\t]\n\t\t\t},\n"
        "\t\t\t{\n\t\t\t\t_class = \"ClothShapeList\"\n\t\t\t\tchildren =\n\t\t\t\t[\n"
        + "\n".join(cap_entries)
        + "\n\t\t\t\t]\n\t\t\t},\n"
        "\t\t\t{\n\t\t\t\t_class = \"ClothParams\"\n"
        "\t\t\t\tdefault_gravity_scale = 0.22\n\t\t\t\tdefault_vel_air_drag = 0.030\n"
        "\t\t\t\tlocal_force = 1.85\n\t\t\t\tlocal_rotation = 1.45\n\t\t\t\talways_active = true\n\t\t\t},\n"
        "\t\t\t{\n\t\t\t\t_class = \"Softbody\"\n"
        "\t\t\t\tstiffness_on_ragdoll = 0.14\n\t\t\t\tmotion_smooth_cdt = 0.018\n\t\t\t},\n"
    )


def inject_softbody_into_vmdl(vmdl_path: pathlib.Path, blocks: str) -> None:
    txt = vmdl_path.read_text(encoding="utf-8")
    for cls in ("JiggleBoneList", "ClothShapeList", "ClothParams", "Softbody"):
        txt = re.sub(rf'\t\t\t\{{\r?\n\t\t\t\t_class = "{cls}".*?\r?\n\t\t\t\}},\r?\n', "", txt, flags=re.S)
    if blocks:
        anchor = '\t\t\t{\n\t\t\t\t_class = "BoneMarkupList"'
        idx = txt.find(anchor)
        if idx < 0:
            anchor = '\t\t\t{\r\n\t\t\t\t_class = "BoneMarkupList"'
            idx = txt.find(anchor)
        assert idx >= 0, f"BoneMarkupList anchor missing in {vmdl_path}"
        txt = txt[:idx] + blocks + txt[idx:]
    vmdl_path.write_text(txt, encoding="utf-8")


def _export_body_fbx(obj, cs2_bones: list[dict], jiggle_defs: list[dict], tp_p: pathlib.Path) -> None:
    canonicalize_mesh_materials(obj)
    arm = build_armature_with_jiggle(cs2_bones, jiggle_defs)
    obj.parent = arm
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.fbx(
        filepath=str(tp_p),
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


def process_character(cfg: dict, cs2_bones: list[dict], content_root: pathlib.Path) -> None:
    cid = cfg["id"]
    jcfg = cfg.get("jiggle", {})
    enable_hair = bool(jcfg.get("enable_hair", True))
    enable_tail = bool(jcfg.get("enable_tail", False))
    tail_reg = jcfg.get("tail_region", {})

    mdir = content_root / f"agents/models/{cid}"
    tp_p = mdir / "thirdperson_body.fbx"
    vmdl_p = mdir / f"{cid}.vmdl"
    assert tp_p.is_file() and vmdl_p.is_file()

    obj, had_prior_jiggle = import_fbx_clean(tp_p)
    strip_managed_jiggle_weights(obj)

    def _clear_and_sync(reason: str) -> None:
        if had_prior_jiggle:
            _export_body_fbx(obj, cs2_bones, [], tp_p)
        inject_softbody_into_vmdl(vmdl_p, "")
        print(f"  [CLEAN] {cid:22s}: {reason}" + (" (stripped prior jiggle bones)" if had_prior_jiggle else ""))

    if not (enable_hair or enable_tail):
        _clear_and_sync("jiggle disabled in config")
        return

    defs = detect_hair_and_tail_bones(obj, enable_hair=enable_hair, enable_tail=enable_tail, tail_reg=tail_reg)
    if not defs:
        _clear_and_sync("no qualifying hair/tail zones detected")
        return

    w_map = compute_weights(obj, defs, tail_reg=tail_reg)
    hit_counts: dict[str, int] = {}
    for d in w_map.values():
        for bn in d:
            hit_counts[bn] = hit_counts.get(bn, 0) + 1
    active_defs = [jd for jd in defs if hit_counts.get(jd["bone_name"], 0) >= 15]
    if not active_defs:
        _clear_and_sync("fewer than 15 weighted vertices for candidate jiggle zones")
        return

    active_names = {jd["bone_name"] for jd in active_defs}
    w_filtered = {vi: {k: val for k, val in d.items() if k in active_names} for vi, d in w_map.items()}
    w_filtered = {vi: d for vi, d in w_filtered.items() if d}
    n_mod = apply_weights_max4(obj, w_filtered)
    _export_body_fbx(obj, cs2_bones, active_defs, tp_p)

    cs2_by_name = {b["name"]: b for b in cs2_bones}
    inject_softbody_into_vmdl(vmdl_p, build_vmdl_softbody_blocks(active_defs, cs2_by_name))
    print(f"  [OK] {cid:22s}: skinned={n_mod:4d}v | bones={[jd['bone_name'] for jd in active_defs]} + 5 ClothShapeCapsules")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description="Add CS2 native FeModel hair/accessory JiggleBones.")
    parser.add_argument("--config", type=pathlib.Path, required=True)
    parser.add_argument("--only", type=str, default="")
    args = parser.parse_args(argv)

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    content_root = (base_dir / doc["content_root"]).resolve()
    cs2_bones = json.loads((base_dir / doc["ref_json"]).resolve().read_text(encoding="utf-8"))["bones"]
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    for ch in doc["characters"]:
        if only and ch["id"] not in only:
            continue
        process_character(ch, cs2_bones, content_root)


if __name__ == "__main__":
    main()
