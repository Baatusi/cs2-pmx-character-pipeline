#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
qa_four_pose_render.py
Offline visual QA renderer in Blender 4.2 (EEVEE Next) for CS2 rigged character FBXs.
T-Pose alone hides hip dents, hourglass squat creases, forearm twist pinches, and 1P leg gaps.
This script loads each character's `thirdperson_body.fbx` (+ `thirdperson_default_gloves.fbx`
if present), attaches real `.vmat` albedo/alpha textures for accurate shading & gauze edge QA,
poses the skeleton via world-space axis quaternions (immune to CS2's mirrored L/R bone local
axes), and renders 5 inspection PNGs before Source 2 compilation:
  1. `01_loadout_stride.png`      : CS2 Main Menu / Loadout 20 deg forward stride (+ TiltTwist upper-arm roll)
  2. `02_wide_squat_62.png`       : 62 deg symmetric wide-stance deep squat (groin crease & knees)
  3. `03_wrist_inspect_180.png`   : 180 deg axial forearm/wrist weapon inspect spin (TiltTwist anti-pinch)
  4. `04_backlit_profile.png`     : Backlit side leg silhouette & 50 deg horizontal head turn (neck/collar/face)
  5. `05_firstperson_lookdown.png`: First-person eye-level look-down shot (verifies solid legs & hip transition)

Usage:
  blender -b --factory-startup --python tools/qa_four_pose_render.py -- --config configs/character.example.json --out-dir ./work/qa_renders
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sys

import bpy
from mathutils import Matrix, Quaternion, Vector


def _aim_object(obj, target: tuple[float, float, float]) -> None:
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def setup_scene(res_x: int = 768, res_y: int = 1024) -> None:
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE_NEXT"
    sc.render.resolution_x = res_x
    sc.render.resolution_y = res_y
    sc.render.film_transparent = False
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.exposure = -0.1

    if sc.world is None:
        sc.world = bpy.data.worlds.new("QAWorld")
    sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.12, 0.14, 0.18, 1.0)
        bg.inputs[1].default_value = 0.8

    # Studio 3-point lighting aimed directly at character center (0, 0, 44)
    # FBX -90Z space: character faces -Y, left = +X, back = +Y, up = +Z.
    lights = [
        ("KeyLight",  "AREA", (30.0, -48.0, 82.0), (0.0, 0.0, 46.0), 3600.0, 30.0),
        ("FillLight", "AREA", (-36.0, -42.0, 62.0), (0.0, 0.0, 44.0), 1700.0, 40.0),
        ("RimLight",  "AREA", (0.0, 52.0, 74.0),   (0.0, 0.0, 40.0), 4600.0, 28.0),
    ]
    for name, ltype, loc, target, energy, size in lights:
        ld = bpy.data.lights.new(name, type=ltype)
        ld.energy = energy
        ld.size = size
        lo = bpy.data.objects.new(name, ld)
        lo.location = Vector(loc)
        _aim_object(lo, target)
        sc.collection.objects.link(lo)


def make_camera(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float = 55.0):
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    cd.clip_start = 0.1
    cd.clip_end = 1000.0
    co = bpy.data.objects.new(name, cd)
    co.location = Vector(loc)
    _aim_object(co, target)
    bpy.context.scene.collection.objects.link(co)
    return co


def attach_vmat_textures(mesh_objs: list, cid: str, content_root: pathlib.Path) -> None:
    """Bind TextureColor and optional TextureTranslucency from generated .vmdl/.vmat files onto Blender materials."""
    vmdl_path = content_root / f"agents/models/{cid}/{cid}.vmdl"
    if not vmdl_path.is_file():
        return
    vmdl_txt = vmdl_path.read_text(encoding="utf-8", errors="replace")
    remap: dict[str, pathlib.Path] = {}
    for m in re.finditer(r'from\s*=\s*"([^"]+)\.vmat"\s+to\s*=\s*"([^"]+)"', vmdl_txt):
        remap[m.group(1)] = content_root / m.group(2)

    img_cache: dict[str, bpy.types.Image] = {}

    def load_img(p: pathlib.Path, colorspace: str = "sRGB"):
        key = f"{p}|{colorspace}"
        if key in img_cache:
            return img_cache[key]
        img = bpy.data.images.load(str(p), check_existing=True)
        img.colorspace_settings.name = colorspace
        img_cache[key] = img
        return img

    seen_mats = set()
    for obj in mesh_objs:
        for mat in obj.data.materials:
            if mat is None or mat.name in seen_mats:
                continue
            seen_mats.add(mat.name)
            base_name = mat.name
            while "." in base_name and base_name.rsplit(".", 1)[1].isdigit():
                base_name = base_name.rsplit(".", 1)[0]
            vmat_p = remap.get(base_name)
            if vmat_p is None or not vmat_p.is_file():
                continue
            vmat_txt = vmat_p.read_text(encoding="utf-8", errors="replace")
            m_col = re.search(r'TextureColor\s+"([^"]+)"', vmat_txt)
            m_trn = re.search(r'TextureTranslucency\s+"([^"]+)"', vmat_txt)
            is_alpha_test = bool(re.search(r"F_ALPHA_TEST\s+1", vmat_txt))
            is_translucent = bool(re.search(r"F_TRANSLUCENT\s+1", vmat_txt))
            render_back = not bool(re.search(r"F_RENDER_BACKFACES\s+0", vmat_txt))

            mat.use_nodes = True
            mat.use_backface_culling = not render_back
            nt = mat.node_tree
            nt.nodes.clear()
            out_n = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.inputs["Roughness"].default_value = 0.62
            nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

            if m_col:
                col_p = content_root / m_col.group(1)
                if col_p.is_file():
                    tex_c = nt.nodes.new("ShaderNodeTexImage")
                    tex_c.image = load_img(col_p, "sRGB")
                    nt.links.new(tex_c.outputs["Color"], bsdf.inputs["Base Color"])

            if m_trn and (is_alpha_test or is_translucent):
                trn_p = content_root / m_trn.group(1)
                if trn_p.is_file():
                    tex_a = nt.nodes.new("ShaderNodeTexImage")
                    tex_a.image = load_img(trn_p, "Non-Color")
                    if is_alpha_test:
                        cmp_n = nt.nodes.new("ShaderNodeMath")
                        cmp_n.operation = "GREATER_THAN"
                        cmp_n.inputs[1].default_value = 0.45
                        nt.links.new(tex_a.outputs["Color"], cmp_n.inputs[0])
                        nt.links.new(cmp_n.outputs["Value"], bsdf.inputs["Alpha"])
                        if hasattr(mat, "surface_render_method"):
                            mat.surface_render_method = "DITHERED"
                    else:
                        nt.links.new(tex_a.outputs["Color"], bsdf.inputs["Alpha"])
                        if hasattr(mat, "surface_render_method"):
                            mat.surface_render_method = "BLENDED"


def reset_pose(arm_obj) -> None:
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()


def apply_world_rotation(arm_obj, bone_name: str, axis_world: tuple[float, float, float] | Vector, deg: float) -> None:
    """Rotate a pose bone around a world-space axis (immune to CS2 mirrored L/R bone local axes)."""
    pb = arm_obj.pose.bones.get(bone_name)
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


def bone_segment_axis(arm_obj, start_bone: str, end_bone: str) -> Vector | None:
    pb0 = arm_obj.pose.bones.get(start_bone)
    pb1 = arm_obj.pose.bones.get(end_bone)
    if pb0 is None or pb1 is None:
        return None
    bpy.context.view_layer.update()
    mw = arm_obj.matrix_world
    seg = (mw @ pb1.head) - (mw @ pb0.head)
    return seg.normalized() if seg.length > 1e-4 else None


def render_character_qa(cid: str, content_root: pathlib.Path, out_dir: pathlib.Path) -> None:
    model_dir = content_root / f"agents/models/{cid}"
    fbx_path = model_dir / "thirdperson_body.fbx"
    if not fbx_path.is_file():
        raise FileNotFoundError(f"Missing FBX: {fbx_path}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 0.01
    setup_scene()

    bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    arm_obj = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    if arm_obj is None:
        raise RuntimeError(f"No armature in {fbx_path}")
    mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]

    # Composite default gloves/hands onto the same armature so wrists & hands render cleanly
    gloves_fbx = model_dir / "thirdperson_default_gloves.fbx"
    if gloves_fbx.is_file():
        existing = set(bpy.data.objects)
        bpy.ops.import_scene.fbx(filepath=str(gloves_fbx))
        new_objs = [o for o in bpy.data.objects if o not in existing]
        for o in new_objs:
            if o.type == "MESH":
                o.parent = arm_obj
                for mod in o.modifiers:
                    if mod.type == "ARMATURE":
                        mod.object = arm_obj
                mesh_objs.append(o)
            else:
                bpy.data.objects.remove(o, do_unlink=True)

    attach_vmat_textures(mesh_objs, cid, content_root)

    char_out = out_dir / cid
    char_out.mkdir(parents=True, exist_ok=True)
    cam = make_camera("QACam", (0.0, -90.0, 42.0), (0.0, 0.0, 38.0), lens=52.0)
    bpy.context.scene.camera = cam

    def aim_cam(loc, target, lens=52.0):
        cam.data.lens = lens
        cam.location = Vector(loc)
        _aim_object(cam, target)

    # FBX -90Z world axes: Left = +X, Back = +Y (Forward = -Y), Up = +Z.
    # Pose 1: CS2 Loadout 20 deg forward stride (+ symmetric arms & upper-arm TiltTwist counter-roll)
    reset_pose(arm_obj)
    apply_world_rotation(arm_obj, "leg_upper_L", (1, 0, 0), -20.0)
    apply_world_rotation(arm_obj, "leg_lower_L", (1, 0, 0), 14.0)
    apply_world_rotation(arm_obj, "leg_upper_R", (1, 0, 0), 14.0)
    apply_world_rotation(arm_obj, "clavicle_L", (0, 1, 0), -10.0)
    apply_world_rotation(arm_obj, "clavicle_R", (0, 1, 0), 10.0)
    apply_world_rotation(arm_obj, "arm_upper_L", (0, 1, 0), 38.0)
    apply_world_rotation(arm_obj, "arm_upper_L", (0, 0, 1), -24.0)
    apply_world_rotation(arm_obj, "arm_upper_R", (0, 1, 0), -38.0)
    apply_world_rotation(arm_obj, "arm_upper_R", (0, 0, 1), 24.0)
    for side, roll_deg in (("L", 42.0), ("R", -42.0)):
        u_ax = bone_segment_axis(arm_obj, f"arm_upper_{side}", f"arm_lower_{side}")
        if u_ax is not None:
            apply_world_rotation(arm_obj, f"arm_upper_{side}", u_ax, roll_deg)
            apply_world_rotation(arm_obj, f"arm_upper_{side}_TWIST", u_ax, -roll_deg)
            apply_world_rotation(arm_obj, f"arm_upper_{side}_TWIST1", u_ax, -0.5 * roll_deg)
    aim_cam((28.0, -88.0, 44.0), (0.0, 0.0, 40.0), lens=54.0)
    bpy.context.scene.render.filepath = str(char_out / "01_loadout_stride.png")
    bpy.ops.render.render(write_still=True)

    # Pose 2: 62 deg symmetric wide-stance deep squat (checks groin crease & thigh/knee smoothness)
    reset_pose(arm_obj)
    apply_world_rotation(arm_obj, "leg_upper_L", (0, 1, 0), -31.0)
    apply_world_rotation(arm_obj, "leg_upper_R", (0, 1, 0), 31.0)
    apply_world_rotation(arm_obj, "leg_upper_L", (1, 0, 0), -82.0)
    apply_world_rotation(arm_obj, "leg_upper_R", (1, 0, 0), -82.0)
    apply_world_rotation(arm_obj, "leg_lower_L", (1, 0, 0), 112.0)
    apply_world_rotation(arm_obj, "leg_lower_R", (1, 0, 0), 112.0)
    aim_cam((0.0, -68.0, 34.0), (0.0, 0.0, 32.0), lens=50.0)
    bpy.context.scene.render.filepath = str(char_out / "02_wide_squat_62.png")
    bpy.ops.render.render(write_still=True)

    # Pose 3: 180 deg axial forearm/wrist weapon inspect spin (simulates TiltTwist 50% / 100% roll distribution)
    reset_pose(arm_obj)
    apply_world_rotation(arm_obj, "arm_upper_R", (0, 1, 0), -30.0)
    apply_world_rotation(arm_obj, "arm_upper_R", (0, 0, 1), 22.0)
    apply_world_rotation(arm_obj, "arm_lower_R", (0, 0, 1), 40.0)
    fa_ax = bone_segment_axis(arm_obj, "arm_lower_R", "hand_R")
    if fa_ax is not None:
        apply_world_rotation(arm_obj, "arm_lower_R_TWIST", fa_ax, 90.0)
        apply_world_rotation(arm_obj, "arm_lower_R_TWIST1", fa_ax, 180.0)
        apply_world_rotation(arm_obj, "hand_R", fa_ax, 180.0)
    pb_h = arm_obj.pose.bones.get("hand_R")
    tgt_wrist = (arm_obj.matrix_world @ pb_h.head) if pb_h else Vector((-12.0, -8.0, 50.0))
    aim_cam((tgt_wrist.x - 10.0, tgt_wrist.y - 34.0, tgt_wrist.z + 4.0), tuple(tgt_wrist), lens=65.0)
    bpy.context.scene.render.filepath = str(char_out / "03_wrist_inspect_180.png")
    bpy.ops.render.render(write_still=True)

    # Pose 4: Side-backlit leg silhouette & 50 deg horizontal head turn (neck/collar/face normals)
    reset_pose(arm_obj)
    apply_world_rotation(arm_obj, "neck_0", (0, 0, 1), 22.0)
    apply_world_rotation(arm_obj, "head_0", (0, 0, 1), 28.0)
    aim_cam((82.0, -18.0, 42.0), (0.0, 0.0, 40.0), lens=56.0)
    bpy.context.scene.render.filepath = str(char_out / "04_backlit_profile.png")
    bpy.ops.render.render(write_still=True)

    # Pose 5: First-person look-down shot from CS2 eye level (checks solid legs & hip transition)
    reset_pose(arm_obj)
    apply_world_rotation(arm_obj, "leg_upper_L", (1, 0, 0), -12.0)
    apply_world_rotation(arm_obj, "leg_upper_R", (1, 0, 0), 8.0)
    aim_cam((0.0, -6.5, 64.5), (0.0, -8.0, 14.0), lens=26.0)
    bpy.context.scene.render.filepath = str(char_out / "05_firstperson_lookdown.png")
    bpy.ops.render.render(write_still=True)

    print(f"  [QA] Rendered 5 poses -> {char_out}")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(description="Render 5 high-stress CS2 QA poses per character.")
    parser.add_argument("--config", type=pathlib.Path, required=True)
    parser.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path("./work/qa_renders"))
    parser.add_argument("--only", type=str, default="")
    args = parser.parse_args(argv)

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    content_root = (base_dir / doc["content_root"]).resolve()
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    for ch in doc["characters"]:
        if only and ch["id"] not in only:
            continue
        render_character_qa(ch["id"], content_root, args.out_dir.resolve())


if __name__ == "__main__":
    main()
