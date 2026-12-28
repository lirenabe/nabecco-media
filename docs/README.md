# docs

リポジトリ詳細ドキュメントの索引です。入口は [README.md](../README.md) を参照してください。

| 文書 | 内容 |
| :--- | :--- |
| [quality.md](./quality.md) | 品質チェック（textlint / リンク / デザイン / 出典 / a11y / SEO／文章レビュー） |
| [deploy-dns.md](./deploy-dns.md) | Cloudflare Workers・DNS / HTTPS |
| [pipeline.md](./pipeline.md) | 広報取得〜下書きの 3 ステップ補足・公開ゲート（`draft`）・広報画像の扱い |
| [video.md](./video.md) | ニュース動画（TTS・静止画・字幕・サムネ・YouTube 予約投稿）。記事は vol.4 から、広報は 2026-12 から。週刊と広報は帯の色とサムネで分ける |
| [ai-generated-images.md](./ai-generated-images.md) | AI 生成画像の運用ルール（トピック文のみ・実在の人を想起させない・開示・人間確認） |
| [kuchikomi.md](./kuchikomi.md) | 口コミの半手動取り込み（Phase 7.2） |
| [threads-citation-rules.md](./threads-citation-rules.md) | Threads 参照・掲載制約（fetch 禁止・言い換え＋permalink） |

記事下書き（Step C）の正本は [`scripts/draft-prompt.md`](../scripts/draft-prompt.md) です。  
文章の書き方チェック（下書き後）: [`scripts/prose-review-prompt.md`](../scripts/prose-review-prompt.md)／`npm run prose-review`。
