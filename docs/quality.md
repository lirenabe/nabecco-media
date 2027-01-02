# 品質チェック

ローカルと CI で使う品質チェックの詳細です。

```bash
npm run check:fast   # textlint / design / citations / md links
npm run check:precommit-content -- --vol N [kouhou.md...]  # lint-staged（記事 md）相当を指定ファイルへ
npm run build && npm run check:links:site && npm run check:a11y && npm run check:seo
npm run check        # 上記の一括（要 Playwright Chromium）
```

初回のみ a11y 用ブラウザ: `npx playwright install chromium`

Git hook: `simple-git-hooks` + `lint-staged`（`npm install` で有効化）。任意で [pre-commit](https://pre-commit.com/) も `.pre-commit-config.yaml` あり。

## 一覧

| チェック | ツール | 実行場所 | PR/`main` で失敗するか |
| :--- | :--- | :--- | :---: |
| 日本語校正 | textlint（ja-technical-writing、緩い設定。読点上限 `max-ten` / `max-comma` はオフ）。対象は下記「Markdown 対象」 | CI + pre-commit | はい |
| リンク切れ | markdown-link-check（同 Markdown 対象。`nabecco.media` は無視しない）+ linkinator（preview 巡回）。東成瀬村公式（`vill.higashinaruse.lg.jp`）は CI から Status: 0 が断続、北秋田市公式（`city.kitaakita.akita.jp`）は CI から 403 のため検査除外（出典 URL は記事に残す） | CI（md は pre-commit も） | はい |
| デザイン禁止（装飾シャドウのヒューリスティクス） | `scripts/check-design.mjs` | CI + pre-commit | はい |
| 出典の有無（構造） | `scripts/check-citations.mjs` | CI + pre-commit | はい |
| a11y | Playwright + axe（WCAG A/AA）＋ 375 / 1280 の横溢れスモーク。`.threads-embed`（公式 Threads oEmbed）は第三者 UI のため axe 対象外。iframe には `title` を付与 | CI のみ | はい |
| SEO / OGP | `scripts/check-seo.mjs`（title / description / canonical / lang / og:* / twitter:card / RSS alternate・`/rss.xml` / robots / sitemap） | CI のみ | はい |
| ファクトチェック（LLM） | stub（`npm run factcheck`） | 手動 / `workflow_dispatch` のみ | **いいえ** |
| 文章の書き方（読み物の通読・束ね・口コミ1文） | `npm run prose-review`（チェックリスト＋軽い禁則警告。通読が本体。言い直しの水増しは不合格。textlint とは別。週刊記事のみ）。日本語の機械検出は natural-japanese の lint。動かないときは同スキルの手動チェック | 手動（下書き後・公開前） | **いいえ** |
| pre-commit 相当（指定ファイル） | `npm run check:precommit-content`（textlint + posts の citations/privacy/embeds。hook と同じ系統） | 手動（下書き後） | **いいえ** |
| 公開不適合のざっくり検出 | `npm run check:public-content`（個人名・ホームパス等のヒューリスティック） | 手動（コミット／PR 前） | **いいえ** |
| 記事の私人連絡先 | `npm run check:posts-privacy`（`src/content/posts` 内の 070/080/090） | CI + pre-commit（posts） | はい |
| Threads 埋め込み | `npm run check:threads-embeds`（`.threads-embed` の途中切れ・div/blockquote 開閉・permalink 整合） | CI + pre-commit（posts） | はい |
| 広報の号ずれ | `npm run check:kouhou-issues`（号ページの title / ファイル名 / URL の月、同じ PDF の重複。ローカル抽出があれば表紙月も照合） | CI | はい |
| 広報の取りこぼし | `npm run check:kouhou-issues -- --live`（公式一覧の最新表示と取得 PDF の月。`fetch:kouhou` のあとにも走る） | 手動（取得後。自治体サイトへアクセス） | **いいえ** |

## 公開リポジトリに載せないもの

**公開リポジトリに載せるべきでないものは一切追跡ファイルに入れない。**

コミット／PR 前に次を確認します。

- 個人名や非公開のメール／電話、ホームパス、勤務先の非公開情報を追跡に入れない
- ローカル専用の補助設定・私的ヒューリスティック、生 HTML ダンプ、抽出 JSON、シークレットをコミットしない
- 私的な作業置き場や運用メモへの参照、ポータブル契約を超える工程メタを docs／スクリプトに書かない
- 記事の広報問い合わせ**固定電話**、選定した公開 Threads の embed、GA を Actions の vars 経由で渡すことなどは意図的な公開として可
- 記事に **私人の氏名**や **携帯電話（070/080/090）** を載せない（手順は `scripts/draft-prompt.md`）
- 迷ったら追跡から外す。機械チェックは漏れゼロ保証ではない

```bash
npm run check:public-content
npm run check:posts-privacy
npm run check:threads-embeds
```

`scripts/check-public-content.mjs` が `git ls-files` 対象をざっと見る。`.gitignore` の無視行や `package-lock.json` など既知の偽陽性は除外する。

## Markdown 対象（textlint / md リンク）

トップレベル `*.md`、`docs/` 配下、`src/content/` 配下の Markdown です。
パス一覧は `node scripts/markdown-paths.mjs` で確認できます。

### 文体と textlint

地の文（散文）は読者向け方針・説明では**ですます調**を基本とする（POLICY の本文など）。

箇条書きは例外とする。リスト項目は textlint の `no-mix-dearu-desumasu` に合わせ、**である調／体言止め**（「〜する／しない」など）でよい。散文と箇条の語尾を無理に揃えなくてよい。

サービス名などの固有表記は [`dict/prh-nabecco.yml`](../dict/prh-nabecco.yml)（`textlint-rule-prh`）。読み上げ・地の文では **なべっこメディア**（「なべっこの」と「メディア」を繋いだ形は不可）。画面フッタの `提供：なべっこ` など短いブランド表記は別契約。ニュース動画の自治体名の読みは [`dict/tts-akita-municipalities.yml`](../dict/tts-akita-municipalities.yml)、誤読しやすい語句は [`dict/tts-phrase-readings.yml`](../dict/tts-phrase-readings.yml)（いずれも TTS 専用。字幕は漢字のまま）。

## 補足

**ファクトチェックの限界:** 自動での真偽判定は行いません。実質的なガードは「まとまった本文セクションに URL または `> 出典` があること」と、公開前の人の確認（[POLICY.md](../POLICY.md)）です。プレースホルダ（「ここに書く」）は免除されます。

**文章の書き方チェック:** textlint では拾えない読み物としての通読・メディア声・工程メタ・地域のみ h3・口コミ1文などを、[`scripts/prose-review-prompt.md`](../scripts/prose-review-prompt.md) に沿って人が（またはエージェントが）直します。チェックリストの消化や機械警告なしだけでは合格にしません。日付始まりの要項や時刻の羅列も不合格です。出典が薄いことは、報告文を残す理由にしません。対象は週刊記事で、参照層の要約には当てません。`npm run prose-review -- --vol N`。CI の合否には入れません。

**デザインチェックの対象:** テンプレート出力に見える装飾として、`box-shadow`（`none` 以外）を設定する CSS ルールを検出します。角丸と細い罫線は許容します。

**SEO / OGP の対象:** `/`・`/issues/` です（公開号があるときは各 `/issues/[slug]/` もビルド対象）。
`lang`、title、description、絶対 URL の canonical、`robots.txt`、`sitemap-index.xml` を見ます。
OGP は `og:title` / `og:description` / `og:type` / `og:url` / `og:image` / `og:locale` と `twitter:card` です。
共有画像の既定は `public/og.png`（1200×630）。号ページは frontmatter `image` → 本文先頭画像 → 既定の順で `og:image` を選びます。
最新号は `/` でも読めますが、canonical / `og:url` の正は `/issues/vol-N/` です（サイト内メニューの最新号リンクは `/` のまま）。加えて `rel=alternate` の RSS と `/rss.xml`（公開号のみ）を検証します。Lighthouse は使わず、ビルド後 HTML を直接検証します。
