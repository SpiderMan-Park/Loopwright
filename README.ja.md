# Loopwright

[English](README.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md) · [Italiano](README.it.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Polski](README.pl.md) · [Português do Brasil](README.pt-BR.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

**Codex と Blender でキャラクターをモデリング。** キャラクターの説明文、正面・側面・背面の三面図、または編集したいメッシュから始められます。Loopwright は元のデータを変更せず、実行ごとにレンダリング画像、計測値、レビュー履歴を保存します。

| 出発点 | コマンド | できること |
| --- | --- | --- |
| キャラクターのアイデア | `create` | 身長、体格、髪型、配色を指定して、後から編集できるキャラクターを作成します。 |
| 参考画像 | `reference` | 位置合わせ済みの画像を基にプロポーションを調整し、各方向からシルエットを確認します。 |
| 既存のモデル | `edit` | メッシュの検査、選択したパーツの調整、面数の上限を守ったトポロジーの変更ができます。 |

## Codex で始める

Codex でプロジェクトのルートディレクトリを開きます。`$loopwright` で[プロジェクトのスキル](.agents/skills/loopwright/SKILL.md)を呼び出し、変更したい点とそのまま残したい点を伝えてください。

> `$loopwright` 添付の正面図・側面図・背面図を使ってください。メッシュのポリゴン数は削減せず、四角形ポリゴン 10 万枚を目標にしてください。顔、髪、服を元の画像と比較し、特に差が目立つ箇所を示してください。

Codex は、計画、参考資料の整理、モデリング、テクニカルアート、独立したレビューの [5 つの役割](.agents/skills/loopwright/references/team.md)に作業を分担させることができます。Blender はローカルで動作します。CLI を単独で使う場合、エージェントチームの起動やクラウドモデルの呼び出しは行いません。

## Blender と Python のセットアップ

Python 3.10 以降と Blender が必要です。本プロジェクトは Blender 4.2.15 LTS で動作確認済みです。プロジェクトのルートディレクトリで依存パッケージをインストールし、実行環境を確認します。

```sh
python -m pip install -r requirements.txt
python .agents/skills/loopwright/scripts/rt.py doctor --json
```

お使いの環境で `python3` を使う場合は、すべてのコマンド例で読み替えてください。`blender` に `PATH` を通すか、[.env.example](.agents/skills/loopwright/.env.example) を同じフォルダーに `.env` という名前でコピーします。ファイル内の相対パスは、このファイルがあるディレクトリを基準に解決されます。このファイルは公開しないでください。CLI は Windows では `.\loopwright.cmd`、macOS と Linux では `sh ./loopwright` で手軽に起動できます。

## 3 つのワークフローを試す

最初の例では旅人を作成します。2 番目の例では、位置合わせ済みの画像を 3 枚用意してください。3 番目の例では付属の球体を使い、三角形ポリゴン 2,000 枚までの削減を明示的に許可します。モデリングコマンドに `--plan` を追加すると、Blender を起動する前に設定を確認できます。

```sh
python .agents/skills/loopwright/scripts/rt.py create --brief "Traveler" --hair short --primary "#335C9B" --accent "#A83640" --topology quads --no-reduce --formats glb --output runs/traveler
python .agents/skills/loopwright/scripts/rt.py reference --front front.png --side side.png --back back.png --output runs/from-views
python .agents/skills/loopwright/scripts/rt.py edit examples/sphere_high.obj --topology triangles --faces 2000 --reduce --formats obj --output runs/sphere
python .agents/skills/loopwright/scripts/rt.py progress --run runs/traveler
```

付属のベースモデルは、パーツごとに分かれたデフォルメ調の旅人です。基本的なマテリアルと UV が設定されています。特徴的な体つきの表現、写実的な肖像の制作、衣服の細部の作り込み、リギングには、追加のモデリングとレビューが必要です。

### メッシュの設定

- `--topology keep` は入力メッシュのトポロジーを維持します。変換する場合は `triangles` または `quads` を指定します。
- `--faces` で目標面数、`--face-limit` でポリゴン数の上限、`--max-triangles` で三角形分割後の面数の上限を設定します。
- デフォルトではポリゴン削減は無効です。削減を許可するには `--reduce` と面数の制約を併せて指定します。面数を指定するだけでは削減は許可されません。
- `--prompt` には、メッシュに関する短い指示を英語または中国語で入力できます。コマンドラインのオプションは言語を問わず指定できます。

### 参考画像とポートレート

斜めから撮影した写真を使う場合は、まず[正投影図の準備手順](.agents/skills/loopwright/references/ortho.md)に従ってください。キャラクターのバージョンとポーズを確認し、足りない方向の図を再構成して、推定で補った箇所に印を付けます。`ortho` で準備した三面図の位置を合わせ、内容を確認したディレクトリを `reference --ortho` に渡します。

元の写真は計測の基準として残してください。フィッティング用の画像と検証用の画像は分けます。`calibrate` と `refine` で各画像に共通の頭部モデルを調整し、`retain` で修正前後を比較します。`occlusion` では、衣服が計測値に与える影響を確認できます。顔の特徴点を自動検出するには、[追加の依存パッケージ](requirements-face.txt)とローカルで動作する検出器が必要です。詳しくは[微調整ガイド](.agents/skills/loopwright/references/refinement.md)をご覧ください。

キャラクターの設定画や三面図を使う場合は、`create` または `reference` に `--face-pins examples/face-pins.json` を指定し、[サンプルの座標](examples/face-pins.json)を実測値に置き換えます。写真ごとに表情が異なる場合は、顔の設定ファイルの `primary_view` に基準とする `fit` カメラの名前を指定します。眉、目、鼻、唇を個別に評価し、`check` の写真は検証にのみ使います。

## 結果を確認する

実行結果のディレクトリにある `result.json` を開きます。`output` で出力内容、`views` でレンダリング画像、`evidence` で判定の根拠を確認してください。`draft` は未達成の目標がある状態、`verified` は自動チェックに合格した状態です。`accepted` になるにはレビューの記録が必要です。`failed` は有効な候補が得られなかったことを示します。

| 確認項目 | コマンド |
| --- | --- |
| 同じ縮尺の正面図・側面図・背面図 | `inspect-ortho MODEL.blend --portable --output runs/views` |
| 顔のフィッティング後の頭部と全身の画像 | `portrait --run runs/face --include Head Eyes Hair --output runs/portrait` |
| メッシュの連結成分ごとの自己交差、縮退した三角形、折り重なった四角形 | `inspect-surfaces MODEL.blend --output runs/surfaces` |
| 較正したカメラで原写真とレンダリングをピクセル単位で比較 | `photo --run runs/face --panels --output runs/pixels` |
| トポロジーが一致する複数のメッシュで表情を連動 | `expression neutral.blend --pose posed.blend --include Head Beard --output runs/pose` |

[写真の照合と表情のガイド](.agents/skills/loopwright/references/photo.md) · `--panels` の比較画像には元の写真の一部が含まれるため、公開しないでください。カメラの較正後に `photo --fit-material Head` を使うと、マテリアルを調整したモデルを別に保存できます。RGB 一致度はその視点での色の指標です。形状や他の角度は別途確認してください。

`--include` の後には実際のメッシュ名を指定してください。別々のパーツ同士の重なりは目視で確認します。投影誤差は画像平面上での位置のずれを表す指標です。これだけでは、立体形状が元の被写体と正確に一致するかどうかは判断できません。

編集用のマスターファイルは BLEND 形式です。必要に応じて OBJ、GLB、FBX などの形式に書き出せます。GLB に書き出すとメッシュが三角形に分割されます。使用先のアプリケーションでマテリアル、ウェイト、インポート時の挙動を確認してください。

[キャラクターモデリング](.agents/skills/loopwright/references/character.md) · [CLI とレビュー](.agents/skills/loopwright/references/automation.md) · [使用例](examples/README.md)

オフラインでテスト一式を実行するには、`python -B -X utf8 tests/run_all.py` を使います。

## ライセンス

[MIT](LICENSE)
