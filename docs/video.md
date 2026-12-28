# ニュース動画（アニメのニュース画面＋音声＋字幕）

週刊記事と広報要約を、ニュース読み上げ動画にするローカル工程です。サイトのビルドには含めません。YouTube 等への投稿用です。

スタジオの人物・ロゴ・画面枠に加え、タイトル帯の地、テーマ帯の型、はめ込み画像の切り抜き型、毎回同じ見出しのテーマ表示は、動画共通の素材として一度用意します。号ごとに載せるのは、タイトルの文字、話題ごとのテーマ、はめ込み画像、字幕、音声です。サムネも、人物の切り抜き・ロゴ・画面枠は共通素材にし、背景色・題名・テーマ・差し込み画像だけを号ごとに載せます。週刊と広報は、一覧でも再生中でも種類が分かるように見た目を分けます。

## 方針

| 種類 | 開始 |
| :--- | :--- |
| 記事（weekly） | **vol.4 から** |
| 広報（kouhou） | **2026年12月号から** |

- 画面左上のロゴで媒体を示す（最下部の「提供：…」帯は出さない）
- 画面のはめ込み画像は静止画のまま、話題の切り替わりで入れ替える（ズーム・パンなし）
- 号ごとのはめ込み画像も、実在の誰かを想起させない（大人も子どもも同じ）。できた顔が実在の誰かに見えるときは、人間に指示を仰ぐ。詳細は [`ai-generated-images.md`](./ai-generated-images.md)
- ロゴ右のタイトル帯には、サムネと同じ題名を動画の最初から最後まで出す。帯の高さはロゴに合わせる。帯の下に別枠は置かない
  - 週刊: 柿色の帯に `週刊なべっこニュース　第N号`
  - 広報: 緑色（サイトの seri）の帯に `{自治体名}の広報　{M}月号`
  - 帯の地は種類ごとの共通素材で、号ごとに題名の文字だけを載せる
- 原稿の `# 見出し` は、はめ込み画像の左上に墨色の帯で表示し、話題の切り替わりでフェードする。文字はタイトルより小さく、折り返さずに画像の中へ1行で収める。長い見出しは文字をさらに小さくする
  - 帯は共通の型を見出しの長さに合わせて伸ばし、話題ごとの文字を載せる
  - `オープニング`、`ヘッドライン`、`今週の秋田`、`イベント情報`、`エンディング` は、文字入りの共通素材を使い回す
- 生成時に同じ stem のサムネ JPG も書く。背景は週刊が柿色、広報が緑の単色。共通素材は、左下に縮小した二人、左上のロゴ、動画と同じ位置の画面枠。号ごとに載せるのは、ロゴ下の白い題名、テーマ、画面枠の中の差し込み画像1枚
  - 題名は週刊が `週刊なべっこニュース　第N号`、広報が `{自治体名}の広報　{M}月号`。ロゴとの間を空け、テーマより大きくする
  - テーマは題名より小さく、クリーム色の枠と墨色の縁で出す。最大3つ
  - 週刊のテーマは、`ヘッドライン1` から `ヘッドライン3` までの見出しで、番号のあとの題を台本の順に使う。`ヘッドライン` だけの行は使わない
  - 広報のテーマは、`オープニング`、`エンディング`、`ヘッドライン` 以外の見出しを台本の順に使う
- 見た目の変更は、これから生成する動画にだけ適用する。既にある MP4 は作り直さない
- 読み上げに合わせて口と目が動き、開始と終了で会釈する
- 音声は Google Cloud Text-to-Speech（Cloud Console で発行した API キー）
- 読み上げは女性 `ja-JP-Neural2-B` と男性 `ja-JP-Neural2-D` を話題ごとに交代する。最初の話題までは女性ひとり。週刊の「今週の秋田」「イベント情報」は段落（話題）ごとに交代する。`--no-alternate-voices` で従来どおり女性1声
- 週刊原稿の見出し順と、各固定セクションの読み上げ先頭は固定である。変えると `npm run video` は音声合成の前に止まる
- 字幕は焼き込み
- はめ込み画像は `data/video/stills/`（ローカル。gitignore）。対応表は同ディレクトリの `<script-stem>.json`（見出し→ファイル名）。対応表や画像が足りないときは生成を止めず、動画1本あたり最大4枚まで用意して続ける。生成に失敗したとき、またはキーが無いときは止める
- 自治体名の読みは [`dict/tts-akita-municipalities.yml`](../dict/tts-akita-municipalities.yml) を SSML `<sub alias>` で適用（例: 藤里町 → ふじさとまち）。誤読しやすい語句は [`dict/tts-phrase-readings.yml`](../dict/tts-phrase-readings.yml) で同じように差し替える（例: 申し込みはいりません → もうしこみは、いりません）。字幕・画面の漢字表記はそのまま

見出しの順は `オープニング`、`ヘッドライン`、`ヘッドライン1` から `ヘッドライン3` までです。最大3つで、半角スペースのあとに話題名を足せます。そのあとが `今週の秋田`、`イベント情報`、`エンディング` です。読み上げの先頭は次のとおりです。

```
オープニング: なべっこニュースです。
ヘッドライン: まず、きょうのヘッドラインを3つお伝えします。
ヘッドライン1〜3: ひとつめ。 / ふたつめ。 / みっつめ。
今週の秋田: 続いて、今週の秋田です。
イベント情報: イベント情報です。
エンディング: 以上、なべっこニュースでした。
```

## 配置

| パス | 内容 | Git |
| :--- | :--- | :--- |
| `scripts/video/anime.py` | 動画の生成。共通のスタジオ・帯の素材＋号ごとの題名・テーマ・はめ込み画像・字幕・音声・サムネ | 追跡 |
| `scripts/video/common.py` | TTS・原稿・はめ込み画像・字幕など共有ヘルパー | 追跡 |
| `scripts/video/identity.py` | 週刊／広報の題名（YouTube 用と画面用）・色 | 追跡 |
| `scripts/video/upload.py` | YouTube アップロード（予約公開可） | 追跡 |
| `dict/tts-akita-municipalities.yml` | 自治体の正しい読み（TTS 用。字幕は漢字のまま） | 追跡 |
| `dict/tts-phrase-readings.yml` | 誤読しやすい語句の読み（TTS 用。字幕は原稿のまま） | 追跡 |
| `data/video/scripts/` | 読み上げ原稿（`weekly-volN.txt` など） | 非追跡 |
| `data/video/stills/` | はめ込み画像と、号ごとの対応表 `<script-stem>.json` | 非追跡 |
| `data/video/anime/` | アニメ版の共通スタジオ素材（人物プレート、ロゴ入り背景）、動画内の共通素材（タイトル帯の地、テーマ帯の型、はめ込み画像の切り抜き型、固定見出しのテーマ）、サムネ共通素材（人物の切り抜き、ロゴ、画面枠） | 非追跡 |
| `data/video/out/` | 完成 MP4 と、同じ stem のサムネ JPG（`weekly-volN-anime.jpg` など） | 非追跡 |
| `data/video/work/` ほか | 中間生成物 | 非追跡 |
| `secrets/youtube/` | OAuth クライアント／トークン | 非追跡 |

## 前提

```bash
brew install ffmpeg
python3 -m pip install -r scripts/requirements-video.txt
```

`.env`（gitignore）:

```bash
GOOGLE_TTS_API_KEY=…
YOUTUBE_CLIENT_SECRETS=secrets/youtube/client_secret.json
YOUTUBE_TOKEN=secrets/youtube/token.json
# 任意。日本語フォントのパス（未設定時は OS ごとの候補を探索）
# NABECCO_VIDEO_FONT=/path/to/font.ttf
```

TTS キーは Cloud Console で Text-to-Speech API を有効化し、認証情報から API キーを作成します（手順: [Text-to-Speech の準備](https://cloud.google.com/text-to-speech/docs/before-you-begin)）。

YouTube 投稿は OAuth が必要です。Cloud Console で YouTube Data API v3 を有効化してください。
デスクトップ用 OAuth クライアント JSON は `secrets/youtube/client_secret.json` に置きます（`secrets/` は gitignore）。
手順は [YouTube Data API の概要](https://developers.google.com/youtube/v3/getting-started) を参照してください。

## 使い方

```bash
# 読み上げ原稿を用意（セクションは --- 区切り、先頭行 # 見出し）
# data/video/scripts/weekly-vol4.txt

# 共通スタジオ素材（人物・ロゴ・画面枠）、動画内の帯の共通素材、サムネ共通素材。素材が同じなら省略できる
npm run video -- --prepare

npm run video -- --kind weekly --vol 4

# 音声から作り直すとき（声の割り当てを変えたあとも --force-tts）
npm run video -- --kind weekly --vol 4 --force-tts

# サムネだけ書く（MP4 は作らない。過去動画の見た目合わせには使わない）
npm run video -- --kind weekly --vol 4 --thumb-only
```

出力: `data/video/out/weekly-vol4-anime.mp4` と `weekly-vol4-anime.jpg`  
画面の題名は原稿のファイル名から組み立てます。`--title` を付けると、動画のタイトル帯とサムネの両方をその題名にします。  
`npm run video:anime` も同じ生成です。画面のはめ込み画像は話題の切り替わりで静止画のまま入れ替わります。

広報は 12 月号以降、`data/video/scripts/` に原稿を置いてから次を実行します。

```bash
npm run video -- --kind kouhou --script kouhou-….txt
```

出力: `data/video/out/<script-stem>-anime.mp4` と `<script-stem>-anime.jpg`  
（現状 `--kind kouhou` は `--script` 必須。運用開始後に引数を足してよい。）

## 原稿の型

```
# オープニング
なべっこニュースです。
…

---
# ヘッドライン1 …
本文。

---
# エンディング
…
```

セクション境界で短い無音を入れます。

## YouTube アップロード

```bash
python3 -m pip install -r scripts/requirements-video.txt

# 初回だけブラウザで同意 → secrets/youtube/token.json を保存
npm run video:auth

# 予約公開（JST で指定可。内部で UTC に変換）
npm run video:upload -- \
  --kind weekly --vol 4 \
  --publish-at "2026-12-01T18:00:00+09:00"

# 送信内容の確認のみ
npm run video:upload -- --kind weekly --vol 4 --publish-at "2026-12-01T18:00:00+09:00" --dry-run
```

- `--publish-at` あり → `privacy=private` 必須。指定時刻に公開
- デフォルト題名（`--title` で上書き可）:
  - 記事（weekly）: `週刊なべっこニュース 第N号`
  - 広報（kouhou）: `{自治体名} 広報 {YYYY}年{M}月号｜なべっこニュース`  
    （例: `北秋田市 広報 2026年12月号｜なべっこニュース`。`--script-stem` / ファイル名の `kouhou-<muniId>-YYYY-MM` と `sources/municipalities.yaml` から組み立て）
- 概要（説明欄）デフォルトは下記の型で固定（`--description` で上書き可）
- デフォルトで `containsSyntheticMedia` を立てる（TTS・AI ビジュアル想定）。不要なら `--no-synthetic`
- サムネ: `--thumbnail` が無ければ、動画と同じ stem の JPG を使う。`npm run video` が書く。週刊は柿色、広報は緑の背景に、共通の人物・ロゴ・画面枠と、その号の題名・テーマ・差し込み画像を載せる。JPG が無い過去動画は、これまでどおり YouTube 側の切り出しのままにする（チャンネルの電話認証が必要な場合あり）

### 説明欄デフォルト（記事）

```
秋田の地域メディア「なべっこ」のニュース動画です。

▼ サイト
https://nabecco.media/

▼ この号の記事
https://nabecco.media/issues/vol-N/

日程・料金などの確定情報は、各公式の原本でご確認ください。
```

### 説明欄デフォルト（広報）

```
秋田の地域メディア「なべっこ」のニュース動画です。

▼ サイト
https://nabecco.media/

▼ この号の要約
https://nabecco.media/kouhou/<muniId>/YYYY-MM/

日程・料金などの確定情報は、各公式の原本でご確認ください。
```
