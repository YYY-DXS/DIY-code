import test from "node:test";
import assert from "node:assert/strict";
import {
  enrichReportMedia,
  extractWebPageContent,
  isSafeMediaFilename
} from "../src/content.mjs";
import { stripHtml } from "../src/collectors.mjs";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

test("web page extraction captures metadata, paragraphs and a hero image", () => {
  const html = `
    <html>
      <head>
        <title>Fallback title</title>
        <meta property="og:title" content="A useful technology story" />
        <meta name="description" content="A concise page description." />
        <meta property="og:image" content="/images/hero.jpg" />
      </head>
      <body>
        <nav><p>Navigation text that should not be included in the article body.</p></nav>
        <article>
          <p>This is the first substantial paragraph from the web page and it contains useful context for the reader.</p>
          <p>This is the second substantial paragraph with more details about the project and its hardware.</p>
          <p>Short.</p>
        </article>
      </body>
    </html>`;
  const result = extractWebPageContent(html, "https://example.com/story");
  assert.equal(result.title, "A useful technology story");
  assert.equal(result.description, "A concise page description.");
  assert.equal(result.image, "https://example.com/images/hero.jpg");
  assert.match(result.content, /first substantial paragraph/);
  assert.match(result.content, /second substantial paragraph/);
  assert.doesNotMatch(result.content, /Navigation text/);
  assert.doesNotMatch(result.content, /Short/);
});

test("media route accepts only generated cache filenames", () => {
  assert.equal(isSafeMediaFilename("0123456789abcdef01234567.jpg"), true);
  assert.equal(isSafeMediaFilename("../secret.jpg"), false);
  assert.equal(isSafeMediaFilename("0123456789abcdef01234567.exe"), false);
});

test("cached page content remains readable when the external site is unavailable", async () => {
  const cacheDir = await mkdtemp(path.join(os.tmpdir(), "tech-pulse-content-"));
  const originalFetch = globalThis.fetch;
  const item = {
    id: "rss-cache-test",
    kind: "rss",
    source: "Example",
    title: "Offline cache test",
    url: "https://example.com/cache-test",
    summary: "Short source summary.",
    publishedAt: "2026-10-31T00:00:00.000Z",
    tags: [],
    thumbnail: ""
  };
  const report = { news: [item], diy: [] };
  try {
    globalThis.fetch = async () =>
      new Response(
        `<html><head><meta property="og:description" content="Cached description"></head>
          <body><article><p>This cached paragraph is long enough to survive extraction and be readable while offline for the reader.</p></article></body></html>`,
        { headers: { "Content-Type": "text/html; charset=utf-8" } }
      );
    await enrichReportMedia(report, cacheDir);

    globalThis.fetch = async () => {
      throw new Error("network unavailable");
    };
    const offline = await enrichReportMedia(report, cacheDir);
    assert.match(offline.news[0].content, /cached paragraph/);
    assert.equal(offline.news[0].pageDescription, "Cached description");
    assert.equal(offline.news[0].mediaOffline, true);
  } finally {
    globalThis.fetch = originalFetch;
    const expectedPrefix = path.join(os.tmpdir(), "tech-pulse-content-");
    assert.ok(cacheDir.startsWith(expectedPrefix));
    await rm(cacheDir, { recursive: true, force: true });
  }
});

test("HTML sanitizer removes script/style blocks without regex tag filtering", () => {
  assert.equal(
    stripHtml(
      '<p>keep</p><script type="text/javascript">alert(1)</script><style>p{}</style><SCRIPT >bad</SCRIPT >'
    ),
    "keep"
  );
  assert.equal(stripHtml("<p>before</p><script>unclosed <p>hidden</p>"), "before");
  assert.equal(stripHtml("<p>2 &lt; 3 and 4 &gt; 1</p>"), "2 < 3 and 4 > 1");
});

test("JSON-LD article body and author win over teaser paragraphs", () => {
  const html = `
    <html><head>
      <meta property="og:title" content="Teaser title" />
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": "Sakana AI builds a domestic foundation model",
        "description": "A concise JSON-LD description.",
        "author": { "@type": "Person", "name": "David Ha" },
        "datePublished": "2026-11-20T08:00:00Z",
        "publisher": { "@type": "Organization", "name": "TechCrunch" },
        "articleBody": "Sakana AI, a Japanese AI startup, last month revealed plans to develop its own foundation model and drew attention for its impact on Japan's security sectors.\\n\\nThe company's co-founder said the upcoming model is part of a broader goal of supporting Japan's industrial and manufacturing sectors using AI, and stressed the need for domestic AI alternatives."
      }
      </script>
    </head><body>
      <div class="article-content">
        <p>Only a short teaser paragraph is visible without JavaScript and it is not the full story.</p>
      </div>
    </body></html>`;
  const result = extractWebPageContent(html, "https://techcrunch.com/story");
  assert.equal(result.title, "Sakana AI builds a domestic foundation model");
  assert.equal(result.author, "David Ha");
  assert.equal(result.siteName, "TechCrunch");
  assert.equal(result.publishedAt, "2026-11-20T08:00:00.000Z");
  assert.match(result.content, /foundation model/);
  assert.match(result.content, /industrial and manufacturing/);
  assert.doesNotMatch(result.content, /short teaser/);
});

test("div and br based articles are extracted even without paragraph tags", () => {
  const html = `
    <html><head><title>Div based story</title>
      <meta name="author" content="someone@example.com (Real Reporter)" />
    </head><body>
      <div class="article-body">
        <div>This article body is written with divs and line breaks instead of paragraph tags, which older extractors used to miss completely.</div>
        <br />
        <div>Here is the second block of the same article with more context about the project and the people behind it.</div>
        <div class="share-row">Share this article on social media</div>
      </div>
    </body></html>`;
  const result = extractWebPageContent(html, "https://example.com/div-story");
  assert.equal(result.title, "Div based story");
  assert.equal(result.author, "Real Reporter");
  assert.match(result.content, /written with divs/);
  assert.match(result.content, /second block/);
  assert.doesNotMatch(result.content, /Share this article/);
});
