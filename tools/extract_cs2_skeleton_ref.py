#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
extract_cs2_skeleton_ref.py
Reads the official CS2 character reference model (`agents/models/ctm_sas/ctm_sas.vmdl_c`)
from the user's own local CS2 installation (`game/csgo/pak01_dir.vpk`), inspects its
DATA / MDAT / PHYS blocks with Valve's `resourceinfo.exe`, and emits `cs2_ref_data.json`
(94 skeleton bones with local/world transforms, 17 official attachments, 19 cstrike hitboxes,
15 ragdoll physics bodies, and 14 physics joints).

No Valve game assets are bundled with this repository; run this script once against your
local Counter-Strike 2 installation before building custom character models.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import struct
import subprocess
import tempfile
from typing import Any


def quat_mul(q1: list[float], q2: list[float]) -> list[float]:
    """Multiply two XYZW quaternions."""
    x1, y1, z1, w1 = q1
    x2, y2, z2, w2 = q2
    return [
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ]


def quat_norm(q: list[float]) -> list[float]:
    mag = math.sqrt(sum(c * c for c in q))
    if mag < 1e-12:
        return [0.0, 0.0, 0.0, 1.0]
    return [c / mag for c in q]


def quat_rotate_vec(q: list[float], v: list[float]) -> list[float]:
    """Rotate 3D vector v by XYZW unit quaternion q."""
    qx, qy, qz, qw = quat_norm(q)
    vx, vy, vz = v
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    return [
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    ]


def read_vpk_entry(csgo_dir: pathlib.Path, target_rel: str) -> bytes:
    """Extract a single file from a multi-archive Valve pak01_dir.vpk."""
    vpk_dir = csgo_dir / "pak01_dir.vpk"
    data = vpk_dir.read_bytes()
    sig, ver, tree_size = struct.unpack_from("<III", data, 0)
    if sig != 0x55AA1234 or ver != 2:
        raise ValueError(f"Unexpected VPK header in {vpk_dir}")

    pos = 28
    base_off = 28 + tree_size
    while True:
        end = data.index(b"\x00", pos)
        ext = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
        if not ext:
            break
        while True:
            end = data.index(b"\x00", pos)
            path = data[pos:end].decode("utf-8", "replace")
            pos = end + 1
            if not path:
                break
            while True:
                end = data.index(b"\x00", pos)
                name = data[pos:end].decode("utf-8", "replace")
                pos = end + 1
                if not name:
                    break
                _crc, preload, arch, offset, length, _term = struct.unpack_from("<IHHIIH", data, pos)
                preload_bytes = data[pos + 18 : pos + 18 + preload]
                pos += 18 + preload
                full = (path + "/" if path != " " else "") + name + ("." + ext if ext != " " else "")
                if full == target_rel:
                    if length == 0:
                        return preload_bytes
                    if arch == 0x7FFF:
                        return preload_bytes + data[base_off + offset : base_off + offset + length]
                    pak = csgo_dir / f"pak01_{arch:03d}.vpk"
                    with pak.open("rb") as f:
                        f.seek(offset)
                        return preload_bytes + f.read(length)
    raise FileNotFoundError(f"Entry '{target_rel}' not found in {vpk_dir}")


def _strip_kv3_comments(text: str) -> str:
    """Remove // and /* */ comments outside double-quoted KV3 strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _req_match(pattern: str, text: str, label: str) -> str:
    m = re.search(pattern, text)
    if m is None:
        raise ValueError(f"Expected KV3 field '{label}' matching {pattern!r}")
    return m.group(1)


def extract_balanced(text: str, start_idx: int, open_ch: str, close_ch: str) -> tuple[str, int]:
    """Return substring inside balanced delimiters starting at the first open_ch >= start_idx (comment/string aware)."""
    n = len(text)
    j = start_idx
    in_str = False
    esc = False
    depth = 0
    open_pos = -1

    while j < n:
        ch = text[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            j += 1
            continue
        if ch == "/" and j + 1 < n and text[j + 1] == "/":
            j += 2
            while j < n and text[j] != "\n":
                j += 1
            continue
        if ch == "/" and j + 1 < n and text[j + 1] == "*":
            j += 2
            while j + 1 < n and not (text[j] == "*" and text[j + 1] == "/"):
                j += 1
            j = min(n, j + 2)
            continue
        if ch == '"':
            in_str = True
            j += 1
            continue
        if open_pos < 0:
            if ch == open_ch:
                open_pos = j
                depth = 1
            j += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_pos + 1 : j], j + 1
        j += 1

    if open_pos < 0:
        raise ValueError(f"Could not find '{open_ch}' after index {start_idx}")
    raise ValueError(f"Unclosed '{open_ch}' starting at {open_pos}")


def split_top_level_objects(array_inner: str) -> list[str]:
    """Split a KV3 array body into top-level '{ ... }' object interiors."""
    objs: list[str] = []
    pos = 0
    n = len(array_inner)
    in_str = False
    esc = False
    while pos < n:
        ch = array_inner[pos]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            pos += 1
            continue
        if ch == "/" and pos + 1 < n and array_inner[pos + 1] == "/":
            pos += 2
            while pos < n and array_inner[pos] != "\n":
                pos += 1
            continue
        if ch == "/" and pos + 1 < n and array_inner[pos + 1] == "*":
            pos += 2
            while pos + 1 < n and not (array_inner[pos] == "*" and array_inner[pos + 1] == "/"):
                pos += 1
            pos = min(n, pos + 2)
            continue
        if ch == '"':
            in_str = True
            pos += 1
            continue
        if ch == "{":
            body, end = extract_balanced(array_inner, pos, "{", "}")
            objs.append(body)
            pos = end
            continue
        pos += 1
    return objs


def parse_vec_list(text: str) -> list[list[float]]:
    cleaned = _strip_kv3_comments(text)
    out: list[list[float]] = []
    for m in re.finditer(r"\[([^\[\]]+)\]", cleaned):
        nums = [float(x.strip()) for x in m.group(1).split(",") if x.strip()]
        if nums:
            out.append(nums)
    return out


def parse_skeleton_from_data(data_kv3: str) -> list[dict[str, Any]]:
    ms = data_kv3.find("m_modelSkeleton")
    if ms < 0:
        raise ValueError("m_modelSkeleton block not found in DATA output")
    skel_body, _ = extract_balanced(data_kv3, ms, "{", "}")

    bn_body, _ = extract_balanced(skel_body, skel_body.index("m_boneName"), "[", "]")
    names = re.findall(r'"([^"]+)"', bn_body)

    par_body, _ = extract_balanced(skel_body, skel_body.index("m_nParent"), "[", "]")
    parents = [int(x) for x in re.findall(r"-?\d+", par_body)]

    pos_body, _ = extract_balanced(skel_body, skel_body.index("m_bonePosParent"), "[", "]")
    local_pos = parse_vec_list(pos_body)

    rot_body, _ = extract_balanced(skel_body, skel_body.index("m_boneRotParent"), "[", "]")
    local_rot = parse_vec_list(rot_body)

    if not (len(names) == len(parents) == len(local_pos) == len(local_rot)):
        raise ValueError(
            f"Skeleton array length mismatch: names={len(names)}, parents={len(parents)}, "
            f"pos={len(local_pos)}, rot={len(local_rot)}"
        )

    world_cache: dict[int, tuple[list[float], list[float]]] = {}
    visiting: set[int] = set()

    def resolve_world(idx: int) -> tuple[list[float], list[float]]:
        if idx in world_cache:
            return world_cache[idx]
        if idx in visiting:
            raise ValueError(f"Cyclic bone parent chain at index {idx} ({names[idx]})")
        visiting.add(idx)
        par = parents[idx]
        lp = local_pos[idx]
        lr = quat_norm(local_rot[idx])
        if par < 0:
            wp, wq = list(lp), list(lr)
        else:
            if par >= len(names):
                raise ValueError(f"Bone {names[idx]} references out-of-range parent index {par}")
            p_wp, p_wq = resolve_world(par)
            rot_lp = quat_rotate_vec(p_wq, lp)
            wp = [p_wp[0] + rot_lp[0], p_wp[1] + rot_lp[1], p_wp[2] + rot_lp[2]]
            wq = quat_norm(quat_mul(p_wq, lr))
        visiting.remove(idx)
        world_cache[idx] = (wp, wq)
        return wp, wq

    bones: list[dict[str, Any]] = []
    for idx, name in enumerate(names):
        wp, wq = resolve_world(idx)
        bones.append({
            "index": idx,
            "name": name,
            "parent": parents[idx],
            "local_pos": local_pos[idx],
            "local_rot_xyzw": local_rot[idx],
            "world_pos": wp,
            "world_rot_xyzw": wq,
        })
    return bones


def parse_attachments_and_hitboxes(mdat_kv3: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    att_idx = mdat_kv3.find("m_attachments")
    if att_idx < 0:
        raise ValueError("m_attachments not found in MDAT output")
    att_arr, _ = extract_balanced(mdat_kv3, att_idx, "[", "]")

    attachments: list[dict[str, Any]] = []
    for obj in split_top_level_objects(att_arr):
        m_name = re.search(r'm_name\s*=\s*"([^"]+)"', obj)
        if not m_name:
            continue
        inf_body, _ = extract_balanced(obj, obj.index("m_influenceNames"), "[", "]")
        inf_names = re.findall(r'"([^"]*)"', inf_body)
        rot_body, _ = extract_balanced(obj, obj.index("m_vInfluenceRotations"), "[", "]")
        rot_vecs = parse_vec_list(rot_body)
        off_body, _ = extract_balanced(obj, obj.index("m_vInfluenceOffsets"), "[", "]")
        off_vecs = parse_vec_list(off_body)
        attachments.append({
            "name": m_name.group(1),
            "parent_bone": inf_names[0] if inf_names else "",
            "offset": off_vecs[0] if off_vecs else [0.0, 0.0, 0.0],
            "rot_xyzw": rot_vecs[0] if rot_vecs else [0.0, 0.0, 0.0, 1.0],
        })

    hb_idx = mdat_kv3.find("m_hitboxsets")
    if hb_idx < 0:
        raise ValueError("m_hitboxsets not found in MDAT output")
    hb_sets_arr, _ = extract_balanced(mdat_kv3, hb_idx, "[", "]")

    hitboxes: list[dict[str, Any]] = []
    for set_obj in split_top_level_objects(hb_sets_arr):
        if not re.search(r'(?:key|m_name)\s*=\s*"cstrike"', set_obj):
            continue
        boxes_arr, _ = extract_balanced(set_obj, set_obj.index("m_HitBoxes"), "[", "]")
        for box in split_top_level_objects(boxes_arr):
            name = _req_match(r'm_name\s*=\s*"([^"]+)"', box, "hitbox.m_name")
            surface = _req_match(r'm_sSurfaceProperty\s*=\s*"([^"]+)"', box, "hitbox.m_sSurfaceProperty")
            bone = _req_match(r'm_sBoneName\s*=\s*"([^"]+)"', box, "hitbox.m_sBoneName")
            p0 = parse_vec_list(_req_match(r"m_vMinBounds\s*=\s*(\[[^\]]+\])", box, "hitbox.m_vMinBounds"))[0]
            p1 = parse_vec_list(_req_match(r"m_vMaxBounds\s*=\s*(\[[^\]]+\])", box, "hitbox.m_vMaxBounds"))[0]
            radius = float(_req_match(r"m_flShapeRadius\s*=\s*([0-9eE.+-]+)", box, "hitbox.m_flShapeRadius"))
            gid = int(_req_match(r"m_nGroupId\s*=\s*(\d+)", box, "hitbox.m_nGroupId"))
            hitboxes.append({
                "name": name,
                "surface": surface,
                "bone": bone,
                "point0": p0,
                "point1": p1,
                "radius": radius,
                "group_id": gid,
            })
        break
    return attachments, hitboxes


def parse_physics_from_phys(phys_kv3: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    bn_arr, _ = extract_balanced(phys_kv3, phys_kv3.index("m_boneNames"), "[", "]")
    phys_bones = re.findall(r'"([^"]+)"', bn_arr)

    parts_arr, _ = extract_balanced(phys_kv3, phys_kv3.index("m_parts"), "[", "]")
    part_objs = split_top_level_objects(parts_arr)
    phys_parts: list[dict[str, Any]] = []

    for idx, p_obj in enumerate(part_objs):
        mass = float(_req_match(r"m_flMass\s*=\s*([0-9eE.+-]+)", p_obj, "part.m_flMass"))
        capsules: list[dict[str, Any]] = []
        spheres: list[dict[str, Any]] = []

        cap_pos = p_obj.find("m_capsules")
        if cap_pos >= 0:
            cap_arr, _ = extract_balanced(p_obj, cap_pos, "[", "]")
            for c_obj in split_top_level_objects(cap_arr):
                ctr_arr, _ = extract_balanced(c_obj, c_obj.index("m_vCenter"), "[", "]")
                pts = parse_vec_list(ctr_arr)
                rad = float(_req_match(r"m_flRadius\s*=\s*([0-9eE.+-]+)", c_obj, "capsule.m_flRadius"))
                if len(pts) >= 2:
                    capsules.append({"point0": pts[0], "point1": pts[1], "radius": rad})

        sph_pos = p_obj.find("m_spheres")
        if sph_pos >= 0:
            sph_arr, _ = extract_balanced(p_obj, sph_pos, "[", "]")
            for s_obj in split_top_level_objects(sph_arr):
                ctr = parse_vec_list(_req_match(r"m_vCenter\s*=\s*(\[[^\]]+\])", s_obj, "sphere.m_vCenter"))[0]
                rad = float(_req_match(r"m_flRadius\s*=\s*([0-9eE.+-]+)", s_obj, "sphere.m_flRadius"))
                spheres.append({"center": ctr, "radius": rad})

        phys_parts.append({
            "bone": phys_bones[idx] if idx < len(phys_bones) else f"body_{idx}",
            "mass": mass,
            "capsules": capsules,
            "spheres": spheres,
        })

    joints_arr, _ = extract_balanced(phys_kv3, phys_kv3.index("m_joints"), "[", "]")
    phys_joints: list[dict[str, Any]] = []
    for j_obj in split_top_level_objects(joints_arr):
        jtype = int(_req_match(r"m_nType\s*=\s*(\d+)", j_obj, "joint.m_nType"))
        b1_i = int(_req_match(r"m_nBody1\s*=\s*(\d+)", j_obj, "joint.m_nBody1"))
        b2_i = int(_req_match(r"m_nBody2\s*=\s*(\d+)", j_obj, "joint.m_nBody2"))

        f1_arr, _ = extract_balanced(j_obj, j_obj.index("m_Frame1"), "[", "]")
        f1 = [float(x.strip()) for x in _strip_kv3_comments(f1_arr).replace("\n", ",").split(",") if x.strip()]
        f2_arr, _ = extract_balanced(j_obj, j_obj.index("m_Frame2"), "[", "]")
        f2 = [float(x.strip()) for x in _strip_kv3_comments(f2_arr).replace("\n", ",").split(",") if x.strip()]

        def read_limit(key: str) -> tuple[float, float]:
            pos = j_obj.find(key)
            if pos < 0:
                return 0.0, 0.0
            body, _ = extract_balanced(j_obj, pos, "{", "}")
            mn = float(_req_match(r"m_flMin\s*=\s*([0-9eE.+-]+)", body, f"{key}.m_flMin"))
            mx = float(_req_match(r"m_flMax\s*=\s*([0-9eE.+-]+)", body, f"{key}.m_flMax"))
            return mn, mx

        sw_en = bool(re.search(r"m_bEnableSwingLimit\s*=\s*true", j_obj))
        tw_en = bool(re.search(r"m_bEnableTwistLimit\s*=\s*true", j_obj))
        sw_min, sw_max = read_limit("m_SwingLimit")
        tw_min, tw_max = read_limit("m_TwistLimit")
        m_fric = re.search(r"m_flFriction\s*=\s*([0-9eE.+-]+)", j_obj)
        friction = float(m_fric.group(1)) if m_fric else 0.0

        phys_joints.append({
            "type": jtype,
            "body1": phys_bones[b1_i],
            "body2": phys_bones[b2_i],
            "frame1_pos": f1[:3],
            "frame1_rot": f1[4:8],
            "frame2_pos": f2[:3],
            "frame2_rot": f2[4:8],
            "swing_en": sw_en,
            "swing_min": sw_min,
            "swing_max": sw_max,
            "twist_en": tw_en,
            "twist_min": tw_min,
            "twist_max": tw_max,
            "friction": friction,
        })
    return phys_parts, phys_joints


def extract_reference(cs2_game_dir: pathlib.Path, out_json: pathlib.Path, model_rel: str = "agents/models/ctm_sas/ctm_sas.vmdl_c") -> dict[str, Any]:
    csgo_dir = cs2_game_dir / "csgo"
    resourceinfo = cs2_game_dir / "bin" / "win64" / "resourceinfo.exe"
    if not (csgo_dir / "pak01_dir.vpk").is_file():
        raise FileNotFoundError(f"CS2 pak01_dir.vpk not found under {csgo_dir}")
    if not resourceinfo.is_file():
        raise FileNotFoundError(f"Valve resourceinfo.exe not found at {resourceinfo}")

    raw_vmdl = read_vpk_entry(csgo_dir, model_rel)
    with tempfile.TemporaryDirectory() as td:
        tmp_vmdl = pathlib.Path(td) / pathlib.Path(model_rel).name
        tmp_vmdl.write_bytes(raw_vmdl)

        def run_ri(block: str) -> str:
            res = subprocess.run(
                [str(resourceinfo), "-game", str(csgo_dir), "-i", str(tmp_vmdl), "-b", block],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(f"resourceinfo -b {block} failed ({res.returncode}): {res.stdout}\n{res.stderr}")
            return res.stdout

        data_txt = run_ri("DATA")
        mdat_txt = run_ri("MDAT")
        phys_txt = run_ri("PHYS")

    bones = parse_skeleton_from_data(data_txt)
    attachments, hitboxes = parse_attachments_and_hitboxes(mdat_txt)
    phys_parts, phys_joints = parse_physics_from_phys(phys_txt)

    doc = {
        "bones": bones,
        "attachments": attachments,
        "hitboxes": hitboxes,
        "phys_parts": phys_parts,
        "phys_joints": phys_joints,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return doc


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract CS2 skeleton/hitbox/physics reference JSON from local CS2 installation.")
    parser.add_argument("--cs2-game-dir", type=pathlib.Path, required=True, help="Path to CS2 'game' directory (containing csgo/ and bin/win64/)")
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("./work/cs2_ref_data.json"), help="Output JSON path")
    parser.add_argument("--model", type=str, default="agents/models/ctm_sas/ctm_sas.vmdl_c", help="Reference agent .vmdl_c inside pak01_dir.vpk")
    args = parser.parse_args()

    doc = extract_reference(args.cs2_game_dir.resolve(), args.out.resolve(), args.model)
    print(
        f"[OK] Extracted CS2 reference -> {args.out} | "
        f"bones={len(doc['bones'])}, attachments={len(doc['attachments'])}, "
        f"hitboxes={len(doc['hitboxes'])}, phys_parts={len(doc['phys_parts'])}, phys_joints={len(doc['phys_joints'])}"
    )


if __name__ == "__main__":
    main()
