# CS2 PMX Character Pipeline

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)

[English](./README.md) | [简体中文](./README.zh-CN.md) | [日本語](./README.ja.md)

**`.pmx` のアニメキャラクターを Counter-Strike 2 へネイティブに取り込むための技術ハンドブックと、Blender 4.2 LTS による自動化ツールチェーン――Source 2、AnimGraph2、ModelDoc36 対応。**

> **モデルは各自でご用意ください。ゲームアセットは一切含みません。** このリポジトリにあるのは、自動化スクリプト、設定テンプレート、単体テスト、技術ドキュメントだけです。Valve のバイナリも、CS2 から抽出したアセットも、第三者のモデルやテクスチャも含まれていません。スケルトンの基準データは、ステップ 1 でお手元の CS2 から抽出します。

---

## なぜこのツールが必要なのか

普通に FBX へ変換すれば、`.pmx` モデルを CS2 に入れること自体はできます。けれど、それを*破綻させずに動かす*となると話は別です。Source 2 のキャラクター基盤――`AnimGraph2`、`ModelDoc36`、そして 94 ボーンの `worldmodel.vnmskel`――は、手を抜いたところを容赦なく露わにします。

- 背の高い帽子のせいで、体全体が縮んでしまう
- ナイフを 180° インスペクトすると、手首がキャンディの包み紙のようにねじれる
- 公式グローブが突き抜けるか、たくましい男性の前腕がのぞく
- 深くしゃがむと、股関節が砂時計のようにくびれる
- 半透明マテリアルのせいで、一人称視点で自分の脚が消える

このパイプラインは、素の `.pmx` ファイルを、コンパイル・検証・VPK パッキングまで済んだ Source 2 アセットへと一気に仕上げ、その途中でこれらの問題をひとつずつ片付けていきます。

1. **ぴたりと合う 94/94 スケルトン。** 身長はバウンディングボックスではなく、解剖学的な `head` ボーン（`67.80 in`）で合わせるため、帽子や髪型で体が縮むことはありません。肩は固定して脇の裂けを防ぎ、肘と手首は誤差 `0.003 in` 未満に収めます。`wpnPivot`、38 本の指ボーン、8 つの `AnimConstraintTiltTwist` コンストレイントを含め、94 本すべてのボーンを保持します。
2. **公式グローブとの共存。** メッシュを 4 つのネイティブ `first_or_third_person` BodyGroup に分割し、CS2 の前腕軸に沿って `bmesh.utils.edge_split` で袖口を正確にカット。元の腕は不可視の `bare_arm_*.vmat` で隠します――Valve の `glove_*.vmdl_c` には一切手を加えません。
3. **極端なポーズにも耐える変形。** 脚は一定勾配の線形ワープで同軸に揃え、股関節はピボット単位でスキニングし、前腕のひねりは Valve の `arm_lower_TWIST` / `TWIST1` の 2 本に分担させます。20° の Loadout ストライド、62° のワイドスクワット、180° のフルインスペクトでも形が崩れません。
4. **Source 2 にふさわしいマテリアルと物理。** 同一のマテリアルスロットを劣化なく統合して 5 段階の PBR にまとめ、適切なシェーダー（`csgo_character.vfx` または `csgo_complex.vfx`）に振り分けます。UE4 形式でパックされた法線／メタルマップのデコードにも対応。髪や尻尾、リボンには、オプションでネイティブの `FeModel` / `JiggleBone` ソフトボディ物理を付けられ、体に沿った 5 本の `ClothShapeCapsule` コライダーがめり込みを防ぎます。
5. **コンパイル前に目で見て、コンパイル後にもう一度確かめる。** コンパイルの前に、一人称の見下ろし視点を含む、テクスチャ付きの高負荷ポーズ 5 種を Blender でレンダリングします。コンパイル後は `resourceinfo.exe` で `.vmdl_c` バイナリを検証し、出力を「クライアント＋サーバー」用のコア VPK と「クライアント専用」のテクスチャ VPK に分けることで、サーバー側の容量を 80〜88% 削減します。

---

## 想定ユーザー

- **CS2 コミュニティサーバーの運営者やワークショップ制作者**：自分の `.pmx` モデルを Source 2 に取り込む作業を、設定ファイル主導で何度でも再現できるようにしたい方。編集のたびにリギングを手で直す必要はもうありません。
- **Source 2 / ModelDoc36 のテクニカルアーティスト**：AnimGraph2 のリグ、TiltTwist コンストレイント、グローブの袖口寸法、シェーダーの規則、`FeModel` の揺れ物設定について、検証済みで文書化された具体的な情報を探している方。

---

## 動作環境

- **Windows 10 / 11（x64）**
- **Blender 4.2 LTS** と **`mmd_tools`** アドオン（従来のアドオン、Blender 4.2 拡張機能 `bl_ext.*.mmd_tools` のどちらでも可）
- **Python 3.10 以降**――Python のみのツールは標準ライブラリだけで動き、`pip install` は不要です
- ローカルにインストールされた **Counter-Strike 2**（`pak01_dir.vpk` の読み取りと、`resourceinfo.exe`・`resourcecompiler.exe` の利用のため）

---

## 5 ステップで始める

コマンドはすべて**リポジトリのルート**で実行してください。設定ファイル内の相対パスは、そのファイル自身があるディレクトリを基準に解決されます――`configs/character.example.json` が `../work/...` を指しているのはそのためです。

### ステップ 1 · CS2 のスケルトン基準を抽出する（初回のみ）

公式 `ctm_sas` のスケルトン、アタッチメント、ヒットボックス、ラグドール物理を、お手元の CS2 から直接読み取ります：

```powershell
python tools/extract_cs2_skeleton_ref.py `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --out ./work/cs2_ref_data.json
```

### ステップ 2 · キャラクターを記述する

テンプレートをコピーし、`"pmx"` を自分のモデルに向けます：

```powershell
Copy-Item configs/character.example.json configs/my_character.json
```

続いて `configs/my_character.json` を編集します：`id`、`team`、`pmx`、必要に応じて `drop_materials`、`alpha_test_materials`、`translucent_materials`、`leg_rig.crotch_z`、`jiggle` など。

### ステップ 3 · Blender パイプラインを実行する

```powershell
# 3.1 コア変換：ポーズ合わせ、94 ボーンのスキニング、4 つの BodyGroup FBX、5 段階 PBR .vmat/.tga、.vmdl
blender -b --factory-startup --python tools/build_cs2_character.py -- --config configs/my_character.json

# 3.2 bmesh edge_split による手首とグローブ袖口の精密な接合（3P・1P）
blender -b --factory-startup --python tools/refine_wrist_cuffs.py -- --config configs/my_character.json

# 3.3 線形同軸の脚、ピボット単位の股関節スキニング、180° 前腕 TiltTwist ウェイト
blender -b --factory-startup --python tools/refine_hip_and_wrist_weights.py -- --config configs/my_character.json

# 3.4（任意）Source 2 ネイティブの FeModel 髪／アクセサリ JiggleBone と 5 本の ClothShapeCapsule
blender -b --factory-startup --python tools/add_hair_accessory_jiggle.py -- --config configs/my_character.json
```

> [!TIP]
> どの Blender スクリプトも `--only <id1,id2>` を受け付けます。特定のキャラクターだけを、ほかを作り直さずに素早く試せます。

### ステップ 4 · コンパイルの前に、まず目で見る

```powershell
blender -b --factory-startup --python tools/qa_four_pose_render.py -- `
    --config configs/my_character.json `
    --out-dir ./work/qa_renders
```

`./work/qa_renders/<id>/` の画像を [docs/FOUR_POSE_QA_CHECKLIST.md](./docs/FOUR_POSE_QA_CHECKLIST.md) と照らし合わせます：

- `01_loadout_stride.png`――20° ストライド、肩の TiltTwist
- `02_wide_squat_62.png`――62° ワイドスクワット
- `03_wrist_inspect_180.png`――手首の 180° 軸回転インスペクト
- `04_backlit_profile.png`――逆光での脚のシルエット、頭部 50° 回転
- `05_firstperson_lookdown.png`――一人称の見下ろし、脚がしっかり見えること

### ステップ 5 · コンパイル、検証、パッキング

CS2 の `resourcecompiler.exe` で、`./work/content/csgo_custom` にある `.vmat` と `.vmdl` のソースを `./work/game/csgo_custom` へコンパイルしたら、検証とパッキングを行います：

```powershell
# 94 本のコアボーン、8 つの TiltTwist、4 つの BodyGroup、373 kg のラグドール、FeModel、孤立 .vtex_c ゼロを検証
python tools/verify_vmdl.py `
    --config configs/my_character.json `
    --cs2-game-dir "C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game" `
    --check-orphan-vtex

# クライアント／サーバー階層の VPK v2 にパッキング（CRC32 + 3 重 MD5 検証付き）
python tools/vpk_pack.py --game-dir ./work/game/csgo_custom --out-dir ./output/vpks
```

---

## パイプラインの全体像

```mermaid
flowchart LR
    Ref["ローカルの CS2\npak01_dir.vpk"] -->|"1. extract_cs2_skeleton_ref.py"| Json["cs2_ref_data.json\n(94 ボーン · 19 ヒットボックス · 15 物理)"]
    PMX["あなたの PMX モデル\n+ character.json"] -->|"2. build_cs2_character.py"| Raw["4 つの BodyGroup FBX\n+ .vmdl + 5 段階 PBR .vmat"]
    Json --> Raw
    Raw -->|"3. refine_wrist_cuffs.py"| Cuff["edge_split による精密カット\n3P/1P グローブ袖口"]
    Cuff -->|"4. refine_hip_and_wrist_weights.py"| Rig["線形の脚 · ピボット股関節\n前腕 TiltTwist"]
    Rig -->|"5. add_hair_accessory_jiggle.py（任意）"| Phys["ネイティブ FeModel\n髪／尻尾 + 5 本のカプセル"]
    Phys -->|"6. qa_four_pose_render.py"| QA["テクスチャ付き 5 ポーズ\n視覚 QA 画像"]
    Phys -->|"7. resourcecompiler.exe\n+ verify_vmdl.py + vpk_pack.py"| VPK["custom_core.vpk（クライアント+サーバー）\ncustom_textures.vpk（クライアント）"]
```

---

## ディレクトリ構成

| パス | 内容 |
| --- | --- |
| `docs/PMX_TO_CS2_HANDBOOK.md` | 全 12 章の技術ハンドブック：座標系、ボーン、グローブ、股関節と脚の数学、シェーダー、FeModel 物理、QA |
| `docs/FOUR_POSE_QA_CHECKLIST.md` | オフラインレンダリングのレッドライン合格基準とトラブルシューティング表 |
| `configs/character.example.json` | 全フィールドを網羅したキャラクター設定テンプレート |
| `tools/extract_cs2_skeleton_ref.py` | ローカルの CS2 から 94 ボーンのスケルトン、アタッチメント、ヒットボックス、ラグドール物理を抽出 |
| `tools/bone_classifier.py` | 多言語（日 / 中 / 英 / VRM / UE4）ボーン分類器と、一定勾配の脚ワープの数式 |
| `tools/build_cs2_character.py` | 中核となる Blender 4.2 PMX → ModelDoc36 変換器：リギング、BodyGroup、5 段階 PBR、UE4 法線デコード、素肌の腕の非表示 |
| `tools/refine_wrist_cuffs.py` | `bmesh.utils.edge_split` による 3P・1P の手首とグローブ袖口の精密接合（`jiggle_*` ボーンは保持） |
| `tools/refine_hip_and_wrist_weights.py` | 冪等な脚の同軸アライメント、ピボット単位の外股スキニング、180° 前腕 `TiltTwist` ウェイト |
| `tools/add_hair_accessory_jiggle.py` | Source 2 ネイティブの `FeModel` / `JiggleBone` ソフトボディと 5 本の `ClothShapeCapsule` コライダー |
| `tools/qa_four_pose_render.py` | テクスチャ付き 5 ポーズの EEVEE Next QA レンダラー（グローブを着けた手と一人称見下ろしを含む） |
| `tools/verify_vmdl.py` | `.vmdl_c` バイナリの自動検証と孤立 `.vtex_c` のスキャン |
| `tools/vpk_pack.py` | 決定的な単一ファイル VPK v2 パッカー兼検証ツール（クライアント／サーバー階層化対応） |
| `tests/test_pure_python_tools.py` | Blender 不要の単体テスト：ボーン分類、VPK の往復変換、KV3 解析、設定の検証 |

---

## テストの実行

Python だけで書かれたモジュールは、Blender も CS2 も起動せずにオフラインでテストできます：

```powershell
python -B tests/test_pure_python_tools.py
```

---

## ライセンス

[MIT + No Capture License (MITNC-1.1)](./LICENSE)（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`）のもとで公開されている、ソースアベイラブルライセンスです。原文：[the-shop/mitnc `v1.1`](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)。

ライセンス第 2 条に定める「除外当事者」（Excluded Parties）を除き、誰もが MIT と同等の権利――商用利用、改変、フォーク、再配布――を無償で得られます。
