#!/usr/bin/env node
/**
 * 広報の号ずれ・取りこぼしチェック。
 *
 *   npm run check:kouhou-issues
 *     追跡中の号ページ（title / ファイル名 / URL の月 / 同じ PDF の重複）。
 *     ローカルに抽出があれば、同じ sha の表紙月とも照合する。CI 向け。
 *
 *   npm run check:kouhou-issues -- --live
 *     上記に加え、公式一覧の最新表示と、今の取得ルールが拾う PDF を比べる。
 *     新しい広報を取得したあとに実行する。自治体サイトへアクセスする。
 *
 *   npm run check:kouhou-issues -- --live --only city-daisen,city-oga
 */
import path from 'node:path';
import { loadSources } from './lib/sources.mjs';
import {
  checkExtracts,
  checkPages,
  listingNewestYm,
  loadKouhouPages,
  runLiveIssueCheck,
} from './lib/kouhou-issue-check.mjs';
import {
  monthFromCover,
  monthFromUrl,
  monthsFromHtml,
  monthsFromLabel,
  newestYm,
  titleYearMonth,
} from './lib/kouhou-issue-month.mjs';

const ROOT = path.resolve(import.meta.dirname, '..');

function parseArgs(argv) {
  const opts = { live: false, only: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--live') opts.live = true;
    else if (a === '--only' && argv[i + 1]) {
      opts.only = new Set(
        argv[++i]
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      );
    } else if (a === '--help' || a === '-h') opts.help = true;
  }
  return opts;
}

function assert(cond, msg) {
  if (!cond) {
    console.error(`check:kouhou-issues: self-test ${msg}`);
    process.exit(1);
  }
}

function selfTest() {
  assert(
    monthFromUrl('https://www.city.semboku.akita.jp/government/kouhou/2026/11/koho2611_0140.pdf') ===
      '2026-11',
    'semboku URL month',
  );
  assert(
    monthFromUrl(
      'https://www.city.yurihonjo.lg.jp/_res/projects/default_project/_page_/001/013/835/202610-a3.pdf',
    ) === '2026-10',
    'yurihonjo URL month',
  );
  assert(
    monthFromUrl(
      'https://www.city.yurihonjo.lg.jp/_res/projects/default_project/_page_/001/013/981/2026-a3-2-1.pdf',
    ) === '',
    'year-only URL must stay unknown',
  );
  assert(monthFromUrl('https://www.city.daisen.lg.jp/uploads/public/archive_0000007353_00/1201HP.pdf') === '', 'daisen URL has no year-month');
  assert(monthFromUrl('https://www.vill.ogata.akita.jp/uploads/public/archive_0000006141_00/2701.pdf') === '2027-01', 'ogata YYMM');
  assert(monthFromUrl('https://www.town.ikawa.akita.jp/uploaded/attachment/2809.pdf') === '', 'attachment id is not YYMM');
  assert(
    monthFromUrl('https://www.town.fujisato.akita.jp/up/files/town/koho/koho_2026/%E5%BA%83%E5%A0%B1%EF%BC%97%EF%BC%90%EF%BC%90%E5%8F%B7%EF%BC%88%E4%BB%A4%E5%92%8C%EF%BC%90%EF%BC%98%E5%B9%B4%EF%BC%91%EF%BC%92%E6%9C%88%E5%8F%B7%EF%BC%89_R2.pdf') === '2026-12',
    'zenkaku reiwa month in URL',
  );
  assert(monthFromUrl('https://www.city.oga.akita.jp/material/files/group/1/kouhouR9-1.pdf') === '2027-01', 'oga reiwa file');
  assert(
    monthFromUrl('https://www.city.kazuno.lg.jp/material/files/group/1/R8-1028-1201-mihiraki.pdf') === '',
    'kazuno issue number is not a month',
  );
  assert(
    monthFromUrl('https://www.city.odate.lg.jp/uploads/public/pages_0000014049_00/20261105(%E7%95%AA%E5%8F%B7%E5%89%8A%E9%99%A4).pdf') ===
      '2026-11',
    'odate YYYYMMDD',
  );
  assert(titleYearMonth('仙北市 広報 2026年10月号') === '2026-10', 'title month');
  assert(
    monthsFromLabel('広報せんぼく 2026年11月号', {}).includes('2026-11'),
    'listing label month',
  );
  assert(
    monthsFromLabel('広報せんぼく 令和8年4月号～令和9年3月号', {}).length === 0,
    'backnumber range is not an issue month',
  );
  assert(
    monthsFromLabel('コモッセ通信12・1月号', { nowYm: '2026-12' }).length === 0,
    'combined month newsletter is not a kouhou issue',
  );
  assert(
    monthsFromLabel('だいせん日和2月号', { nowYm: '2026-12' }).includes('2026-02'),
    'archive February in December stays in the current year',
  );
  assert(
    monthsFromLabel('1月号', { nowYm: '2026-12' }).includes('2027-01'),
    'January issue listed in December is next year',
  );
  const higashi = monthsFromHtml(
    '<a href="https://vill.higashinaruse.lg.jp/wp-content/uploads/2026/01/old.pdf">1月号（PDF）</a><a href="https://vill.higashinaruse.lg.jp/wp-content/uploads/2026/12/kouhou_202612.pdf">12月号（PDF）</a>',
    'https://vill.higashinaruse.lg.jp/',
    '2026-12',
  );
  assert(newestYm(higashi.months) === '2026-12', `archive January URL must not become next January: ${higashi.months}`);
  const mitane = monthsFromHtml(
    '<h2>広報みたね1月号【No250】</h2><a href="https://example.invalid/mitane_No250_all.pdf">全ページ</a>',
    'https://example.invalid/',
    '2026-12',
  );
  assert(newestYm(mitane.months) === '2027-01', `visible issue heading: ${mitane.months}`);
  const gojome = monthsFromHtml(
    '<a href="https://www.town.gojome.akita.jp/town/sosikiannai/machi/koho/3218">令和9年1月号 （No.1109）</a><div>令和9年2月号 （No.1110）</div><div>令和9年12月号 （No.1120）</div>',
    'https://www.town.gojome.akita.jp/town/kouhou-sns/kouhou/3219',
    '2027-01',
  );
  assert(
    listingNewestYm([{ parsed: gojome }]) === '2027-01',
    `unlinked future months must not beat the linked newest issue: ${listingNewestYm([{ parsed: gojome }])}`,
  );
  assert(
    monthFromCover('--- page 1 ---\n11\n2026\n広報せんぼく\nNo.410\n10 月5 日開催\n') === '2026-11',
    'semboku cover masthead',
  );
  assert(
    monthFromCover('--- page 1 ---\n12\n12\n2026\nいかわ\n') === '2026-12',
    'ikawa cover masthead',
  );
  assert(
    monthFromCover('--- page 1 ---\n12\n2026\n広報せんぼく\nNo.411\n11 月14 日開催\n') === '2026-12',
    'event date on cover must not replace masthead month',
  );

  const mismatched = checkPages([
    {
      file: 'city-semboku__2026-10.md',
      rel: 'src/content/kouhou/city-semboku__2026-10.md',
      title: '仙北市 広報 2026年10月号',
      muniId: 'city-semboku',
      yearMonth: '2026-10',
      sourceUrl: 'https://www.city.semboku.akita.jp/government/kouhou/2026/11/koho2611_0140.pdf',
      sha256: 'abc',
    },
  ]);
  assert(
    mismatched.some((msg) => msg.includes('sourceUrl の月 2026-11')),
    'October page citing November URL must fail',
  );
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(`Usage: node scripts/check-kouhou-issues.mjs [--live] [--only id1,id2]
  default: committed 号 pages (+ local extracts when present)
  --live: also compare official listings with the current fetch pick`);
    return;
  }

  selfTest();

  const pages = await loadKouhouPages(ROOT);
  const scoped = opts.only ? pages.filter((p) => opts.only.has(p.muniId)) : pages;
  const failures = checkPages(scoped);
  const extracts = await checkExtracts(ROOT, scoped);
  failures.push(...extracts.failures);

  for (const msg of extracts.warnings) console.warn(`WARN  ${msg}`);

  if (opts.live) {
    const { sources, defaults } = await loadSources();
    console.log('\nlive listing check');
    const live = await runLiveIssueCheck({
      sources,
      defaults,
      root: ROOT,
      only: opts.only,
      pages: scoped,
    });
    failures.push(...live.failures);
    for (const msg of live.warnings) console.warn(`WARN  ${msg}`);
  }

  if (failures.length) {
    console.error(`\ncheck:kouhou-issues: ${failures.length} failure(s)`);
    for (const msg of failures) console.error(`  - ${msg}`);
    process.exit(1);
  }

  const extractNote = extracts.sawExtract ? ' + extracts' : '';
  const liveNote = opts.live ? ' + live listings' : '';
  console.log(`check:kouhou-issues: ok (${scoped.length} pages${extractNote}${liveNote})`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
