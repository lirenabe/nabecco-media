/**
 * Issue-month signals for 広報 pages, PDF URLs, listing labels, and extract covers.
 * Intentionally stricter than generate-kouhou-pages detectYearMonth:
 * no fetch-date fallback, and cover reading stays on the masthead.
 */

const EN_MONTH = {
  january: 1,
  jan: 1,
  february: 2,
  feb: 2,
  march: 3,
  mar: 3,
  april: 4,
  apr: 4,
  may: 5,
  june: 6,
  jun: 6,
  july: 7,
  jul: 7,
  august: 8,
  aug: 8,
  september: 9,
  sep: 9,
  sept: 9,
  october: 10,
  oct: 10,
  november: 11,
  nov: 11,
  december: 12,
  dec: 12,
};

export function zenkakuDigitsToAscii(s) {
  return String(s)
    .replace(/[０-９]/g, (c) => String('０１２３４５６７８９'.indexOf(c)))
    .replace(/[．]/g, '.');
}

export function ym(year, month) {
  const y = Number(year);
  const m = Number(month);
  if (!Number.isInteger(y) || !Number.isInteger(m)) return '';
  if (y < 2000 || y > 2100 || m < 1 || m > 12) return '';
  return `${y}-${String(m).padStart(2, '0')}`;
}

export function reiwaYear(n) {
  const reiwa = Number(n);
  if (!Number.isInteger(reiwa) || reiwa < 1 || reiwa > 30) return 0;
  return 2018 + reiwa;
}

export function newestYm(list) {
  const months = [...new Set((list || []).filter(Boolean))].sort();
  return months.at(-1) || '';
}

export function monthsBetween(fromYm, toYm) {
  if (!/^\d{4}-\d{2}$/.test(fromYm) || !/^\d{4}-\d{2}$/.test(toYm)) return null;
  const [fy, fm] = fromYm.split('-').map(Number);
  const [ty, tm] = toYm.split('-').map(Number);
  return (ty - fy) * 12 + (tm - fm);
}

export function currentYearMonthJst(now = new Date()) {
  const day = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Tokyo',
    year: 'numeric',
    month: '2-digit',
  }).format(now);
  return day.slice(0, 7);
}

function decodeUrl(url) {
  try {
    return decodeURIComponent(String(url || ''));
  } catch {
    return String(url || '');
  }
}

/** Confident issue month from a PDF or page URL. Empty if the URL has no unambiguous month. */
export function monthFromUrl(url) {
  const raw = zenkakuDigitsToAscii(decodeUrl(url));
  const found = [];

  const push = (year, month) => {
    const value = ym(year, month);
    if (value) found.push(value);
  };

  for (const m of raw.matchAll(/令和\s*(\d{1,2})\s*年\s*(\d{1,2})\s*月号/g)) {
    push(reiwaYear(m[1]), m[2]);
  }
  for (const m of raw.matchAll(/(20\d{2})\s*年\s*(\d{1,2})\s*月号/g)) {
    push(m[1], m[2]);
  }
  for (const m of raw.matchAll(/\/(20\d{2})\/(0?[1-9]|1[0-2])\//g)) {
    push(m[1], m[2]);
  }
  for (const m of raw.matchAll(/\/uploads\/(20\d{2})\/(0[1-9]|1[0-2])\//g)) {
    push(m[1], m[2]);
  }

  const file = raw.split('/').pop() || '';
  const fileBase = file.replace(/\?.*$/, '');

  let m = fileBase.match(/(20\d{2})(0[1-9]|1[0-2])(?:\d{2})?(?!\d)/);
  if (m) push(m[1], m[2]);
  m = fileBase.match(/(20\d{2})[-_.](0?[1-9]|1[0-2])(?!\d)/);
  if (m) push(m[1], m[2]);
  m = fileBase.match(/kouhou[_-]?R(\d{1,2})-(\d{1,2})/i);
  if (m) push(reiwaYear(m[1]), m[2]);
  m = fileBase.match(/(?:^|[^A-Za-z])r(\d)(0[1-9]|1[0-2])(?:\.pdf)?$/i);
  if (m) push(reiwaYear(m[1]), m[2]);
  // 大潟村の 2701.pdf だけ。添付番号の 2809.pdf を年月と読まない。
  m = fileBase.match(/^(\d{2})(0[1-9]|1[0-2])\.pdf$/i);
  if (m && /vill\.ogata\.akita\.jp/i.test(raw)) push(2000 + Number(m[1]), m[2]);

  return newestYm(found);
}

function inferYearForMonth(month, context) {
  const mo = Number(month);
  if (context.fiscalStartYear) {
    return mo >= 4 ? context.fiscalStartYear : context.fiscalStartYear + 1;
  }
  if (context.calendarYear) return context.calendarYear;

  const now = context.nowYm || currentYearMonthJst();
  const [ny, nm] = now.split('-').map(Number);
  // 1月号だけ、12月中に翌年号として出ることがある。2月号を翌年と読むと過去一覧が最新扱いになる。
  if (nm === 12 && mo === 1) return ny + 1;
  if (nm <= 2 && mo >= 11) return ny - 1;
  if (mo > nm) return ny - 1;
  return ny;
}

export function pageYearContext(title, nowYm = currentYearMonthJst()) {
  const text = zenkakuDigitsToAscii(title || '');
  const fiscal = text.match(/令和\s*(\d{1,2})\s*年度/);
  if (fiscal) return { fiscalStartYear: reiwaYear(fiscal[1]), nowYm };
  const reiwa = text.match(/令和\s*(\d{1,2})\s*年/);
  if (reiwa) return { calendarYear: reiwaYear(reiwa[1]), nowYm };
  const western = text.match(/(20\d{2})\s*年/);
  if (western) return { calendarYear: Number(western[1]), nowYm };
  return { nowYm };
}

/** Issue months named in a label, title, or short listing text. */
export function monthsFromLabel(label, context = {}) {
  const text = zenkakuDigitsToAscii(label || '');
  // 「令和8年4月号～令和9年3月号」はバックナンバー範囲で、最新号ではない。
  if (/[〜～]/.test(text) && /月号/.test(text)) return [];
  const found = [];
  const push = (year, month) => {
    const value = ym(year, month);
    if (value) found.push(value);
  };

  for (const m of text.matchAll(/令和\s*(\d{1,2})\s*年\s*(\d{1,2})\s*月(?:\s*\d{1,2}\s*日)?\s*号/g)) {
    push(reiwaYear(m[1]), m[2]);
  }
  for (const m of text.matchAll(/(20\d{2})\s*年\s*(\d{1,2})\s*月(?:\s*\d{1,2}\s*日)?\s*号/g)) {
    push(m[1], m[2]);
  }
  for (const m of text.matchAll(
    /\b(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s*(20\d{2})\b/gi,
  )) {
    push(m[2], EN_MONTH[m[1].toLowerCase()]);
  }
  for (const m of text.matchAll(/\b(20\d{2})\.(0?[1-9]|1[0-2])\b/g)) {
    push(m[1], m[2]);
  }
  for (const m of text.matchAll(/\b(20\d{2})\.(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b/gi)) {
    push(m[1], EN_MONTH[m[2].toLowerCase()]);
  }

  if (!found.length) {
    for (const m of text.matchAll(/(?:^|[^\d年・･])(\d{1,2})\s*月号/g)) {
      push(inferYearForMonth(m[1], context), m[1]);
    }
  }
  return [...new Set(found)];
}

export function htmlTitle(html) {
  const m = String(html || '').match(/<title[^>]*>([\s\S]*?)<\/title>/i);
  if (!m) return '';
  return zenkakuDigitsToAscii(m[1].replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim());
}

function stripTags(html) {
  return String(html || '')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function attr(tag, name) {
  const m = String(tag || '').match(new RegExp(`${name}\\s*=\\s*["']([^"']+)["']`, 'i'));
  return m ? m[1] : '';
}

/**
 * Issue labels visible on a listing or issue page:
 * anchor text, image alt/title inside the anchor, and PDF href months.
 */
export function labelsFromHtml(html, baseUrl) {
  const labels = [];
  const re = /<a\s[^>]*href\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi;
  let m;
  while ((m = re.exec(html))) {
    let href = m[1];
    try {
      const raw = String(m[1] || '').trim();
      href = new URL(/^www\./i.test(raw) ? `https://${raw}` : raw, baseUrl).href;
    } catch {
      // keep raw href
    }
    const inner = m[2] || '';
    const text = stripTags(inner);
    const alts = [];
    for (const img of inner.matchAll(/<img\b[^>]*>/gi)) {
      const alt = attr(img[0], 'alt') || attr(img[0], 'title');
      if (alt) alts.push(alt);
    }
    labels.push({ href, text: [text, ...alts].filter(Boolean).join(' ') });
  }
  return labels;
}

export function monthsFromHtml(html, baseUrl, nowYm = currentYearMonthJst()) {
  const title = htmlTitle(html);
  const context = pageYearContext(title, nowYm);
  const months = [...monthsFromLabel(title, context)];
  const byHref = new Map();
  const anchorTexts = new Set();

  for (const label of labelsFromHtml(html, baseUrl)) {
    if (label.text) anchorTexts.add(zenkakuDigitsToAscii(label.text).replace(/\s+/g, ' ').trim());
  }

  // リンク文字に月がなく、見出しだけが号を示すページ（三種町の最新号など）。
  // 一覧リンクの「1月号」は URL 側の年月を使うので、ここでは拾い直さない。
  const visible = String(html || '')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, '\n');
  for (const rawLine of visible.split('\n')) {
    const line = zenkakuDigitsToAscii(rawLine).replace(/\s+/g, ' ').trim();
    if (anchorTexts.has(line)) continue;
    if (line.length <= 40 && /月号/.test(line)) months.push(...monthsFromLabel(line, context));
  }

  for (const label of labelsFromHtml(html, baseUrl)) {
    const fromHref = monthFromUrl(label.href);
    // URL に年月があるときは、年なしの「1月号」を翌年と推定しない。
    const fromText = fromHref ? [] : monthsFromLabel(label.text, context);
    const found = [...fromText, fromHref].filter(Boolean);
    months.push(...found);
    if (found.length) {
      const prev = byHref.get(label.href) || [];
      byHref.set(label.href, [...prev, ...found]);
    }
  }
  return { title, months: [...new Set(months)], byHref, context };
}

export function newerYearLinks(html, baseUrl, year) {
  const links = [];
  const seen = new Set();
  for (const label of labelsFromHtml(html, baseUrl)) {
    const text = zenkakuDigitsToAscii(label.text);
    const href = label.href;
    const years = [];
    for (const m of text.matchAll(/(20\d{2})\s*年/g)) years.push(Number(m[1]));
    for (const m of text.matchAll(/令和\s*(\d{1,2})\s*年/g)) years.push(reiwaYear(m[1]));
    const newer = years.filter((y) => y > year);
    if (!newer.length) continue;
    const kouhouish = /koho|kouhou|広報|バックナンバー|年度/i.test(`${text} ${href}`);
    if (!kouhouish) continue;
    if (seen.has(href)) continue;
    seen.add(href);
    links.push({ href, text, year: Math.max(...newer) });
  }
  return links;
}

function firstPageLines(text) {
  const raw = String(text || '');
  const page2 = raw.search(/\n---\s*page\s*2\s*---/i);
  const head = page2 >= 0 ? raw.slice(0, page2) : raw.slice(0, 1800);
  return zenkakuDigitsToAscii(head)
    .split(/\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 40);
}

function mastheadMonth(lines) {
  const window = lines.slice(0, 24);
  let year = 0;
  let month = 0;
  for (const line of window) {
    const compact = line.replace(/\s+/g, '');
    const yearOnly = compact.match(/^(20\d{2})(?:\1)?$/);
    if (yearOnly) year = Number(yearOnly[1]);
    // OCR が「10月」を「1010月月」にする場合だけ。 「11月14日」は月の繰り返しではない。
    const doubled = compact.match(/^(\d{2})\1月/);
    if (doubled) month = Number(doubled[1]);
    const monthLine = compact.match(/^(\d{1,2})月?$/);
    if (monthLine && Number(monthLine[1]) >= 1 && Number(monthLine[1]) <= 12) {
      month = Number(monthLine[1]);
    }
  }
  if (year && month) return ym(year, month);

  const joined = window.join('\n');
  const reiwaMonth = joined.match(/令和\s*(\d{1,2})\s*年[\s\S]{0,40}?(\d{1,2})\s*月号/);
  if (reiwaMonth) return ym(reiwaYear(reiwaMonth[1]), reiwaMonth[2]);
  const bareMonth = joined.match(/(?:^|\n)(\d{1,2})\s*月(?:\n|$)/);
  const reiwaYearOnly = joined.match(/令和\s*(\d{1,2})\s*年/);
  if (bareMonth && reiwaYearOnly) return ym(reiwaYear(reiwaYearOnly[1]), bareMonth[1]);
  return '';
}

/**
 * Confident cover month from extract text.
 * Returns '' when the masthead is unreadable or contradictory.
 * Does not fall back to the fetch date.
 */
export function monthFromCover(text) {
  const lines = firstPageLines(text);
  const head = lines.join('\n');
  const explicit = monthsFromLabel(head, {});
  const uniqueExplicit = [...new Set(explicit)];
  if (uniqueExplicit.length === 1) return uniqueExplicit[0];

  const masthead = mastheadMonth(lines);
  if (uniqueExplicit.length > 1) {
    if (masthead && uniqueExplicit.includes(masthead)) return masthead;
    return '';
  }
  if (masthead) return masthead;

  const english = head.match(
    /\b(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[._\s-]*(20\d{2})\b/i,
  );
  if (english) return ym(english[2], EN_MONTH[english[1].toLowerCase()]);
  const yearEnglish = head.match(
    /(20\d{2})[\s\S]{0,12}?\b(January|February|March|April|May|June|July|August|September|October|November|December)\b/i,
  );
  if (yearEnglish) return ym(yearEnglish[1], EN_MONTH[yearEnglish[2].toLowerCase()]);
  return '';
}

export function titleYearMonth(title) {
  const months = monthsFromLabel(title, {});
  return months.length === 1 ? months[0] : newestYm(months);
}
