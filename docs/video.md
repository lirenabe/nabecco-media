# ニュース動画（画像＋音声＋字幕）

週刊記事と広報要約を、ニュース読み上げ動画にするローカル工程です。サイトのビルドには含めません。YouTube 等への投稿用です。

## 方針

| 種類 | 開始 |
| :--- | :--- |
| 記事（weekly） | **vol.4 から** |
| 広報（kouhou） | **2026年12月号から** |

- 動画は 1920×1080。音声は AAC の 48kHz ステレオで書き出す
- 動画には、題名、話題の見出し、話題の画像、字幕、読み上げ音声を入れる
- サムネは YouTube が推奨する 3840×2160 の JPG。題名、テーマ（先頭から最大3つの見出し）、画像1枚を入れる
- 題名は YouTube のデフォルト題名と同じ。`--title` で上書きできる
- 音声は Google Cloud Text-to-Speech（Cloud Console で発行した API キー）。声は `ja-JP-Neural2-B`
- 字幕は焼き込み
- 話題の画像は任意。使うときは `data/video/stills/` に JPG と対応表 `<script-stem>.json`（見出し→ファイル名）を置く。対応表があって画像が足りないときは止める
- 話題の画像は、実在の誰かを想起させない（大人も子どもも同じ）。できた顔が実在の誰かに見えるときは、人間に指示を仰ぐ。詳細は [`ai-generated-images.md`](./ai-generated-images.md)
- 自治体名の読みは [`dict/tts-akita-municipalities.yml`](../dict/tts-akita-municipalities.yml) を SSML `<sub alias>` で適用（例: 藤里町 → ふじさとまち）。誤読しやすい語句は [`dict/tts-phrase-readings.yml`](../dict/tts-phrase-readings.yml) で同じように差し替える（例: 申し込みはいりません → もうしこみは、いりません）。字幕・画面の漢字表記はそのまま

## 配置

| パス | 内容 | Git |
| :--- | :--- | :--- |
| `scripts/video/build.py` | 動画とサムネの生成 | 追跡 |
| `scripts/video/common.py` | サイズ・TTS・原稿・画像・字幕など共有ヘルパー | 追跡 |
| `scripts/video/identity.py` | 週刊／広報の題名 | 追跡 |
| `scripts/video/upload.py` | YouTube アップロード（予約公開可） | 追跡 |
| `dict/tts-akita-municipalities.yml` | 自治体の正しい読み（TTS 用。字幕は漢字のまま） | 追跡 |
| `dict/tts-phrase-readings.yml` | 誤読しやすい語句の読み（TTS 用。字幕は原稿のまま） | 追跡 |
| `data/video/scripts/` | 読み上げ原稿（`weekly-volN.txt` など） | 非追跡 |
| `data/video/stills/` | 話題の画像と、号ごとの対応表 `<script-stem>.json` | 非追跡 |
| `data/video/out/` | 完成 MP4 と、同じ名前のサムネ JPG（`weekly-volN.jpg` など） | 非追跡 |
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

npm run video -- --kind weekly --vol 4

# 音声から作り直すとき
npm run video -- --kind weekly --vol 4 --force-tts

# サムネだけ書く
npm run video -- --kind weekly --vol 4 --thumb-only
```

出力: `data/video/out/weekly-vol4.mp4` と `weekly-vol4.jpg`

広報は 12 月号以降、`data/video/scripts/` に原稿を置いてから次を実行します。

```bash
npm run video -- --kind kouhou --script kouhou-<muniId>-YYYY-MM.txt
```

出力: `data/video/out/<script-stem>.mp4` と `<script-stem>.jpg`

## 原稿の型

```
# 見出し
本文。

---
# 見出し
本文。
```

見出しは自由に付けられます。セクション境界で短い無音を入れます。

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
- サムネ: `--thumbnail` が無ければ、動画と同じ名前の JPG を使う。JPG が無ければ YouTube 側の切り出しのままにする（チャンネルの電話認証が必要な場合あり）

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
