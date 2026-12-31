# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**Counter-Strike 2（Source 2 / AnimGraph2 / ModelDoc36）へ `.pmx` アニメキャラクターモデルをネイティブ導入するための技術仕様ハンドブック＆Blender 4.2 LTS 自動化ツールチェーン。**

> **BYOM（Bring Your Own Model）・ゲームアセット非同梱**：本リポジトリにはソース公開の自動化スクリプト、設定テンプレート、単体テスト、技術ドキュメントのみが含まれます。Valve 製バイナリ、CS2 抽出データ、第三者の著作権キャラクターモデル／テクスチャは一切含まれていません。リファレンス骨格データは手順 1 でご自身のローカル CS2 から抽出します。

---

## 何ができるツールか？

MMD／アニメ調の `.pmx` モデルをそのまま CS2（Source 2・`AnimGraph2`・`ModelDoc36`・94 ボーン `worldmodel.vnmskel`）へ変換すると、高い帽子で身長全体が縮む、180° インスペクトで手首がキャンディラップ状にねじ切れる、公式グローブ装着時に元の太い前腕が貫通する、62° ワイドスクワットで股関節がくびれる、一人称の足元が透過して消える、といった問題が多発します。

**CS2 PMX Character Pipeline** は、これらの解決策を **全 12 章の技術ハンドブック＋設定ファイル駆動の自動化パイプライン** として統合し、お手元の `.pmx` モデルをコンパイル＆検証済みの Source 2 アセットへ一気通貫で変換します。

1. **94/94 フルボーン厳密バインド**：解剖学的 `頭` ボーン高さ（`67.80 in`）で身長を補正し（高い帽子の影響を排除）、肩関節を固定したまま肘・手首を `< 0.003 in` 精度で一致。`wpnPivot`・指 38 ボーン・Valve 標準 8 組の `AnimConstraintTiltTwist` を完全保持します。
2. **公式 9 種の CS2 グローブ完全互換**：4 種の `first_or_third_person` BodyGroup を自動分割し、`bmesh.utils.edge_split` で 3P/1P 袖口を精密カット。公式 `glove_*.vmdl_c` を一切改変せず、12 枚の透過 `bare_arm_*.vmat` 上書きだけで元の男性腕を非表示にします。
3. **極限モーション破綻防止**：定勾配の純線形脚部同軸アライメント＋ピボット基準の滑らかな外股スキニング（20° ロードアウト歩幅と 62° ワイドスクワットを両立）＋ `arm_lower_TWIST / TWIST1` 前腕ロール分散（180° 手首インスペクトのねじれ防止）。
4. **5 段階 PBR マテリアル＆ネイティブ揺れもの物理**：同一シグネチャのスロット自動統合で Draw Call を 35%–45% 削減、`csgo_character.vfx`／`csgo_complex.vfx` の厳密な使い分け、UE4 パック法線／メタルマップ展開に対応。任意で Source 2 ネイティブの `FeModel` / `JiggleBone`（ロングヘア・尻尾アクセサリ）と 5 本の `ClothShapeCapsule` コライダーを付与できます。
5. **オフライン 5 ポーズ視覚 QA＋バイナリ検証＋階層 VPK パック**：コンパイル前にテクスチャ付きで 5 種の高負荷ポーズ（一人称足元視点含む）を自動レンダリングし、コンパイル後は `resourceinfo.exe` でバイナリ検証してクライアント／サーバー階層 VPK v2 へ出力します（サーバー側容量を 80%–88% 削減）。

---

## 想定ユーザー

- **CS2 コミュニティサーバー／Workshop 制作者**：手元の `.pmx` キャラクターを設定ファイル駆動で再現性高く Source 2 へ変換したい方。
- **Source 2 / ModelDoc36 テクニカルアーティスト**：AnimGraph2 スケルトン、TiltTwist 制約、公式グローブ袖口寸法、シェーダー選定、`FeModel` 揺れもの設定の実証済みリファレンスを探している方。

---

## 動作環境

- **Windows 10 / 11 (x64)**
- **Blender 4.2 LTS** ＋ **`mmd_tools`** アドオン（従来形式および Blender 4.2 Extensions `bl_ext.*.mmd_tools` の両方に対応）
- **Python 3.10+**（純 Python ツールは標準ライブラリのみ・追加 `pip` パッケージ不要）
- ローカルにインストール済みの **Counter-Strike 2**（`pak01_dir.vpk`・`resourceinfo.exe`・`resourcecompiler.exe` を使用）

---

## クイックスタート（5 ステップ）

以下のコマンドはすべて **リポジトリルート** から実行してください。JSON 設定ファイル（例：`configs/my_character.json`）内の相対パスは **その設定ファイルのディレクトリ基準** で解決されます（そのため `configs/character.example.json` では `../work/...` を指定しています）。

### ステップ 1：ローカル CS2 から 94 ボーン基準 JSON を抽出（初回のみ）

ローカルの `pak01_dir.vpk` から公式基準モデル `ctm_sas` の 94 ボーン・17 アタッチメント・19 ヒットボックス・15 ラグドール剛体・14 ジョイントを抽出します。

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### ステップ 2：キャラクター設定ファイルを作成

テンプレートをコピーし、`"pmx"` にお手元の `.pmx` ファイルを指定します。

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

必要に応じて `id`・`team`・`pmx`・`drop_materials`・`alpha_test_materials`・`translucent_materials`・`leg_rig.crotch_z`・`jiggle` 等を調整します。

### ステップ 3：4 段階 Blender 自動変換パイプラインを実行

```powershell
# 3.1 コア変換：ポーズ合わせ、94 ボーンバインド、4 BodyGroup FBX、5 段階 PBR .vmat/.tga、.vmdl 生成
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 3P/1P 袖口の精密 bmesh edge_split 接続
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 純線形脚部同軸アライメント、外股ピボットスキニング、180° 前腕 TiltTwist ウェイト配分
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4（任意）Source 2 ネイティブ FeModel 髪・尻尾アクセサリ JiggleBone＋5 本のカプセルコライダー追加
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> ヒント：すべての Blender スクリプトは `--only <id1,id2>` に対応しており、特定モデルだけ素早く再出力できます。

### ステップ 4：コンパイル前のオフライン 5 ポーズ視覚 QA

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

[docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md) を参照しつつ、`./work/qa_renders/<id>/` に出力される 5 枚のテクスチャ付きレンダリング画像を確認します：
- `01_loadout_stride.png`（20° ロードアウト歩幅＋上腕 TiltTwist 逆回転）
- `02_wide_squat_62.png`（62° ワイドディープスクワット）
- `03_wrist_inspect_180.png`（180° 手首インスペクト軸回転）
- `04_backlit_profile.png`（逆光サイドシルエット＋50° 水平首振り）
- `05_firstperson_lookdown.png`（一人称アイレベル足元確認）

### ステップ 5：Source 2 コンパイル、バイナリ検証＆階層 VPK パッキング

CS2 の `resourcecompiler.exe` で `./work/content/csgo_custom` を `./work/game/csgo_custom` へコンパイルした後、自動検証と VPK パックを実行します。

```powershell
# 94 ボーン、8 TiltTwist、4 BodyGroup、373 kg ラグドール、FeModel、孤立 .vtex_c ゼロを自動検証
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# クライアント／サーバー階層 VPK v2 パッキング（CRC32 + 3x MD5 検証付き）
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## パイプライン構成図

```mermaid
flowchart LR
    Ref["ローカル CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 ボーン · 19 Hitbox · 15 剛体)"]
    PMX["ユーザー PMX モデル\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 BodyGroup FBX\n+ .vmdl + 5 段階 PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["精密 edge_split\n3P/1P グローブ袖口"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["純線形脚 · 外股ピボット\n前腕 TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py (任意)"| Phys["ネイティブ FeModel\n髪/尻尾 + 5 カプセル"]
    Phys -->|"6. qa_four_pose_render.py"| QA["5 ポーズ\nテクスチャ付き視覚 QA"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk (双方)\ncustom_textures.vpk (クライアント専用)"]
```

---

## ディレクトリ構成

| パス | 内容 |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | 全 12 章の技術仕様ハンドブック（座標系、ボーン分類、グローブ袖口、線形脚・外股数式、シェーダー、FeModel、QA） |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | オフライン視覚 QA の合否基準とトラブルシューティング表 |
| `configs/character.example.json` | 全設定項目を網羅したキャラクター設定テンプレート |
| `tools/extract_cs2_skeleton_ref.py` | ローカル CS2 から 94 ボーン骨格・アタッチメント・ヒットボックス・物理情報を抽出 |
| `tools/bone_classifier.py` | 日／中／英／VRM／UE4 対応ボーン分類器＆定勾配純線形脚部アライメント関数 |
| `tools/build_cs2_character.py` | コア Blender 4.2 PMX → ModelDoc36 変換ツール（リギング、BodyGroup、5 段階 PBR、UE4 法線展開、男腕非表示） |
| `tools/refine_wrist_cuffs.py` | 3P/1P `bmesh.utils.edge_split` 袖口精密接続ツール（`jiggle_*` ボーン保持対応） |
| `tools/refine_hip_and_wrist_weights.py` | 冪等な純線形脚部同軸アライメント、外股ピボットスキニング、180° 前腕 `TiltTwist` 配分 |
| `tools/add_hair_accessory_jiggle.py` | Source 2 ネイティブ `FeModel` / `JiggleBone` 揺れもの＋5 本の `ClothShapeCapsule` コライダー |
| `tools/qa_four_pose_render.py` | `.vmat` テクスチャ＆デフォルト手部自動合成対応の 5 ポーズ EEVEE Next 視覚 QA レンダラー |
| `tools/verify_vmdl.py` | コンパイル済み `.vmdl_c` の自動バイナリ検証＆孤立 `.vtex_c` 検出ツール |
| `tools/vpk_pack.py` | 決定論的単一ファイル VPK v2 パッカー／検証器（クライアント・サーバー階層分割対応） |
| `tests/test_pure_python_tools.py` | Blender 不要の純 Python モジュール単体テスト |

---

## 単体テストの実行

Blender や CS2 を起動せずに純 Python モジュール全体をテストできます：

```powershell
python -B tests/test_pure_python_tools.py
```

---

## ライセンス

[MIT + No Capture License (MITNC-1.1)](./LICENSE)（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`・Source-Available ライセンス、公式原文：[the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)）の下で公開されています。

第 2 条に定める Excluded Party（除外対象主体）以外のすべての個人・団体・企業に対し、商用利用・改変・フォーク・再配布を含む MIT 同等の権利が無償で許諾されます。
