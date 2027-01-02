/**
 * 広報 issue checks:
 * - committed pages: title / filename / URL month / duplicate PDF
 * - local extracts: cover month vs the page with the same sha256
 * - live listing: official newest labeled issue vs the PDF fetch would pick
 */
import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { fetchText, sleep } from './http.mjs';
import { loadManifest } from './manifest.mjs';
import { POLITE_DELAY_MS, resolvePdfUrl } from './kouhou-resolve.mjs';
import {
  currentYearMonthJst,
  htmlTitle,
  monthFromCover,
  monthFromUrl,
  monthsBetween,
  monthsFromHtml,
  monthsFromLabel,
  newerYearLinks,
  newestYm,
  pageYearContext,
  titleYearMonth,
} from './kouhou-issue-month.mjs';

const KOUHOU_DIR = 'src/content/kouhou';
const EXTRACT_ROOT = 'data/kouhou/extracted';

function frontmatterField(raw, key) {
  const m = new RegExp(`^${key}:\\s*"?([^"\\n]+)"?\\s*$`, 'm').exec(raw);
  return m?.[1]?.trim() || '';
}

export async function loadKouhouPages(root) {
  const dir = path.join(root, KOUHOU_DIR);
  const files = (await readdir(dir)).filter((f) => f.endsWith('.md')).sort();
  const pages = [];
  for (const file of files) {
    const raw = await readFile(path.join(dir, file), 'utf8');
    const muniId = frontmatterField(raw, 'muniId');
    const yearMonth = frontmatterField(raw, 'yearMonth');
    pages.push({
      file,
      rel: `${KOUHOU_DIR}/${file}`,
      raw,
      title: frontmatterField(raw, 'title'),
      muniId,
      yearMonth,
      sourceUrl: frontmatterField(raw, 'sourceUrl'),
      sha256: frontmatterField(raw, 'sha256'),
    });
  }
  return pages;
}

export function checkPages(pages) {
  const failures = [];
  const byMuni = new Map();

  for (const page of pages) {
    const expectedFile = `${page.muniId}__${page.yearMonth}.md`;
    if (!page.muniId || !/^\d{4}-\d{2}$/.test(page.yearMonth)) {
      failures.push(`${page.rel}: muniId / yearMonth が読めない`);
      continue;
    }
    if (page.file !== expectedFile) {
      failures.push(`${page.rel}: ファイル名が yearMonth ${page.yearMonth} と一致しない`);
    }
    const titleYm = titleYearMonth(page.title);
    if (!titleYm) {
      failures.push(`${page.rel}: title から号の年月が読めない (${page.title})`);
    } else if (titleYm !== page.yearMonth) {
      failures.push(`${page.rel}: title の月 ${titleYm} が yearMonth ${page.yearMonth} と違う`);
    }
    const urlYm = monthFromUrl(page.sourceUrl);
    if (urlYm && urlYm !== page.yearMonth) {
      failures.push(
        `${page.rel}: sourceUrl の月 ${urlYm} が yearMonth ${page.yearMonth} と違う (${page.sourceUrl})`,
      );
    }

    const list = byMuni.get(page.muniId) || [];
    list.push(page);
    byMuni.set(page.muniId, list);
  }

  for (const [muniId, list] of byMuni) {
    const shaSeen = new Map();
    const urlSeen = new Map();
    for (const page of list) {
      if (page.sha256) {
        const prev = shaSeen.get(page.sha256);
        if (prev) {
          failures.push(`${muniId}: 同じ sha256 が ${prev} と ${page.file} にある`);
        } else {
          shaSeen.set(page.sha256, page.file);
        }
      }
      if (page.sourceUrl) {
        const prev = urlSeen.get(page.sourceUrl);
        if (prev) {
          failures.push(`${muniId}: 同じ sourceUrl が ${prev} と ${page.file} にある`);
        } else {
          urlSeen.set(page.sourceUrl, page.file);
        }
      }
    }
  }

  return failures;
}

async function readExtract(root, muniId) {
  const dir = path.join(root, EXTRACT_ROOT, muniId);
  try {
    const meta = JSON.parse(await readFile(path.join(dir, 'meta.json'), 'utf8'));
    const text = await readFile(path.join(dir, 'text.txt'), 'utf8');
    return { meta, text };
  } catch {
    return null;
  }
}

export async function checkExtracts(root, pages) {
  const failures = [];
  const warnings = [];
  const bySha = new Map();
  for (const page of pages) {
    if (page.sha256) bySha.set(`${page.muniId}:${page.sha256}`, page);
  }

  const munis = [...new Set(pages.map((p) => p.muniId))];
  let sawExtract = false;
  for (const muniId of munis) {
    const extract = await readExtract(root, muniId);
    if (!extract) continue;
    sawExtract = true;
    const sha = extract.meta?.sha256 || '';
    const page = sha ? bySha.get(`${muniId}:${sha}`) : null;
    if (!page) {
      warnings.push(`${muniId}: 抽出 PDF と同じ sha の号ページがない`);
      continue;
    }
    const coverYm = monthFromCover(extract.text);
    const urlYm = monthFromUrl(extract.meta?.url || page.sourceUrl);
    if (coverYm && coverYm !== page.yearMonth) {
      failures.push(
        `${page.rel}: 抽出表紙の月 ${coverYm} が yearMonth ${page.yearMonth} と違う`,
      );
    }
    if (urlYm && coverYm && urlYm !== coverYm) {
      failures.push(
        `${muniId}: 抽出 URL の月 ${urlYm} が表紙の月 ${coverYm} と違う`,
      );
    }
    if (!coverYm && !urlYm) {
      warnings.push(`${muniId}: 抽出から号の月を確定できない (${page.file})`);
    }
  }

  return { failures, warnings, sawExtract };
}

function labelForPdf(htmlBundle, pdfUrl) {
  for (const html of htmlBundle) {
    if (!html) continue;
    const months = html.byHref.get(pdfUrl) || [];
    const ym = newestYm(months);
    if (ym) return ym;
  }
  return '';
}

async function collectListingMonths(source, defaults, resolved, nowYm) {
  const listingUrl = resolved.listingUrl || source.listingUrl;
  let listingHtml = resolved.listingHtml;
  let listingFinal = listingUrl;
  if (!listingHtml) {
    const page = await fetchText(listingUrl, {
      userAgent: defaults.userAgent,
      timeoutMs: defaults.timeoutMs || 45000,
    });
    listingHtml = page.text;
    listingFinal = page.url;
  }

  const pages = [{ url: listingFinal, html: listingHtml, parsed: monthsFromHtml(listingHtml, listingFinal, nowYm) }];

  if (resolved.issueUrl) {
    let issueHtml = resolved.issueHtml;
    let issueFinal = resolved.issueUrl;
    if (!issueHtml) {
      await sleep(POLITE_DELAY_MS);
      const issue = await fetchText(resolved.issueUrl, {
        userAgent: defaults.userAgent,
        timeoutMs: defaults.timeoutMs || 45000,
      });
      issueHtml = issue.text;
      issueFinal = issue.url;
    }
    pages.push({ url: issueFinal, html: issueHtml, parsed: monthsFromHtml(issueHtml, issueFinal, nowYm) });
  }

  const pdfYmGuess =
    monthFromUrl(resolved.pdfUrl) ||
    labelForPdf(
      pages.map((p) => p.parsed),
      resolved.pdfUrl,
    ) ||
    newestYm(pages.flatMap((p) => monthsFromLabel(p.parsed.title, p.parsed.context)));

  const pdfYear = Number((pdfYmGuess || nowYm).slice(0, 4));
  const follow = [];
  for (const page of pages) {
    follow.push(...newerYearLinks(page.html, page.url, pdfYear));
  }
  const followed = new Set(pages.map((p) => p.url));
  for (const link of follow.slice(0, 2)) {
    if (followed.has(link.href)) continue;
    await sleep(POLITE_DELAY_MS);
    try {
      const next = await fetchText(link.href, {
        userAgent: defaults.userAgent,
        timeoutMs: defaults.timeoutMs || 45000,
      });
      followed.add(next.url);
      pages.push({ url: next.url, html: next.text, parsed: monthsFromHtml(next.text, next.url, nowYm) });
    } catch (err) {
      pages.push({
        url: link.href,
        html: '',
        parsed: { title: '', months: [], byHref: new Map(), context: pageYearContext('', nowYm) },
        error: err.message || String(err),
      });
    }
  }

  return {
    pages,
    newest: listingNewestYm(pages),
    pdfYmGuess,
    followErrors: pages.filter((p) => p.error).map((p) => `${p.url}: ${p.error}`),
  };
}

/** Prefer months that appear on real issue links; fall back to headings when a page has no month links. */
export function listingNewestYm(pages) {
  const linked = [];
  const titles = [];
  for (const page of pages) {
    const parsed = page?.parsed || {};
    for (const months of parsed.byHref?.values?.() || []) linked.push(...months);
    titles.push(...monthsFromLabel(parsed.title || '', parsed.context || {}));
  }
  const fromLinksOrTitles = newestYm([...linked, ...titles]);
  if (fromLinksOrTitles) return fromLinksOrTitles;
  return newestYm(pages.flatMap((p) => p.parsed?.months || []));
}

export async function checkLiveSource(source, defaults, { resolved, nowYm, root, pages }) {
  const failures = [];
  const warnings = [];
  const picked = resolved || (await resolvePdfUrl(source, defaults));
  if (picked.skipped) {
    return { failures, warnings, skipped: true };
  }

  const listing = await collectListingMonths(source, defaults, picked, nowYm);
  for (const err of listing.followErrors) {
    warnings.push(`${source.id}: 新しい年の一覧を開けない (${err})`);
  }

  let pdfYm =
    monthFromUrl(picked.pdfUrl) ||
    labelForPdf(
      listing.pages.map((p) => p.parsed),
      picked.pdfUrl,
    );

  if (!pdfYm && picked.issueUrl) {
    const issue = listing.pages.find((p) => p.url === picked.issueUrl) || listing.pages[1];
    const titleMonths = monthsFromLabel(issue?.parsed.title || '', issue?.parsed.context || {});
    if (titleMonths.length === 1) pdfYm = titleMonths[0];
  }

  if (!pdfYm && root) {
    const extract = await readExtract(root, source.id);
    // Use the cover only when the local extract is the PDF just resolved.
    if (extract && (!extract.meta?.url || extract.meta.url === picked.pdfUrl)) {
      pdfYm = monthFromCover(extract.text) || pdfYm;
    }
  }

  if (!pdfYm && pages) {
    const pageForUrl = pages.find((p) => p.muniId === source.id && p.sourceUrl === picked.pdfUrl);
    if (pageForUrl?.yearMonth) pdfYm = pageForUrl.yearMonth;
  }

  if (listing.newest && pdfYm && listing.newest > pdfYm) {
    failures.push(
      `${source.id}: 公式一覧の最新は ${listing.newest} だが、取得した PDF は ${pdfYm} (${picked.pdfUrl})`,
    );
  } else if (listing.newest && !pdfYm) {
    warnings.push(`${source.id}: 取得 PDF の月が確定できず、一覧最新 ${listing.newest} と比較できない`);
  } else if (!listing.newest && !pdfYm) {
    warnings.push(`${source.id}: 一覧にも PDF にも号の月が見えない`);
  }

  const listingTitle = listing.pages[0]?.parsed.title || htmlTitle(listing.pages[0]?.html || '');
  const titleMonths = monthsFromLabel(listingTitle, listing.pages[0]?.parsed.context || {});
  const listingLooksLikeIssuePage = titleMonths.length === 1 && listing.pages[0]?.parsed.months.length <= 2;
  if (listingLooksLikeIssuePage && pdfYm && titleMonths[0] === pdfYm) {
    const behind = monthsBetween(pdfYm, nowYm);
    if (behind != null && behind >= 2) {
      failures.push(
        `${source.id}: 一覧が ${pdfYm} の号ページのまま止まっている（今月は ${nowYm}）`,
      );
    }
  }

  if (pages && pdfYm) {
    const newestPage = pages
      .filter((p) => p.muniId === source.id)
      .map((p) => p.yearMonth)
      .sort()
      .at(-1);
    const pageForPdf = pages.find((p) => p.muniId === source.id && p.sourceUrl === picked.pdfUrl);
    if (pageForPdf && pageForPdf.yearMonth !== pdfYm) {
      failures.push(
        `${pageForPdf.rel}: 取得 PDF の月 ${pdfYm} がページ yearMonth ${pageForPdf.yearMonth} と違う`,
      );
    }
    if (newestPage && newestPage > pdfYm) {
      warnings.push(
        `${source.id}: 手元の最新ページは ${newestPage} だが、今の取得結果は ${pdfYm}`,
      );
    }
  }

  return {
    failures,
    warnings,
    pdfUrl: picked.pdfUrl,
    pdfYm: pdfYm || '',
    listingNewest: listing.newest || '',
  };
}

export async function runLiveIssueCheck({ sources, defaults, root, only, resolvedById, pages }) {
  const nowYm = currentYearMonthJst();
  const selected = sources.filter((s) => {
    if (only && !only.has(s.id)) return false;
    if (s.status === 'incomplete') return false;
    return (s.fetch?.strategy || 'skip') !== 'skip';
  });

  const failures = [];
  const warnings = [];
  const rows = [];

  for (let i = 0; i < selected.length; i++) {
    const source = selected[i];
    if (i > 0) await sleep(POLITE_DELAY_MS);
    try {
      const resolved = resolvedById?.get(source.id);
      const row = await checkLiveSource(source, defaults, {
        resolved,
        nowYm,
        root,
        pages,
      });
      rows.push({ id: source.id, ...row });
      failures.push(...row.failures);
      warnings.push(...row.warnings);
      const mark = row.failures.length ? 'FAIL' : 'OK';
      console.log(
        `${mark}  ${source.id}  pick=${row.pdfYm || '?'}  listing=${row.listingNewest || '?'}  ${row.pdfUrl || ''}`,
      );
    } catch (err) {
      const msg = `${source.id}: 一覧確認に失敗 (${err.message || err})`;
      failures.push(msg);
      console.error(`FAIL  ${msg}`);
    }
  }

  return { failures, warnings, rows, nowYm };
}

export async function loadLocalManifestUrls(root) {
  try {
    const { doc } = await loadManifest(root);
    return doc.sources || {};
  } catch {
    return {};
  }
}
