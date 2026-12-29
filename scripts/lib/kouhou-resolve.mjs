/**
 * Resolve the latest 広報 PDF URL from sources/municipalities.yaml rules.
 * Shared by fetch and the issue check so both use the same pick.
 */
import { extractAnchors, fetchText, pickHref, sleep } from './http.mjs';

export const POLITE_DELAY_MS = 800;

export async function resolvePdfUrl(source, defaults) {
  const f = source.fetch || {};
  const strategy = f.strategy || 'skip';
  const ua = defaults.userAgent;
  const timeoutMs = defaults.timeoutMs || 45000;

  if (strategy === 'skip') {
    return { skipped: true, reason: source.status === 'incomplete' ? 'incomplete' : 'strategy=skip' };
  }

  if (strategy === 'listing-pdf') {
    const page = await fetchText(source.listingUrl, { userAgent: ua, timeoutMs });
    const anchors = extractAnchors(page.text, page.url);
    const pdf = pickHref(anchors, {
      pattern: f.pdfHrefPattern || '\\.pdf($|\\?)',
      preferPattern: f.preferHrefPattern,
      preferTextPattern: f.preferTextPattern,
      excludePattern: f.excludeHrefPattern,
      excludeTextPattern: f.excludeTextPattern,
      textPattern: f.pdfTextPattern,
      pick: f.pick || 'first',
    });
    if (!pdf) throw new Error('no PDF link on listing page');
    return { pdfUrl: pdf, listingUrl: page.url, listingHtml: page.text };
  }

  if (strategy === 'issue-then-pdf') {
    const listing = await fetchText(source.listingUrl, { userAgent: ua, timeoutMs });
    const listingAnchors = extractAnchors(listing.text, listing.url);
    const issueUrl = pickHref(listingAnchors, {
      pattern: f.issueHrefPattern,
      textPattern: f.issueTextPattern,
      preferPattern: f.preferIssueHrefPattern,
      preferTextPattern: f.preferIssueTextPattern,
      excludePattern: f.excludeIssueHrefPattern,
      excludeTextPattern: f.excludeIssueTextPattern,
      pick: f.pick || 'first',
    });
    if (!issueUrl) throw new Error('no issue page link on listing');
    await sleep(POLITE_DELAY_MS);
    const issue = await fetchText(issueUrl, { userAgent: ua, timeoutMs });
    const issueAnchors = extractAnchors(issue.text, issue.url);
    const pdf = pickHref(issueAnchors, {
      pattern: f.pdfHrefPattern || '\\.pdf($|\\?)',
      preferPattern: f.preferHrefPattern,
      preferTextPattern: f.preferTextPattern,
      excludePattern: f.excludeHrefPattern,
      excludeTextPattern: f.excludeTextPattern,
      textPattern: f.pdfTextPattern,
      pick: f.pdfPick || 'first',
    });
    if (!pdf) throw new Error(`no PDF on issue page ${issueUrl}`);
    return {
      pdfUrl: pdf,
      listingUrl: listing.url,
      listingHtml: listing.text,
      issueUrl: issue.url,
      issueHtml: issue.text,
    };
  }

  throw new Error(`unknown strategy: ${strategy}`);
}
