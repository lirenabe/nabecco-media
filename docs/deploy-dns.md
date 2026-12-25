# デプロイと DNS / HTTPS

## Cloudflare Workers

静的な Astro サイトを Cloudflare Workers Static Assets で配信します。`@astrojs/cloudflare` は使いません。

`main` への push、または Actions の手動実行でデプロイします。
ワークフローは Astro をビルドし、`dist/` を Worker `nabecco-media` へ上げます。
実装は `.github/workflows/deploy.yml` です。

- Astro `site`: `https://nabecco.media`（`astro.config.mjs`）。`base` は `/`
- Wrangler 設定: `wrangler.jsonc`（`assets.directory` は `./dist`、`workers_dev` は `false`）
- ハッシュ付き資産の長期キャッシュ: `public/_headers` の `/_astro/*`
- GitHub Actions の secrets: `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID`
- ビルド時の repository variables: `PUBLIC_GA_MEASUREMENT_ID` / `PUBLIC_DONATION_ONCE_URL` / `PUBLIC_DONATION_MONTHLY_URL`

公開確認は [https://nabecco.media/](https://nabecco.media/) を使います。

## DNS / HTTPS

`nabecco.media` の権威 DNS は Cloudflare です。レジストラはリポジトリ外で管理します。

- 頂点は Worker の Custom Domain
- `www` は頂点へ転送
- HTTPS と証明書は Cloudflare 側
- `workers.dev` は無効

リポジトリに DNS レコードは置きません。
