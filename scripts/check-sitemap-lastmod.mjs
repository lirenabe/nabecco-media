#!/usr/bin/env node
/**
 * Smoke checks for sitemap lastmod map from content files.
 */
import { buildSitemapLastmodMap } from './lib/sitemap-lastmod.mjs';

function assert(cond, msg) {
  if (!cond) {
    console.error(`check:sitemap-lastmod: ${msg}`);
    process.exit(1);
  }
}

const map = buildSitemapLastmodMap();
assert(map.has('https://nabecco.media/'), 'missing /');
assert(map.has('https://nabecco.media/kouhou/'), 'missing /kouhou/');
assert(
  map.has('https://nabecco.media/kouhou/city-akita/2026-11/'),
  'missing city-akita 2026-11',
);
const muniTop = 'https://nabecco.media/kouhou/city-akita/';
const newestIssue = [...map.keys()]
  .filter((url) => url.startsWith(muniTop) && /^\d{4}-\d{2}\/$/.test(url.slice(muniTop.length)))
  .sort()
  .at(-1);
assert(
  map.get(muniTop) === map.get(newestIssue),
  `muni top lastmod should match its newest issue (${newestIssue})`,
);

const rootDay = map.get('https://nabecco.media/');
assert(/^\d{4}-\d{2}-\d{2}$/.test(rootDay ?? ''), `bad / lastmod: ${rootDay}`);

console.log(`check:sitemap-lastmod: ok (${map.size} urls)`);
