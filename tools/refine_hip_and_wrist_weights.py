#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
refine_hip_and_wrist_weights.py
Applies two systemic CS2 rigging refinements across the 4 native BodyGroup FBXs:
  1. Constant-slope piecewise-linear coaxial leg alignment + pivot-level wide smooth outer-hip
     skinning (anchored at CS2 leg_upper_L/R Z = 39.05 in) + ankle re-anchoring (Z = 4.33 in)
     + seam-aware cluster-locked Laplacian smoothing. Eliminates both Loadout 20 deg stride
     outer-hip dents and 62 deg wide-squat hourglass creases while keeping legs sleek and linear.
  2. Forearm TiltTwist weight distribution across Valve's native forearm twist chain:
     `arm_lower -> arm_lower_TWIST (50%) -> arm_lower_TWIST1 (100%) -> hand`
     (keeps `hand_* == 0.0` on `firstperson_sleeves.fbx`). Eliminates candy-wrapper wrist pinch
     during CS2 180 deg knife/pistol weapon inspect animations.

Idempotent: tracks linear leg alignment state via `.coaxial_leg_rig.json` so re-runs invert
prior linear shifts cleanly before applying updated parameters.

Usage:
  blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/character.example.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import sys

import bpy
from mathutils import Matrix, Quaternion, Vector
from mathutils.kdtree import KDTree

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bone_classifier import linear_coaxial_warp_z, smoothstep

ARM_BONES = {
    "clavicle_L", "clavicle_R",
    "arm_upper_L", "arm_upper_R", "arm_upper_L_TWIST", "arm_upper_R_TWIST", "arm_upper_L_TWIST1", "arm_upper_R_TWIST1",
    "arm_lower_L", "arm_lower_R", "arm_lower_L_TWIST", "arm_lower_R_TWIST", "arm_lower_L_TWIST1", "arm_lower_R_TWIST1",
    "hand_L", "hand_R",
}


def fbx_to_cs2(v: Vector) -> Vector:
    return Vector((-v.y, v.x, v.z))


def invert_linear_warp_z(z_cur: float, prev: dict, knee_z: float = 21.17) -> float:
    cz = float(prev["crotch_z"])
    tcz = float(prev["target_crotch_z"])
    zh = float(prev["z_high"])
    if z_cur <= knee_z or z_cur >= zh:
        return z_cur
    lo, hi = knee_z, zh
    for _ in range(44):
        mid = 0.5 * (lo + hi)
        if linear_coaxial_warp_z(mid, cz, tcz, knee_z, zh) < z_cur:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def load_arm_axes_cs2(cs2_bones: list[dict]) -> dict:
    by_name = {b["name"]: b for b in cs2_bones}
    axes = {}
    for side in ("L", "R"):
        pl = Vector(by_name[f"arm_lower_{side}"]["world_pos"])
        ph = Vector(by_name[f"hand_{side}"]["world_pos"])
        seg = ph - pl
        axes[side] = (pl, ph, seg.normalized(), seg.length)
    return axes


def canonicalize_mesh_materials(obj) -> None:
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


def import_fbx_with_armature(fbx_path: pathlib.Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 0.01
    bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    assert len(meshes) == 1, f"Expected 1 mesh in {fbx_path}, got {len(meshes)}"
    mesh_obj = meshes[0]
    src_arm = arms[0] if arms else None
    me = mesh_obj.data
    me.transform(mesh_obj.matrix_world.copy())
    mesh_obj.matrix_world = Matrix.Identity(4)
    mesh_obj.parent = None
    for m in list(mesh_obj.modifiers):
        mesh_obj.modifiers.remove(m)
    me.update()
    canonicalize_mesh_materials(mesh_obj)
    return mesh_obj, src_arm


def build_cs2_armature_preserving_jiggle(cs2_bones: list[dict], src_arm):
    if src_arm is not None:
        src_arm.name = "_src_arm"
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
    core_names = set()
    for b in cs2_bones:
        core_names.add(b["name"])
        eb = arm_data.edit_bones.new(b["name"])
        eb.use_connect = False
        wp = m_pre @ Vector(b["world_pos"])
        qx, qy, qz, qw = b["world_rot_xyzw"]
        wq = (q_pre @ Quaternion((qw, qx, qy, qz)).normalized()).normalized()
        rot3 = wq.to_matrix()
        cY, cZ = rot3.col[1].normalized(), rot3.col[2].normalized()
        blen = 2.0
        ch = children_by_parent.get(b["index"], [])
        if ch:
            dists = [((m_pre @ Vector(cs2_bones[ci]["world_pos"])) - wp).length for ci in ch]
            blen = max(0.5, min(min((x for x in dists if x > 0.2), default=2.0), 4.0))
        eb.head = wp
        eb.tail = wp + cY * blen
        eb.align_roll(cZ)
        edit_bones[b["index"]] = eb

    for b in cs2_bones:
        if b["parent"] >= 0:
            edit_bones[b["index"]].parent = edit_bones[b["parent"]]

    # Preserve any existing jiggle_* bones from src_arm (e.g., hair/tail)
    if src_arm is not None:
        smw = src_arm.matrix_world
        for sb in src_arm.data.bones:
            if sb.name in core_names or not sb.name.startswith("jiggle_"):
                continue
            eb = arm_data.edit_bones.new(sb.name)
            eb.use_connect = False
            mat_w = smw @ sb.matrix_local
            eb.head = mat_w.translation.copy()
            cY = mat_w.to_3x3().col[1].normalized()
            cZ = mat_w.to_3x3().col[2].normalized()
            eb.tail = eb.head + cY * max(0.5, sb.length)
            eb.align_roll(cZ)
            if sb.parent and sb.parent.name in arm_data.edit_bones:
                eb.parent = arm_data.edit_bones[sb.parent.name]

    bpy.ops.object.mode_set(mode="OBJECT")
    assert arm_obj.name == "root", f"Expected armature named 'root', got {arm_obj.name}"
    return arm_obj


def export_fbx_clean(cs2_bones: list[dict], src_arm, mesh_obj, out_path: pathlib.Path) -> None:
    cs2_arm = build_cs2_armature_preserving_jiggle(cs2_bones, src_arm)
    for o in list(bpy.data.objects):
        if o not in (mesh_obj, cs2_arm):
            bpy.data.objects.remove(o, do_unlink=True)
    canonicalize_mesh_materials(mesh_obj)

    me = mesh_obj.data
    vgs = mesh_obj.vertex_groups
    if vgs:
        for v in me.vertices:
            all_ws = [(g.group, float(g.weight)) for g in v.groups]
            nz_ws = [(gi, gw) for gi, gw in all_ws if gw > 1e-5]
            if not nz_ws:
                continue
            nz_ws.sort(key=lambda x: -x[1])
            keep = nz_ws[:4]
            tot = sum(w for _, w in keep)
            if len(all_ws) <= 4 and len(nz_ws) == len(all_ws) and abs(tot - 1.0) <= 1e-3:
                continue
            keep_ids = {gi for gi, _ in keep}
            for gi, _ in all_ws:
                if gi not in keep_ids:
                    vgs[gi].remove([v.index])
            if tot > 1e-6:
                for gi, gw in keep:
                    vgs[gi].add([v.index], gw / tot, "REPLACE")

    mesh_obj.parent = cs2_arm
    mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = cs2_arm
    bpy.ops.object.select_all(action="DESELECT")
    cs2_arm.select_set(True)
    mesh_obj.select_set(True)
    bpy.context.view_layer.objects.active = cs2_arm
    bpy.ops.export_scene.fbx(
        filepath=str(out_path),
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


def get_vert_weights(v, idx_to_name: dict[int, str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for g in v.groups:
        if g.weight > 1e-5 and g.group in idx_to_name:
            nm = idx_to_name[g.group]
            out[nm] = out.get(nm, 0.0) + float(g.weight)
    return out


def set_vert_weights(obj, vi: int, new_ws: dict[str, float], vg_by_name: dict, idx_to_vg: dict) -> None:
    v = obj.data.vertices[vi]
    for gi in [g.group for g in v.groups]:
        idx_to_vg[gi].remove([vi])
    items = sorted(((bn, w) for bn, w in new_ws.items() if w > 1e-5), key=lambda kv: -kv[1])[:4]
    tot = sum(w for _, w in items)
    if tot <= 1e-6:
        return
    for bn, w in items:
        nw = w / tot
        if nw <= 1e-5:
            continue
        if bn not in vg_by_name:
            vg = obj.vertex_groups.new(name=bn)
            vg_by_name[bn] = vg
            idx_to_vg[vg.index] = vg
        vg_by_name[bn].add([vi], nw, "REPLACE")


def build_coincident_clusters(obj, dist_thresh: float = 0.015) -> dict[int, list[int]]:
    me = obj.data
    n = len(me.vertices)
    kd = KDTree(n)
    for i, v in enumerate(me.vertices):
        kd.insert(v.co, i)
    kd.balance()
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, v in enumerate(me.vertices):
        for _co, j, _d in kd.find_range(v.co, dist_thresh):
            if j > i:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return groups


def weld_internal_coincident_weights(obj, dist_thresh: float = 0.015) -> int:
    groups = build_coincident_clusters(obj, dist_thresh)
    vg_by_name = {vg.name: vg for vg in obj.vertex_groups}
    idx_to_vg = {vg.index: vg for vg in obj.vertex_groups}
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}
    welded = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        ws_m = [get_vert_weights(obj.data.vertices[vi], idx_to_name) for vi in members]
        keys = set().union(*[w.keys() for w in ws_m])
        avg = {k: sum(w.get(k, 0.0) for w in ws_m) / float(len(members)) for k in keys}
        if any(max((abs(w.get(k, 0.0) - avg[k]) for k in keys), default=0.0) > 1e-4 for w in ws_m):
            for vi in members:
                set_vert_weights(obj, vi, avg, vg_by_name, idx_to_vg)
            welded += len(members)
    return welded


def apply_linear_leg_and_pivot_hip(obj, leg_cfg: dict, prev_marker: dict | None, hip_z: float = 39.0534, ankle_z: float = 4.33) -> tuple[int, int]:
    me = obj.data
    i2n = {vg.index: vg.name for vg in obj.vertex_groups}
    cz = float(leg_cfg.get("crotch_z", 42.40))
    tcz = float(leg_cfg.get("target_crotch_z", 39.45))
    zh = float(leg_cfg.get("z_high", 56.0))
    reanchor_ank = bool(leg_cfg.get("reanchor_ankle", True))

    # 1. Pure constant-slope linear vertical coaxial alignment (invert prior run if re-executed)
    for v in me.vertices:
        if sum(
            g.weight for g in v.groups
            if (bn := i2n.get(g.group, "")) in ARM_BONES or bn.startswith("finger_")
        ) >= 0.05:
            continue
        z0 = invert_linear_warp_z(float(v.co.z), prev_marker) if prev_marker else float(v.co.z)
        v.co.z = linear_coaxial_warp_z(z0, cz, tcz, 21.17, zh)
    me.update()

    # 2. Pivot-level wide smooth outer-hip skinning + 2-hop groin crease continuity + ankle 4.33
    vg_by_name = {vg.name: vg for vg in obj.vertex_groups}
    for req in ("pelvis", "leg_upper_L", "leg_upper_R", "leg_lower_L", "leg_lower_R", "ankle_L", "ankle_R"):
        if req not in vg_by_name:
            vg_by_name[req] = obj.vertex_groups.new(name=req)
    idx_to_vg = {vg.index: vg for vg in obj.vertex_groups}
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}

    adj: list[set[int]] = [set() for _ in range(len(me.vertices))]
    for e in me.edges:
        a, b = e.vertices[0], e.vertices[1]
        adj[a].add(b)
        adj[b].add(a)

    orig_leg_map: dict[int, float] = {}
    seed_leg: set[int] = set()
    for vi, v in enumerate(me.vertices):
        c = fbx_to_cs2(v.co)
        if 28.0 <= c.z <= 47.0:
            ws = get_vert_weights(v, idx_to_name)
            wp, wl = ws.get("pelvis", 0.0), ws.get("leg_upper_L", 0.0) + ws.get("leg_upper_R", 0.0)
            if wp + wl >= 0.05:
                ol = wl / (wp + wl)
                orig_leg_map[vi] = ol
                if ol >= 0.45 and c.z <= 44.5:
                    seed_leg.add(vi)

    near_crease: set[int] = set()
    frontier = set(seed_leg)
    for _ in range(2):
        nxt_f = set()
        for u in frontier:
            for nb in adj[u]:
                if nb in seed_leg or nb in near_crease:
                    continue
                if tcz - 2.0 <= fbx_to_cs2(me.vertices[nb].co).z <= tcz + 4.0:
                    near_crease.add(nb)
                    nxt_f.add(nb)
        frontier = nxt_f

    hip_changed = ank_changed = 0
    for vi, v in enumerate(me.vertices):
        c = fbx_to_cs2(v.co)
        ws = get_vert_weights(v, idx_to_name)
        if not ws:
            continue

        if 28.0 <= c.z <= 47.0 and vi in orig_leg_map:
            wp = ws.get("pelvis", 0.0)
            wl = ws.get("leg_upper_L", 0.0)
            wr = ws.get("leg_upper_R", 0.0)
            pool = wp + wl + wr
            ol = orig_leg_map[vi]
            if pool >= 0.05 and (ol >= 0.03 or vi in near_crease):
                ay = abs(c.y)
                outer_t = smoothstep(2.0, 5.2, ay)
                z_mid = (1.0 - outer_t) * (tcz - 0.10) + outer_t * (hip_z - 0.30)
                hw_lo = (1.0 - outer_t) * 1.35 + outer_t * 2.95
                hw_hi = (1.0 - outer_t) * 1.75 + outer_t * 2.75
                if c.z <= z_mid:
                    t_leg = 1.0 - 0.5 * smoothstep(z_mid - hw_lo, z_mid, c.z)
                else:
                    t_leg = 0.5 * (1.0 - smoothstep(z_mid, z_mid + hw_hi, c.z))
                above_crotch = smoothstep(tcz - 0.55, tcz + 0.55, c.z)
                cmask = (1.0 - above_crotch) * smoothstep(0.18, 0.72, ay) + above_crotch * smoothstep(0.35, 1.35, ay)
                new_leg = t_leg * cmask
                if ol < 0.24 and vi not in near_crease and c.z < tcz:
                    new_leg = min(ol, new_leg)
                ws.pop("pelvis", None); ws.pop("leg_upper_L", None); ws.pop("leg_upper_R", None)
                nl = pool * new_leg
                np_w = pool - nl
                if np_w > 1e-4:
                    ws["pelvis"] = np_w
                if nl > 1e-4:
                    ws["leg_upper_L" if c.y >= 0.0 else "leg_upper_R"] = nl
                set_vert_weights(obj, vi, ws, vg_by_name, idx_to_vg)
                hip_changed += 1

        if reanchor_ank and 1.2 <= c.z <= 9.5:
            for side in ("L", "R"):
                w_ll, w_an = ws.get(f"leg_lower_{side}", 0.0), ws.get(f"ankle_{side}", 0.0)
                apool = w_ll + w_an
                if apool < 0.50:
                    continue
                t_ll = smoothstep(ankle_z - 1.35, ankle_z + 1.35, c.z)
                if abs(w_ll / apool - t_ll) > 0.02:
                    ws.pop(f"leg_lower_{side}", None); ws.pop(f"ankle_{side}", None)
                    n_ll, n_an = apool * t_ll, apool * (1.0 - t_ll)
                    if n_ll > 1e-4:
                        ws[f"leg_lower_{side}"] = n_ll
                    if n_an > 1e-4:
                        ws[f"ankle_{side}"] = n_an
                    set_vert_weights(obj, vi, ws, vg_by_name, idx_to_vg)
                    ank_changed += 1

    # 3. 2-pass cluster-locked seam-aware Laplacian smooth + coincident seam weight weld
    weld_internal_coincident_weights(obj, dist_thresh=0.015)
    groups = build_coincident_clusters(obj, dist_thresh=0.015)
    for members in groups.values():
        if len(members) > 1:
            merged = set().union(*[adj[m] for m in members])
            for m in members:
                adj[m].update(merged)
                adj[m].discard(m)

    coords = [fbx_to_cs2(v.co) for v in me.vertices]
    ws_list = [get_vert_weights(v, idx_to_name) for v in me.vertices]
    zone, leg_frac, pool_map = [], {}, {}
    for vi, (c, ws) in enumerate(zip(coords, ws_list)):
        if 34.5 <= c.z <= tcz + 5.8:
            wp, wl = ws.get("pelvis", 0.0), ws.get("leg_upper_L", 0.0) + ws.get("leg_upper_R", 0.0)
            if wp + wl >= 0.10 and (orig_leg_map.get(vi, 0.0) >= 0.03 or wl / (wp + wl) >= 0.03):
                zone.append(vi)
                leg_frac[vi] = wl / (wp + wl)
                pool_map[vi] = wp + wl

    for _ in range(2):
        nxt = {}
        for vi in zone:
            c = coords[vi]
            if c.z < 35.4 or c.z > tcz + 4.5:
                nxt[vi] = leg_frac[vi]
                continue
            is_leg = orig_leg_map.get(vi, leg_frac[vi]) >= 0.25
            nbs = [nb for nb in adj[vi] if nb in leg_frac and ((orig_leg_map.get(nb, leg_frac[nb]) >= 0.25) == is_leg)]
            if not nbs:
                nxt[vi] = leg_frac[vi]
                continue
            val = 0.62 * leg_frac[vi] + 0.38 * (sum(leg_frac[nb] for nb in nbs) / float(len(nbs)))
            if abs(c.y) <= 0.45 and c.z >= tcz - 0.15:
                val = 0.0
            elif not is_leg and c.z < tcz:
                val = min(orig_leg_map.get(vi, val), val)
            nxt[vi] = max(0.0, min(1.0, val))
        for members in groups.values():
            zm = [m for m in members if m in nxt]
            if len(zm) >= 2:
                cavg = sum(nxt[m] for m in zm) / float(len(zm))
                for m in zm:
                    nxt[m] = cavg
        leg_frac = nxt

    for vi in zone:
        c = coords[vi]
        ws = dict(ws_list[vi])
        pool = pool_map[vi]
        new_l = pool * leg_frac[vi]
        old_l = ws.get("leg_upper_L", 0.0) + ws.get("leg_upper_R", 0.0)
        if abs(new_l - old_l) < 5e-4:
            continue
        ws.pop("pelvis", None); ws.pop("leg_upper_L", None); ws.pop("leg_upper_R", None)
        if pool - new_l > 1e-4:
            ws["pelvis"] = pool - new_l
        if new_l > 1e-4:
            ws["leg_upper_L" if c.y >= 0.0 else "leg_upper_R"] = new_l
        set_vert_weights(obj, vi, ws, vg_by_name, idx_to_vg)

    weld_internal_coincident_weights(obj, dist_thresh=0.015)
    return hip_changed, ank_changed


def apply_forearm_twist_weights(obj, arm_axes: dict, sleeve_mode: bool = False) -> int:
    """Distribute forearm skinning across arm_lower -> arm_lower_TWIST (50%) -> arm_lower_TWIST1 (100%) -> hand."""
    me = obj.data
    vg_by_name = {vg.name: vg for vg in obj.vertex_groups}
    for side in ("L", "R"):
        for bn in (f"arm_lower_{side}", f"arm_lower_{side}_TWIST", f"arm_lower_{side}_TWIST1", f"hand_{side}"):
            if bn not in vg_by_name:
                vg_by_name[bn] = obj.vertex_groups.new(name=bn)
    idx_to_vg = {vg.index: vg for vg in obj.vertex_groups}
    idx_to_name = {vg.index: vg.name for vg in obj.vertex_groups}

    modified = 0
    for vi, v in enumerate(me.vertices):
        ws = get_vert_weights(v, idx_to_name)
        if not ws:
            continue
        c = fbx_to_cs2(v.co)
        side_totals = {
            sd: sum(ws.get(bn, 0.0) for bn in (f"arm_lower_{sd}", f"arm_lower_{sd}_TWIST", f"arm_lower_{sd}_TWIST1", f"hand_{sd}"))
            for sd in ("L", "R")
        }
        side = "L" if side_totals["L"] >= side_totals["R"] else "R"
        w_fa = side_totals[side]
        if w_fa < 0.02:
            continue

        p_lo, _p_h, dir_fa, len_fa = arm_axes[side]
        rel = c - p_lo
        s = rel.dot(dir_fa) / max(len_fa, 1e-5)
        r_perp = (rel - dir_fa * (s * len_fa)).length
        if not sleeve_mode:
            has_finger = any(k.startswith("finger_") and val > 0.02 for k, val in ws.items())
            if s >= 1.005 or (has_finger and s >= 0.93) or s < -0.06 or r_perp > 6.0:
                continue

        lo_bn, tw_bn, tw1_bn, h_bn = f"arm_lower_{side}", f"arm_lower_{side}_TWIST", f"arm_lower_{side}_TWIST1", f"hand_{side}"
        dist_w: dict[str, float] = {}
        if sleeve_mode:
            if s <= 0.24:
                dist_w[lo_bn] = 1.0
            elif s <= 0.58:
                t = smoothstep(0.24, 0.58, s)
                dist_w[lo_bn], dist_w[tw_bn] = 1.0 - t, t
            elif s <= 0.86:
                t = smoothstep(0.58, 0.86, s)
                dist_w[tw_bn], dist_w[tw1_bn] = 1.0 - t, t
            else:
                dist_w[tw1_bn] = 1.0
        else:
            if s <= 0.24:
                dist_w[lo_bn] = 1.0
            elif s <= 0.56:
                t = smoothstep(0.24, 0.56, s)
                dist_w[lo_bn], dist_w[tw_bn] = 1.0 - t, t
            elif s <= 0.88:
                t = smoothstep(0.56, 0.88, s)
                dist_w[tw_bn], dist_w[tw1_bn] = 1.0 - t, t
            else:
                t = smoothstep(0.88, 1.00, s)
                dist_w[tw1_bn], dist_w[h_bn] = 1.0 - t, t

        new_ws = dict(ws)
        for bn in (lo_bn, tw_bn, tw1_bn, h_bn):
            new_ws.pop(bn, None)
        for bn, frac in dist_w.items():
            if w_fa * frac > 1e-4:
                new_ws[bn] = w_fa * frac
        set_vert_weights(obj, vi, new_ws, vg_by_name, idx_to_vg)
        modified += 1
    return modified


def _sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def process_character(cfg: dict, cs2_bones: list[dict], arm_axes: dict, hip_z: float, content_root: pathlib.Path) -> None:
    cid = cfg["id"]
    mdir = content_root / f"agents/models/{cid}"
    leg_cfg = cfg.get("leg_rig", {})
    marker_p = mdir / ".coaxial_leg_rig.json"
    tp_p = mdir / "thirdperson_body.fbx"

    prev_marker = None
    if marker_p.is_file() and tp_p.is_file():
        cand = json.loads(marker_p.read_text(encoding="utf-8"))
        recorded_hash = cand.get("tp_body_sha256")
        if recorded_hash is None or recorded_hash == _sha256_file(tp_p):
            prev_marker = cand
        else:
            print(f"  [Info] {cid}: stale .coaxial_leg_rig.json ignored (thirdperson_body.fbx changed)")

    if tp_p.is_file():
        obj, src_arm = import_fbx_with_armature(tp_p)
        nh, na = apply_linear_leg_and_pivot_hip(obj, leg_cfg, prev_marker, hip_z=hip_z)
        nw = apply_forearm_twist_weights(obj, arm_axes, sleeve_mode=False)
        export_fbx_clean(cs2_bones, src_arm, obj, tp_p)
        print(f"  [OK] {cid:22s} | tp_body: hip={nh:4d} ank={na:4d} wrist={nw:4d}")

    fp_sl = mdir / "firstperson_sleeves.fbx"
    if fp_sl.is_file():
        obj, src_arm = import_fbx_with_armature(fp_sl)
        nw = apply_forearm_twist_weights(obj, arm_axes, sleeve_mode=True)
        export_fbx_clean(cs2_bones, src_arm, obj, fp_sl)
        print(f"  [OK] {cid:22s} | fp_sleeves: wrist={nw:4d} (hand_*=0)")

    for fn in ("thirdperson_default_gloves.fbx", "firstperson_default_gloves_arms.fbx"):
        fp = mdir / fn
        if fp.is_file():
            obj, src_arm = import_fbx_with_armature(fp)
            nw = apply_forearm_twist_weights(obj, arm_axes, sleeve_mode=False)
            export_fbx_clean(cs2_bones, src_arm, obj, fp)

    marker_p.write_text(
        json.dumps({
            "curve": "linear",
            "crotch_z": float(leg_cfg.get("crotch_z", 42.40)),
            "target_crotch_z": float(leg_cfg.get("target_crotch_z", 39.45)),
            "z_high": float(leg_cfg.get("z_high", 56.0)),
            "tp_body_sha256": _sha256_file(tp_p) if tp_p.is_file() else "",
        }, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description="Apply linear coaxial leg rig, pivot-level hip skinning, and forearm TiltTwist weights.")
    parser.add_argument("--config", type=pathlib.Path, required=True)
    parser.add_argument("--only", type=str, default="")
    args = parser.parse_args(argv)

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    content_root = (base_dir / doc["content_root"]).resolve()
    cs2_bones = json.loads((base_dir / doc["ref_json"]).resolve().read_text(encoding="utf-8"))["bones"]
    hip_z = float({b["name"]: b for b in cs2_bones}["leg_upper_L"]["world_pos"][2])
    arm_axes = load_arm_axes_cs2(cs2_bones)
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    for ch in doc["characters"]:
        if only and ch["id"] not in only:
            continue
        process_character(ch, cs2_bones, arm_axes, hip_z, content_root)


if __name__ == "__main__":
    main()
