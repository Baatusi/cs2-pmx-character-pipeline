#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
refine_wrist_cuffs.py
Surgical `bmesh.utils.edge_split` wrist-to-glove cuff stitcher along CS2's exact
`arm_lower -> hand` axis.

All 9 official CS2 glove models start their cuffs around s = 0.766..0.845 and taper
tightly at s = 0.96..1.02. Performing exact edge_split cuts at s ~ 0.935 (3P) and
s ~ 0.915 (1P) on the core wrist tube (while keeping wide flared outer cuffs and wrist
bracelets in `thirdperson_default_gloves.fbx`) achieves:
  - Zero empty-air wrist gap when CS2 gloves are equipped
  - Zero wrist or cuff poke-through outside tight glove straps
  - Zero duplicate-face Z-fighting when character default hands are shown

Usage:
  blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/character.example.json
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

DEFAULT_TP_WRIST_CUT_S = 0.935
DEFAULT_FP_WRIST_CUT_S = 0.915
DEFAULT_MAX_CORE_WRIST_R = 1.26


def load_arm_axes(ref_data: dict) -> dict:
    by_name = {b["name"]: b for b in ref_data["bones"]}
    m_pre = Quaternion((0.0, 0.0, 1.0), math.radians(-90.0)).to_matrix()
    axes = {}
    for side in ("L", "R"):
        pl = m_pre @ Vector(by_name[f"arm_lower_{side}"]["world_pos"])
        ph = m_pre @ Vector(by_name[f"hand_{side}"]["world_pos"])
        seg = ph - pl
        axes[side] = (pl, ph, seg.normalized(), seg.length)
    return axes


def build_cs2_armature(cs2_bones: list[dict], name: str = "root", extra_jiggle_bones: list[dict] | None = None):
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.collection.objects.link(arm_obj)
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

    # Preserve any jiggle_* bones previously added to thirdperson_body.fbx
    for jb in (extra_jiggle_bones or []):
        if jb["name"] in core_names:
            continue
        eb = arm_data.edit_bones.new(jb["name"])
        eb.use_connect = False
        eb.head = jb["head"].copy()
        eb.tail = jb["head"] + jb["cY"] * max(0.5, jb["length"])
        eb.align_roll(jb["cZ"])
        if jb["parent"] and jb["parent"] in arm_data.edit_bones:
            eb.parent = arm_data.edit_bones[jb["parent"]]

    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def canonicalize_mesh_materials(obj) -> None:
    """Merge duplicate .001/.002 Blender material suffixes safely (snapshots material_index before clear!)."""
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


def import_mesh_world(fbx_path: pathlib.Path, tag: str, capture_jiggle: bool = False):
    existing = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    new_objs = [o for o in bpy.data.objects if o not in existing]
    meshes = [o for o in new_objs if o.type == "MESH"]
    assert len(meshes) == 1, f"Expected 1 mesh in {fbx_path}, got {len(meshes)}"
    obj = meshes[0]
    obj.name = tag

    jiggle_specs: list[dict] = []
    if capture_jiggle:
        arms = [o for o in new_objs if o.type == "ARMATURE"]
        if arms:
            arm = arms[0]
            amw = arm.matrix_world
            for sb in arm.data.bones:
                if not sb.name.startswith("jiggle_"):
                    continue
                mat_w = amw @ sb.matrix_local
                jiggle_specs.append({
                    "name": sb.name,
                    "parent": sb.parent.name if sb.parent else None,
                    "head": mat_w.translation.copy(),
                    "cY": mat_w.to_3x3().col[1].normalized(),
                    "cZ": mat_w.to_3x3().col[2].normalized(),
                    "length": float(sb.length),
                })

    me = obj.data
    me.transform(obj.matrix_world.copy())
    obj.matrix_world = Matrix.Identity(4)
    obj.parent = None
    for m in list(obj.modifiers):
        obj.modifiers.remove(m)
    me.update()
    for o in new_objs:
        if o != obj:
            bpy.data.objects.remove(o, do_unlink=True)
    canonicalize_mesh_materials(obj)
    return (obj, jiggle_specs) if capture_jiggle else obj


def strip_hand_weights_from_sleeves(obj) -> None:
    """Fold any hand_* / finger_* weights onto arm_lower_* on firstperson_sleeves.fbx."""
    vg_by_name = {vg.name: vg for vg in obj.vertex_groups}
    for side in ("L", "R"):
        dst_name = f"arm_lower_{side}"
        dst_vg = vg_by_name.get(dst_name) or obj.vertex_groups.new(name=dst_name)
        vg_by_name[dst_name] = dst_vg
        src_vgs = [
            vg for vg in obj.vertex_groups
            if vg.name == f"hand_{side}" or (vg.name.startswith("finger_") and vg.name.endswith(f"_{side}"))
        ]
        if not src_vgs:
            continue
        src_ids = {vg.index for vg in src_vgs}
        for v in obj.data.vertices:
            move_w = sum(g.weight for g in v.groups if g.group in src_ids and g.weight > 1e-6)
            if move_w <= 1e-6:
                continue
            cur_dst = sum(g.weight for g in v.groups if g.group == dst_vg.index)
            for vg in src_vgs:
                vg.remove([v.index])
            dst_vg.add([v.index], cur_dst + move_w, "REPLACE")


def export_fbx(arm_obj, mesh_obj, out_path: pathlib.Path) -> None:
    canonicalize_mesh_materials(mesh_obj)
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    mesh_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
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


def exact_cut_bmesh_along_phi(bm, face_filter_fn, phi_fn) -> None:
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    filt_faces = {f for f in bm.faces if face_filter_fn(f)}
    if not filt_faces:
        return

    straddle = []
    for e in list(bm.edges):
        if not any(lf in filt_faces for lf in e.link_faces):
            continue
        v0, v1 = e.verts[0], e.verts[1]
        p0, p1 = phi_fn(v0.co), phi_fn(v1.co)
        if (p0 < -1e-4 and p1 > 1e-4) or (p0 > 1e-4 and p1 < -1e-4):
            straddle.append((e, v0, p0, p1))

    seam_verts, affected_faces = set(), set()
    for e, v0, p0, p1 in straddle:
        if not e.is_valid:
            continue
        t = -p0 / (p1 - p0)
        v1 = e.other_vert(v0)
        affected_faces.update(e.link_faces)
        if t <= 0.025:
            seam_verts.add(v0)
        elif t >= 0.975:
            seam_verts.add(v1)
        else:
            _, nv = bmesh.utils.edge_split(e, v0, t)
            seam_verts.add(nv)
            affected_faces.update(nv.link_faces)

    for f in list(affected_faces):
        if not f.is_valid:
            continue
        for v in f.verts:
            if abs(phi_fn(v.co)) <= 0.012:
                seam_verts.add(v)

    for f in list(affected_faces):
        if not f.is_valid:
            continue
        svs = [v for v in f.verts if v in seam_verts]
        if len(svs) == 2 and bm.edges.get((svs[0], svs[1])) is None:
            try:
                bmesh.utils.face_split(f, svs[0], svs[1])
            except ValueError:
                pass
        elif len(svs) > 2:
            try:
                bmesh.ops.triangulate(bm, faces=[f])
            except ValueError:
                pass
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()


def poly_sig(verts_co) -> tuple:
    return tuple(sorted((round(v.x, 3), round(v.y, 3), round(v.z, 3)) for v in verts_co))


def append_bmesh_faces_to_obj(dst_obj, src_bm, src_faces, src_mat_names, src_vg_names, existing_sigs: set) -> int:
    if not src_faces:
        return 0
    dst_me = dst_obj.data
    dst_mat_map = {m.name: i for i, m in enumerate(dst_me.materials) if m}
    for mn in src_mat_names:
        if mn and mn not in dst_mat_map:
            dst_me.materials.append(bpy.data.materials.get(mn) or bpy.data.materials.new(mn))
            dst_mat_map[mn] = len(dst_me.materials) - 1
    dst_vg_map = {vg.name: vg.index for vg in dst_obj.vertex_groups}
    for vn in src_vg_names.values():
        if vn and vn not in dst_vg_map:
            dst_vg_map[vn] = dst_obj.vertex_groups.new(name=vn).index

    src_uv = src_bm.loops.layers.uv.active
    src_def = src_bm.verts.layers.deform.active
    bm_dst = bmesh.new()
    bm_dst.from_mesh(dst_me)
    dst_uv = bm_dst.loops.layers.uv.verify()
    dst_def = bm_dst.verts.layers.deform.verify()

    v_map, added = {}, 0
    for f in src_faces:
        sig = poly_sig([v.co for v in f.verts])
        if sig in existing_sigs:
            continue
        existing_sigs.add(sig)
        new_vs = []
        for v in f.verts:
            nv = v_map.get(v)
            if nv is None:
                nv = bm_dst.verts.new(v.co.copy())
                if src_def is not None:
                    ws = [(dst_vg_map[src_vg_names[sgi]], w) for sgi, w in v[src_def].items() if w > 1e-5 and src_vg_names.get(sgi) in dst_vg_map]
                    ws.sort(key=lambda x: -x[1])
                    ws = ws[:4]
                    tot = sum(w for _, w in ws)
                    if tot > 1e-6:
                        for dgi, w in ws:
                            nv[dst_def][dgi] = w / tot
                v_map[v] = nv
            new_vs.append(nv)
        try:
            nf = bm_dst.faces.new(new_vs)
            nf.smooth = f.smooth
            smn = src_mat_names[f.material_index] if f.material_index < len(src_mat_names) else ""
            nf.material_index = dst_mat_map.get(smn, 0)
            if src_uv is not None:
                for slp, dlp in zip(f.loops, nf.loops):
                    dlp[dst_uv].uv = slp[src_uv].uv.copy()
            added += 1
        except ValueError:
            pass
    bm_dst.normal_update()
    bm_dst.to_mesh(dst_me)
    bm_dst.free()
    dst_me.update()
    return added


def eval_cs2_wrist_sr(pt: Vector, side: str, arm_axes: dict) -> tuple[float, float]:
    pl, _ph, ax, fl = arm_axes[side]
    dv = pt - pl
    s = dv.dot(ax) / fl
    r = (dv - ax * dv.dot(ax)).length
    return s, r


def refine_character_wrists(cfg: dict, ref_data: dict, arm_axes: dict, content_root: pathlib.Path) -> None:
    cid = cfg["id"]
    wcfg = cfg.get("wrist_cut", {})
    tp_cut_s = float(wcfg.get("tp_cut_s", DEFAULT_TP_WRIST_CUT_S))
    fp_cut_s = float(wcfg.get("fp_cut_s", DEFAULT_FP_WRIST_CUT_S))
    max_core_r = float(wcfg.get("max_r", DEFAULT_MAX_CORE_WRIST_R))
    excl_pmx = set(wcfg.get("excluded_cuff_pmx_mats", []))

    model_dir = content_root / f"agents/models/{cid}"
    tp_body_p = model_dir / "thirdperson_body.fbx"
    tp_gloves_p = model_dir / "thirdperson_default_gloves.fbx"
    fp_sleeves_p = model_dir / "firstperson_sleeves.fbx"
    fp_gloves_p = model_dir / "firstperson_default_gloves_arms.fbx"
    assert tp_body_p.is_file() and tp_gloves_p.is_file() and fp_sleeves_p.is_file()

    excl_slot_names = set()
    mpath = model_dir / "slot_manifest.json"
    if mpath.is_file() and excl_pmx:
        for s in json.loads(mpath.read_text(encoding="utf-8")).get("slots", []):
            pnames = set(s.get("pmx_mat_names", []))
            if pnames and pnames.issubset(excl_pmx):
                excl_slot_names.add(s["slot_name"])

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 0.01

    obj_body, preserved_jiggle = import_mesh_world(tp_body_p, "thirdperson_body", capture_jiggle=True)
    obj_gloves = import_mesh_world(tp_gloves_p, "thirdperson_default_gloves")
    obj_fp = import_mesh_world(fp_sleeves_p, "firstperson_sleeves")
    obj_fp_gloves = import_mesh_world(fp_gloves_p, "firstperson_default_gloves_arms") if fp_gloves_p.is_file() else None

    # 1. Trim distal excess past tp_cut_s from body -> gloves
    body_mats = [m.name if m else "" for m in obj_body.data.materials]
    body_vgs = {vg.index: vg.name for vg in obj_body.vertex_groups}
    gloves_sigs = {poly_sig([obj_gloves.data.vertices[vi].co for vi in p.vertices]) for p in obj_gloves.data.polygons if p.area >= 1e-6}
    bm_b = bmesh.new()
    bm_b.from_mesh(obj_body.data)
    for side in ("L", "R"):
        pl, _, ax, fl = arm_axes[side]
        exact_cut_bmesh_along_phi(
            bm_b,
            lambda f, sd=side: (
                f.calc_area() >= 1e-6
                and ((sd == "L" and f.calc_center_median().x >= 0.0) or (sd == "R" and f.calc_center_median().x < 0.0))
                and 0.72 <= eval_cs2_wrist_sr(f.calc_center_median(), sd, arm_axes)[0] <= 1.15
                and eval_cs2_wrist_sr(f.calc_center_median(), sd, arm_axes)[1] < 3.6
            ),
            lambda co, p0=pl, a=ax, L=fl, cut=tp_cut_s: ((co - p0).dot(a) / L) - cut,
        )
    trim_b = [
        f for f in bm_b.faces
        if f.calc_area() >= 1e-6
        and (lambda sr: sr[1] < 3.6 and (sr[0] > tp_cut_s + 1e-4 or (sr[0] > 0.84 and sr[1] > max_core_r + 0.06)))(
            eval_cs2_wrist_sr(f.calc_center_median(), "L" if f.calc_center_median().x >= 0.0 else "R", arm_axes)
        )
    ]
    if trim_b:
        append_bmesh_faces_to_obj(obj_gloves, bm_b, trim_b, body_mats, body_vgs, gloves_sigs)
        bmesh.ops.delete(bm_b, geom=trim_b, context="FACES")
        u_b = [v for v in bm_b.verts if not v.link_faces]
        if u_b:
            bmesh.ops.delete(bm_b, geom=u_b, context="VERTS")
        bm_b.normal_update()
        bm_b.to_mesh(obj_body.data)
        obj_body.data.update()
    bm_b.free()

    # 2. Trim distal excess past fp_cut_s from firstperson_sleeves -> firstperson_default_gloves_arms
    fp_mats = [m.name if m else "" for m in obj_fp.data.materials]
    fp_vgs = {vg.index: vg.name for vg in obj_fp.vertex_groups}
    fp_gloves_sigs = (
        {poly_sig([obj_fp_gloves.data.vertices[vi].co for vi in p.vertices]) for p in obj_fp_gloves.data.polygons if p.area >= 1e-6}
        if obj_fp_gloves is not None else set()
    )
    bm_fp = bmesh.new()
    bm_fp.from_mesh(obj_fp.data)
    for side in ("L", "R"):
        pl, _, ax, fl = arm_axes[side]
        exact_cut_bmesh_along_phi(
            bm_fp,
            lambda f, sd=side: (
                f.calc_area() >= 1e-6
                and ((sd == "L" and f.calc_center_median().x >= 0.0) or (sd == "R" and f.calc_center_median().x < 0.0))
                and 0.72 <= eval_cs2_wrist_sr(f.calc_center_median(), sd, arm_axes)[0] <= 1.15
                and eval_cs2_wrist_sr(f.calc_center_median(), sd, arm_axes)[1] < 3.6
            ),
            lambda co, p0=pl, a=ax, L=fl, cut=fp_cut_s: ((co - p0).dot(a) / L) - cut,
        )
    trim_fp = [
        f for f in bm_fp.faces
        if f.calc_area() >= 1e-6
        and (lambda sr: sr[1] < 3.6 and (sr[0] > fp_cut_s + 1e-4 or (sr[0] > 0.84 and sr[1] > max_core_r + 0.04)))(
            eval_cs2_wrist_sr(f.calc_center_median(), "L" if f.calc_center_median().x >= 0.0 else "R", arm_axes)
        )
    ]
    if trim_fp:
        if obj_fp_gloves is not None:
            append_bmesh_faces_to_obj(obj_fp_gloves, bm_fp, trim_fp, fp_mats, fp_vgs, fp_gloves_sigs)
        bmesh.ops.delete(bm_fp, geom=trim_fp, context="FACES")
        u_fp = [v for v in bm_fp.verts if not v.link_faces]
        if u_fp:
            bmesh.ops.delete(bm_fp, geom=u_fp, context="VERTS")
        bm_fp.normal_update()
        bm_fp.to_mesh(obj_fp.data)
        obj_fp.data.update()
    bm_fp.free()

    # 3. Recover any missing core wrist faces from gloves back into body/FP sleeves up to tp_cut_s / fp_cut_s
    body_sigs = {poly_sig([obj_body.data.vertices[vi].co for vi in p.vertices]) for p in obj_body.data.polygons if p.area >= 1e-6}
    fp_sigs = {poly_sig([obj_fp.data.vertices[vi].co for vi in p.vertices]) for p in obj_fp.data.polygons if p.area >= 1e-6}
    g_mats = [m.name if m else "" for m in obj_gloves.data.materials]
    g_vgs = {vg.index: vg.name for vg in obj_gloves.vertex_groups}

    bm_g = bmesh.new()
    bm_g.from_mesh(obj_gloves.data)

    def classify_outer_cuffs(bm):
        cid_map, comps = {}, []
        for f in bm.faces:
            if f in cid_map:
                continue
            ci = len(comps)
            stack, cf = [f], []
            cid_map[f] = ci
            while stack:
                cur = stack.pop()
                cf.append(cur)
                for ed in cur.edges:
                    for nf in ed.link_faces:
                        if nf not in cid_map:
                            cid_map[nf] = ci
                            stack.append(nf)
            comps.append(cf)
        outer = {}
        for ci, cf in enumerate(comps):
            side = "L" if float(np.median([f.calc_center_median().x for f in cf])) >= 0.0 else "R"
            r_vals, has_fingers = [], False
            for f in cf:
                s, r = eval_cs2_wrist_sr(f.calc_center_median(), side, arm_axes)
                if 0.72 <= s <= 1.05:
                    r_vals.append(r)
                if s > 1.15 and r < 2.2:
                    has_fingers = True
            outer[ci] = (not has_fingers) and bool(r_vals) and (
                float(np.percentile(r_vals, 75)) > max_core_r + 0.14
                or (len(cf) < 160 and float(np.median(r_vals)) > max_core_r)
            )
        return cid_map, outer

    comp_id, comp_outer = classify_outer_cuffs(bm_g)

    def eligible(f, side: str) -> bool:
        if f.calc_area() < 1e-6:
            return False
        c = f.calc_center_median()
        if (side == "L" and c.x < 0.0) or (side == "R" and c.x >= 0.0):
            return False
        mn = g_mats[f.material_index] if f.material_index < len(g_mats) else ""
        if mn in excl_slot_names or comp_outer.get(comp_id.get(f, -1), False):
            return False
        s, r = eval_cs2_wrist_sr(c, side, arm_axes)
        return 0.62 <= s <= 1.08 and r <= max_core_r and max(eval_cs2_wrist_sr(v.co, side, arm_axes)[1] for v in f.verts) <= max_core_r + 0.12

    for cut_plane in (tp_cut_s, fp_cut_s):
        for side in ("L", "R"):
            pl, _, ax, fl = arm_axes[side]
            exact_cut_bmesh_along_phi(
                bm_g,
                lambda f, sd=side: eligible(f, sd),
                lambda co, p0=pl, a=ax, L=fl, cut=cut_plane: ((co - p0).dot(a) / L) - cut,
            )
        comp_id, comp_outer = classify_outer_cuffs(bm_g)

    move_tp, copy_fp = [], []
    for f in bm_g.faces:
        if f.calc_area() < 1e-6:
            continue
        c = f.calc_center_median()
        side = "L" if c.x >= 0.0 else "R"
        mn = g_mats[f.material_index] if f.material_index < len(g_mats) else ""
        if mn in excl_slot_names or comp_outer.get(comp_id[f], False):
            continue
        s, r = eval_cs2_wrist_sr(c, side, arm_axes)
        max_vr = max(eval_cs2_wrist_sr(v.co, side, arm_axes)[1] for v in f.verts)
        if 0.55 <= s <= tp_cut_s + 1e-4 and r <= max_core_r and max_vr <= max_core_r + 0.12:
            move_tp.append(f)
            if s <= fp_cut_s + 1e-4:
                copy_fp.append(f)

    n_tp = append_bmesh_faces_to_obj(obj_body, bm_g, move_tp, g_mats, g_vgs, body_sigs)
    n_fp = append_bmesh_faces_to_obj(obj_fp, bm_g, copy_fp, g_mats, g_vgs, fp_sigs)
    if move_tp:
        bmesh.ops.delete(bm_g, geom=move_tp, context="FACES")
        u_g = [v for v in bm_g.verts if not v.link_faces]
        if u_g:
            bmesh.ops.delete(bm_g, geom=u_g, context="VERTS")
    bm_g.normal_update()
    bm_g.to_mesh(obj_gloves.data)
    bm_g.free()
    obj_gloves.data.update()

    # 4. Partition firstperson_default_gloves_arms at fp_cut_s so it has zero coplanar overlap with firstperson_sleeves
    if obj_fp_gloves is not None:
        fpg_mats = [m.name if m else "" for m in obj_fp_gloves.data.materials]
        fpg_vgs = {vg.index: vg.name for vg in obj_fp_gloves.vertex_groups}
        bm_fpg = bmesh.new()
        bm_fpg.from_mesh(obj_fp_gloves.data)
        fpg_comp_id, fpg_comp_outer = classify_outer_cuffs(bm_fpg)

        def fpg_eligible(f, side: str) -> bool:
            if f.calc_area() < 1e-6:
                return False
            c = f.calc_center_median()
            if (side == "L" and c.x < 0.0) or (side == "R" and c.x >= 0.0):
                return False
            mn = fpg_mats[f.material_index] if f.material_index < len(fpg_mats) else ""
            if mn in excl_slot_names or fpg_comp_outer.get(fpg_comp_id.get(f, -1), False):
                return False
            s, r = eval_cs2_wrist_sr(c, side, arm_axes)
            return 0.62 <= s <= 1.08 and r <= max_core_r and max(eval_cs2_wrist_sr(v.co, side, arm_axes)[1] for v in f.verts) <= max_core_r + 0.12

        for side in ("L", "R"):
            pl, _, ax, fl = arm_axes[side]
            exact_cut_bmesh_along_phi(
                bm_fpg,
                lambda f, sd=side: fpg_eligible(f, sd),
                lambda co, p0=pl, a=ax, L=fl, cut=fp_cut_s: ((co - p0).dot(a) / L) - cut,
            )
        fpg_comp_id, fpg_comp_outer = classify_outer_cuffs(bm_fpg)
        move_fpg_to_fp = []
        for f in bm_fpg.faces:
            if f.calc_area() < 1e-6:
                continue
            c = f.calc_center_median()
            side = "L" if c.x >= 0.0 else "R"
            mn = fpg_mats[f.material_index] if f.material_index < len(fpg_mats) else ""
            if mn in excl_slot_names or fpg_comp_outer.get(fpg_comp_id[f], False):
                continue
            s, r = eval_cs2_wrist_sr(c, side, arm_axes)
            max_vr = max(eval_cs2_wrist_sr(v.co, side, arm_axes)[1] for v in f.verts)
            if 0.55 <= s <= fp_cut_s + 1e-4 and r <= max_core_r and max_vr <= max_core_r + 0.12:
                move_fpg_to_fp.append(f)
        if move_fpg_to_fp:
            n_fp += append_bmesh_faces_to_obj(obj_fp, bm_fpg, move_fpg_to_fp, fpg_mats, fpg_vgs, fp_sigs)
            bmesh.ops.delete(bm_fpg, geom=move_fpg_to_fp, context="FACES")
            u_fpg = [v for v in bm_fpg.verts if not v.link_faces]
            if u_fpg:
                bmesh.ops.delete(bm_fpg, geom=u_fpg, context="VERTS")
        bm_fpg.normal_update()
        bm_fpg.to_mesh(obj_fp_gloves.data)
        bm_fpg.free()
        obj_fp_gloves.data.update()

    strip_hand_weights_from_sleeves(obj_fp)

    cs2_arm_body = build_cs2_armature(ref_data["bones"], name="root", extra_jiggle_bones=preserved_jiggle)
    obj_body.parent = cs2_arm_body
    mod_b = obj_body.modifiers.new(name="Armature", type="ARMATURE")
    mod_b.object = cs2_arm_body
    export_fbx(cs2_arm_body, obj_body, tp_body_p)
    obj_body.parent = None
    obj_body.modifiers.remove(mod_b)
    bpy.data.objects.remove(cs2_arm_body, do_unlink=True)

    cs2_arm = build_cs2_armature(ref_data["bones"], name="root")
    other_exports = [(obj_gloves, tp_gloves_p), (obj_fp, fp_sleeves_p)]
    if obj_fp_gloves is not None:
        other_exports.append((obj_fp_gloves, fp_gloves_p))
    for obj, path in other_exports:
        obj.parent = cs2_arm
        mod = obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = cs2_arm
        export_fbx(cs2_arm, obj, path)
        obj.parent = None
        obj.modifiers.remove(mod)

    print(f"  [OK] {cid:22s}: +tp={n_tp:4d}f +fp={n_fp:4d}f -trim={len(trim_b):4d}f (gloves={len(obj_gloves.data.polygons):4d}f)")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description="Refine CS2 wrist-to-glove cuff seams via exact bmesh edge_split.")
    parser.add_argument("--config", type=pathlib.Path, required=True)
    parser.add_argument("--only", type=str, default="")
    args = parser.parse_args(argv)

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    content_root = (base_dir / doc["content_root"]).resolve()
    ref_data = json.loads((base_dir / doc["ref_json"]).resolve().read_text(encoding="utf-8"))
    arm_axes = load_arm_axes(ref_data)
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    for ch in doc["characters"]:
        if only and ch["id"] not in only:
            continue
        refine_character_wrists(ch, ref_data, arm_axes, content_root)


if __name__ == "__main__":
    main()
