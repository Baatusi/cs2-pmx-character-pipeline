#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""
verify_vmdl.py
Automated binary QA verifier for compiled Source 2 `.vmdl_c` character models via
Valve's `resourceinfo.exe`:
  - All 94 CS2 core bones present (plus optional `jiggle_hair_*` / `jiggle_tail`)
  - Active non-null `m_pFeModel` + 5 `ClothShapeCapsule` colliders whenever jiggle bones exist
  - All 8 `CTiltTwistConstraint` arm anti-twist constraints
  - 4 `first_or_third_person` BodyGroup choices
  - 373.0 kg damped ragdoll total mass across 15 bodies
  - Zero coarse distance LOD masks (all `m_refLODGroupMasks == 255`)
  - Optional orphan `.vtex_c` check against compiled `.vmat_c` external references

Usage:
  python tools/verify_vmdl.py --config configs/character.example.json --cs2-game-dir "C:/.../game"
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from extract_cs2_skeleton_ref import extract_balanced


def run_ri(ri: pathlib.Path, csgo_dir: pathlib.Path, target: pathlib.Path, block: str | None = None) -> str:
    cmd = [str(ri), "-game", str(csgo_dir), "-i", str(target)]
    if block:
        cmd.extend(["-b", block])
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        raise RuntimeError(f"resourceinfo failed ({res.returncode}) on {target}: {res.stdout}\n{res.stderr}")
    return res.stdout


def count_tapered_capsules(phys_kv3: str) -> int:
    idx = phys_kv3.find("m_TaperedCapsuleRigids")
    if idx < 0:
        return 0
    arr_body, _ = extract_balanced(phys_kv3, idx, "[", "]")
    return len(re.findall(r"vSphere\s*=", arr_body))


def verify_model(vmdl_c: pathlib.Path, core_bones: set[str], ri: pathlib.Path, csgo_dir: pathlib.Path) -> dict:
    errors: list[str] = []
    if not vmdl_c.is_file():
        return {"errors": [f"Missing compiled model: {vmdl_c}"]}

    d = run_ri(ri, csgo_dir, vmdl_c, "DATA")
    p = run_ri(ri, csgo_dir, vmdl_c, "PHYS")

    bones: set[str] = set()
    bn_pos = d.find("m_boneName")
    if bn_pos < 0:
        errors.append(f"{vmdl_c.name}: missing m_boneName block")
    else:
        bn_body, _ = extract_balanced(d, bn_pos, "[", "]")
        bones = set(re.findall(r'"([^"]+)"', bn_body))
    missing = core_bones - bones
    extra = sorted(bones - core_bones)
    if missing:
        errors.append(f"{vmdl_c.name}: missing core bones: {sorted(missing)}")
    if not all(b.startswith("jiggle_") for b in extra):
        errors.append(f"{vmdl_c.name}: unexpected extra bones: {extra}")

    choices = re.findall(r'"(first_or_third_person_[^"]+)"', d)
    if len(choices) != 4:
        errors.append(f"{vmdl_c.name}: expected 4 BodyGroup choices, got {len(choices)}")

    twists = len(re.findall(r"CTiltTwistConstraint", d))
    if twists != 8:
        errors.append(f"{vmdl_c.name}: expected 8 CTiltTwistConstraints, got {twists}")

    lods: list[int] = []
    lod_pos = d.find("m_refLODGroupMasks")
    if lod_pos >= 0:
        lod_body, _ = extract_balanced(d, lod_pos, "[", "]")
        lods = [int(x) for x in re.findall(r"\d+", lod_body)]
    if not lods or not all(x == 255 for x in lods):
        errors.append(f"{vmdl_c.name}: unexpected coarse LOD masks: {lods}")

    mass = sum(float(x) for x in re.findall(r"m_flMass\s*=\s*([0-9.]+)", p))
    if abs(mass - 373.0) >= 1.0:
        errors.append(f"{vmdl_c.name}: expected 373.0 kg ragdoll mass, got {mass:.2f}")

    fe_jb = 0
    caps = 0
    if extra:
        if "m_pFeModel = null" in p or "m_pFeModel =" not in p:
            errors.append(f"{vmdl_c.name}: m_pFeModel is NULL while jiggle bones exist ({extra})")
        fe_jb = len(re.findall(r"m_flPitchStiffness", p))
        if fe_jb != len(extra):
            errors.append(f"{vmdl_c.name}: FeModel JiggleBones ({fe_jb}) != extra bones ({len(extra)})")
        caps = count_tapered_capsules(p)
        if caps < 5:
            errors.append(f"{vmdl_c.name}: expected >= 5 ClothShapeCapsule colliders, got {caps}")

    return {
        "errors": errors,
        "core_count": len(core_bones),
        "bones": len(bones),
        "jiggle_bones": extra,
        "fe_jb": fe_jb,
        "capsules": caps,
        "choices": len(choices),
        "twists": twists,
        "mass": mass,
        "lods": len(lods),
        "size_kb": vmdl_c.stat().st_size / 1024.0,
    }


def find_orphan_vtex(game_root: pathlib.Path, ri: pathlib.Path, csgo_dir: pathlib.Path) -> list[str]:
    """Detect compiled .vtex_c files not referenced by any compiled .vmat_c under game_root."""
    referenced: set[str] = set()
    for vmat_c in game_root.rglob("*.vmat_c"):
        out = run_ri(ri, csgo_dir, vmat_c, None)
        for m in re.finditer(r"([A-Za-z0-9_./-]+\.vtex)", out):
            referenced.add(m.group(1).lower() + "_c")
    orphans: list[str] = []
    for vtex_c in sorted(game_root.rglob("*.vtex_c")):
        rel = vtex_c.relative_to(game_root).as_posix().lower()
        if rel not in referenced:
            orphans.append(rel)
    return orphans


def main() -> None:
    parser = argparse.ArgumentParser(description="Binary-verify compiled CS2 character .vmdl_c models.")
    parser.add_argument("--config", type=pathlib.Path, required=True)
    parser.add_argument("--cs2-game-dir", type=pathlib.Path, required=True, help="CS2 'game' dir containing csgo/ and bin/win64/resourceinfo.exe")
    parser.add_argument("--only", type=str, default="", help="Optional comma-separated character IDs")
    parser.add_argument("--check-orphan-vtex", action="store_true", help="Also scan for unreferenced orphan .vtex_c files")
    args = parser.parse_args()

    cfg_path = args.config.resolve()
    base_dir = cfg_path.parent
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    game_root = (base_dir / doc["game_root"]).resolve()
    ref_data = json.loads((base_dir / doc["ref_json"]).resolve().read_text(encoding="utf-8"))
    core_bones = {b["name"] for b in ref_data["bones"]}

    cs2_game = args.cs2_game_dir.resolve()
    csgo_dir = cs2_game / "csgo"
    ri = cs2_game / "bin" / "win64" / "resourceinfo.exe"
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    passed = 0
    failed = 0
    for ch in doc["characters"]:
        cid = ch["id"]
        if only and cid not in only:
            continue
        vmdl_c = game_root / f"agents/models/{cid}/{cid}.vmdl_c"
        r = verify_model(vmdl_c, core_bones, ri, csgo_dir)
        if r["errors"]:
            failed += 1
            print(f"[FAIL] {cid}:")
            for err in r["errors"]:
                print(f"  - {err}")
        else:
            passed += 1
            print(
                f"[PASS] {cid:22s} ({r['size_kb']:6.1f} KB) | bones={r['core_count']}+{len(r['jiggle_bones'])}jiggle "
                f"FeJB={r['fe_jb']} Caps={r['capsules']} | choices={r['choices']} twists={r['twists']} "
                f"mass={r['mass']:.1f}kg LOD=255x{r['lods']}"
            )

    if args.check_orphan_vtex:
        orphans = find_orphan_vtex(game_root, ri, csgo_dir)
        if orphans:
            print(f"[FAIL] Found {len(orphans)} orphan .vtex_c file(s):")
            for o in orphans:
                print(f"  - {o}")
            failed += 1
        else:
            print("[PASS] 0 orphan .vtex_c files detected.")

    if failed > 0:
        print(f"\nVerification FAILED ({passed} passed, {failed} failed).")
        sys.exit(1)
    print(f"\nVerified {passed} compiled character model(s) successfully.")


if __name__ == "__main__":
    main()
