import { createHash } from "node:crypto";
import { mkdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { decodeEntities, parseTag, stripElementBlocks, stripHtml } from "./collectors.mjs";

const PAGE_LIMIT = 1_800_000;
const IMAGE_LIMIT = 6_000_000;
const CONTENT_LIMIT = 8_000;
const USER_AGENT =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
  "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 TechPulse/1.2";

const NOISE_BLOCKS = [
  "script",
  "style",
  "nav",
  "footer",
  "header",
  "aside",
  "form",
  "noscript",
  "svg",
  "iframe",
  "button",
  "template",
  "select"
];

// 常见正文容器的 class / id 关键字：绝大多数新闻站至少命中一个。
const CONTENT_HINT_RE =
  /(article[-_]?(body|content|text)|post[-_]?(body|content)|entry[-_]?content|story[-_]?(body|content)|content[-_]?body|news[-_]?content|detail[-_]?content|rich[-_]?(text|content)|prose|markdown[-_]?body|article__|post__|content__|td-post-content|single-content|artical[-_]?content|main[-_]?content)/i;

// 页脚/订阅/分享之类的模板文字，不属于正文。
const BOILERPLATE_RE =
  /(cookie|privacy policy|subscribe|newsletter|all rights reserved|terms of (use|service)|sign in|log in|create account|share this|follow us|advertisement|sponsored|related articles?|recommended for you|read more|back to top|点击订阅|隐私政策|版权所有|广告|分享到|关注我们|扫码|登录|注册|相关阅读|推荐阅读|免责声明|未经授权|转载)/i;

export function extractWebPageContent(html, pageUrl) {
  const page = String(html ?? "");
  const jsonLd = findArticleJsonLd(page);

  const title = stripHtml(
    jsonLd.headline ||
      metaContent(page, ["og:title", "twitter:title"]) ||
      page.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i)?.[1] ||
      page.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i)?.[1] ||
      ""
  ).slice(0, 300);

  const description = (
    metaContent(page, ["og:description", "twitter:description", "description"]) ||
    jsonLd.description ||
    ""
  ).slice(0, 600);

  const author = normalizeAuthor(
    jsonLd.author ||
      metaContent(page, ["author", "article:author", "og:article:author", "byl"])
  ).slice(0, 120);

  const siteName = stripHtml(
    jsonLd.siteName ||
      metaContent(page, ["og:site_name", "application-name", "twitter:site"])
  ).slice(0, 80);

  const publishedAt =
    jsonLd.datePublished ||
    metaContent(page, [
      "article:published_time",
      "og:article:published_time",
      "date",
      "pubdate",
      "publishdate"
    ]);
  const image = absoluteUrl(
    jsonLd.image ||
      metaContent(page, ["og:image", "og:image:url", "twitter:image", "twitter:image:src"]),
    pageUrl
  );

  const { text: content } = extractBestBody(page, jsonLd.articleBody);

  return {
    title,
    description,
    author,
    siteName,
    publishedAt: safeIsoDate(publishedAt),
    content,
    image,
    extraction: content.length > 1_500 ? "multi-chain" : "short"
  };
}

function jsonLdBlocks(html) {
  const blocks = [];
  for (const match of html.matchAll(
    /<script[^>]+type\s*=\s*["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi
  )) {
    const raw = decodeEntities(match[1]).trim();
    if (!raw) continue;
    try {
      blocks.push(JSON.parse(raw));
    } catch {
      // 有些站点会把多个 JSON 对象拼在一起，逐个尝试。
      for (const part of raw.split(/\}\s*\{/)) {
        try {
          blocks.push(JSON.parse(part.endsWith("}") ? part : `${part}}`));
        } catch {
          // ignore malformed JSON-LD
        }
      }
    }
  }
  return blocks;
}

function flattenJsonLd(value, output = []) {
  if (!value) return output;
  if (Array.isArray(value)) {
    for (const item of value) flattenJsonLd(item, output);
    return output;
  }
  if (typeof value === "object") {
    output.push(value);
    if (value["@graph"]) flattenJsonLd(value["@graph"], output);
  }
  return output;
}

function findArticleJsonLd(html) {
  const objects = jsonLdBlocks(html).flatMap((block) => flattenJsonLd(block));
  const article = objects.find((item) => {
    const type = String(item["@type"] ?? "").toLowerCase();
    return (
      /(article|newsarticle|blogposting|reportagenewsarticle|techarticle|analysisnewsarticle)/.test(
        type
      ) || typeof item.articleBody === "string"
    );
  });
  if (!article) return {};
  const publisher = article.publisher ?? findPublisher(objects);
  return {
    headline: stripHtml(article.headline || article.name || ""),
    description: stripHtml(article.description || ""),
    articleBody: typeof article.articleBody === "string" ? article.articleBody : "",
    author: authorFrom(article.author || article.creator),
    siteName: publisher?.name ? stripHtml(publisher.name) : "",
    datePublished: String(article.datePublished || article.dateModified || ""),
    image: imageFromJsonLd(article.image)
  };
}

function findPublisher(objects) {
  return objects.find((item) => {
    const type = String(item["@type"] ?? "").toLowerCase();
    return type === "organization" || type === "newsmediaorganization" || item.name;
  });
}

function imageFromJsonLd(value) {
  if (!value) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return imageFromJsonLd(value[0]);
  if (typeof value === "object") return String(value.url || value.contentUrl || "");
  return "";
}

function authorFrom(value) {
  if (!value) return "";
  if (typeof value === "string") return normalizeAuthor(value);
  if (Array.isArray(value)) {
    return value
      .map((item) => authorFrom(item))
      .filter(Boolean)
      .join(", ");
  }
  if (typeof value === "object") {
    return normalizeAuthor(value.name || value.alternateName || "");
  }
  return "";
}

function normalizeAuthor(value) {
  const text = stripHtml(String(value ?? ""))
    .replace(/^by\s+/i, "")
    .replace(/\s+/g, " ")
    .trim();
  // RSS 常见 "someone@example.com (Real Name)" 形式，取括号里的名字。
  const paren = text.match(/\(([^)]+)\)/);
  return (paren ? paren[1] : text).trim().slice(0, 120);
}

function attribute(tag, name) {
  const match = tag.match(new RegExp(`${name}\\s*=\\s*["']([^"']*)["']`, "i"));
  return match ? decodeEntities(match[1]) : "";
}

function metaContent(html, names) {
  const wanted = new Set(names.map((name) => name.toLowerCase()));
  for (const match of html.matchAll(/<meta\b[^>]*>/gi)) {
    const tag = match[0];
    const key = (attribute(tag, "property") || attribute(tag, "name")).toLowerCase();
    if (wanted.has(key)) {
      const content = attribute(tag, "content").trim();
      if (content) return content;
    }
  }
  return "";
}

function absoluteUrl(value, baseUrl) {
  if (!value) return "";
  try {
    const url = new URL(value, baseUrl);
    return ["http:", "https:"].includes(url.protocol) ? url.toString() : "";
  } catch {
    return "";
  }
}

function safeIsoDate(value) {
  if (!value) return "";
  const date = new Date(String(value).trim());
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

function cleanText(value) {
  return decodeEntities(String(value ?? ""))
    .replace(/\u00a0/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function looksLikeBody(text) {
  if (!text || text.length < 30 || text.length > 4_000) return false;
  if (BOILERPLATE_RE.test(text)) return false;
  const letters = (text.match(/[\p{L}\p{N}]/gu) || []).length;
  return letters / text.length >= 0.45;
}

function uniqueParagraphs(list) {
  const seen = new Set();
  const output = [];
  for (const text of list) {
    const key = text.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    output.push(text);
  }
  return output;
}

function paragraphsFrom(html) {
  const cleaned = stripElementBlocks(html, NOISE_BLOCKS);
  const paragraphs = [...cleaned.matchAll(/<p\b[^>]*>([\s\S]*?)<\/p>/gi)]
    .map((match) => cleanText(stripHtml(match[1])))
    .filter(looksLikeBody);
  return uniqueParagraphs(paragraphs);
}

/** 有些站点（尤其是中文门户和杂志排版）不用 <p>，而是 div + <br>。 */
function blocksFrom(html) {
  const cleaned = stripElementBlocks(html, NOISE_BLOCKS);
  const withBreaks = cleaned
    .replace(/<\/(p|div|li|h[1-6]|section|article|blockquote|tr|td)>/gi, "\n\n")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(span|a|strong|em|b|i)>/gi, "");
  return uniqueParagraphs(
    withBreaks
      .split(/\n{2,}/)
      .map((part) => cleanText(stripHtml(part)))
      .filter(looksLikeBody)
  );
}

function joinParagraphs(paragraphs) {
  const text = paragraphs.join("\n\n");
  return text.length > CONTENT_LIMIT ? `${text.slice(0, CONTENT_LIMIT).trimEnd()} …` : text;
}

/** 找到一个元素的完整内部 HTML（支持同名嵌套）。 */
function innerBlocks(html, matcher) {
  const blocks = [];
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf("<", i);
    if (lt === -1) break;
    const tag = parseTag(html, lt);
    if (!tag) {
      i = lt + 1;
      continue;
    }
    const raw = html.slice(lt, tag.end + 1);
    if (!tag.closing && !tag.selfClosing && matcher(tag.name, raw)) {
      let depth = 1;
      let j = tag.end + 1;
      let closed = false;
      while (j < html.length) {
        const next = html.indexOf("<", j);
        if (next === -1) break;
        const inner = parseTag(html, next);
        if (!inner) {
          j = next + 1;
          continue;
        }
        if (!inner.closing && !inner.selfClosing && inner.name === tag.name) {
          depth += 1;
        } else if (inner.closing && inner.name === tag.name) {
          depth -= 1;
          if (depth === 0) {
            blocks.push(html.slice(tag.end + 1, next));
            j = inner.end + 1;
            closed = true;
            break;
          }
        }
        j = inner.end + 1;
      }
      i = closed ? j : html.length;
      continue;
    }
    i = tag.end + 1;
  }
  return blocks;
}

function isContentContainer(name, rawTag) {
  if (name === "article" || name === "main") return true;
  if (!["div", "section", "td", "article", "main"].includes(name)) return false;
  const match = rawTag.match(/(?:class|id)\s*=\s*["']([^"']*)["']/i);
  return match ? CONTENT_HINT_RE.test(match[1]) : false;
}

function bodyCandidate(text, paragraphs, source) {
  return {
    text,
    paragraphs,
    source,
    score: Math.min(text.length, 18_000) + paragraphs.length * 40
  };
}

function bestTextFor(html) {
  const paragraphs = paragraphsFrom(html);
  const blocks = paragraphs.length >= 2 ? paragraphs : blocksFrom(html);
  return { text: joinParagraphs(blocks), paragraphs: blocks };
}

function extractBestBody(html, jsonLdBody) {
  const candidates = [];
  if (jsonLdBody && jsonLdBody.length >= 300) {
    const text = jsonLdBody
      .split(/\n+/)
      .map((line) => cleanText(line))
      .filter((line) => line.length >= 20)
      .join("\n\n");
    if (text.length >= 300) {
      candidates.push(bodyCandidate(text.slice(0, CONTENT_LIMIT), [text], "jsonld"));
    }
  }

  for (const container of innerBlocks(html, isContentContainer)) {
    const { text, paragraphs } = bestTextFor(container);
    if (text.length >= 200) candidates.push(bodyCandidate(text, paragraphs, "container"));
  }

  const whole = bestTextFor(html);
  if (whole.text) candidates.push(bodyCandidate(whole.text, whole.paragraphs, "document"));

  if (!candidates.length) return { text: "", source: "none" };
  candidates.sort((left, right) => right.score - left.score);
  return candidates[0];
}

function hash(value) {
  return createHash("sha1").update(value).digest("hex").slice(0, 24);
}

async function cachedPagePath(cacheDir, url) {
  return path.join(cacheDir, "pages", `${hash(url)}.json`);
}

async function readPageCache(cacheDir, url) {
  try {
    return JSON.parse(await readFile(await cachedPagePath(cacheDir, url), "utf8"));
  } catch {
    return null;
  }
}

async function writePageCache(cacheDir, url, value) {
  const target = await cachedPagePath(cacheDir, url);
  await mkdir(path.dirname(target), { recursive: true });
  const temporary = `${target}.${process.pid}.tmp`;
  await writeFile(temporary, JSON.stringify(value, null, 2), "utf8");
  await rename(temporary, target);
}

async function fetchPage(url) {
  const response = await fetch(url, {
    headers: {
      "User-Agent": USER_AGENT,
      Accept: "text/html,application/xhtml+xml;q=0.9,*/*;q=0.6",
      "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7"
    },
    redirect: "follow",
    signal: AbortSignal.timeout(12_000)
  });
  if (!response.ok) throw new Error(`网页返回 ${response.status}`);
  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("html") && !contentType.includes("text")) {
    throw new Error("网页不是可读取的 HTML");
  }
  return (await response.text()).slice(0, PAGE_LIMIT);
}

function extensionFor(contentType) {
  return (
    {
      "image/jpeg": "jpg",
      "image/png": "png",
      "image/webp": "webp",
      "image/gif": "gif",
      "image/avif": "avif"
    }[contentType.split(";")[0].trim().toLowerCase()] || ""
  );
}

async function cacheImage(cacheDir, imageUrl) {
  if (!imageUrl) return "";
  const key = hash(imageUrl);
  const imageDir = path.join(cacheDir, "images");
  await mkdir(imageDir, { recursive: true });
  for (const extension of ["jpg", "png", "webp", "gif", "avif"]) {
    const filename = `${key}.${extension}`;
    try {
      await stat(path.join(imageDir, filename));
      return `/media/${filename}`;
    } catch {
      // Try the next cached extension.
    }
  }

  const response = await fetch(imageUrl, {
    headers: { "User-Agent": USER_AGENT, Accept: "image/avif,image/webp,image/*,*/*;q=0.5" },
    redirect: "follow",
    signal: AbortSignal.timeout(12_000)
  });
  if (!response.ok) throw new Error(`图片返回 ${response.status}`);
  const extension = extensionFor(response.headers.get("content-type") || "");
  if (!extension) throw new Error("不支持的图片格式");
  const length = Number(response.headers.get("content-length") || 0);
  if (length > IMAGE_LIMIT) throw new Error("图片过大");
  const image = Buffer.from(await response.arrayBuffer());
  if (image.length > IMAGE_LIMIT) throw new Error("图片过大");
  const filename = `${key}.${extension}`;
  const target = path.join(imageDir, filename);
  const temporary = `${target}.${process.pid}.tmp`;
  await writeFile(temporary, image);
  await rename(temporary, target);
  return `/media/${filename}`;
}

async function enrichItem(item, cacheDir) {
  let page = await readPageCache(cacheDir, item.url);
  let usedCache = Boolean(page);

  if (item.kind !== "bilibili") {
    try {
      const html = await fetchPage(item.url);
      page = {
        ...extractWebPageContent(html, item.url),
        fetchedAt: new Date().toISOString()
      };
      await writePageCache(cacheDir, item.url, page);
      usedCache = false;
    } catch {
      // Existing page content remains usable when the external site is unavailable.
    }
  }

  const pageContent = page?.content || "";
  const pageDescription = page?.description || "";
  const itemContent = item.summary || pageDescription;
  let image = "";
  try {
    image = await cacheImage(cacheDir, page?.image || item.thumbnail);
  } catch {
    image = "";
  }

  return {
    ...item,
    author: item.author || page?.author || "",
    siteName: page?.siteName || "",
    publishedAt: item.publishedAt || page?.publishedAt || new Date().toISOString(),
    content: pageContent || itemContent,
    pageDescription: pageDescription || item.summary,
    image,
    mediaCachedAt: page?.fetchedAt || null,
    mediaOffline: usedCache,
    extraction: page?.extraction || "summary"
  };
}

async function mapWithConcurrency(items, concurrency, mapper) {
  const results = new Array(items.length);
  let next = 0;
  async function worker() {
    while (next < items.length) {
      const index = next;
      next += 1;
      results[index] = await mapper(items[index], index);
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(concurrency, items.length) }, () => worker())
  );
  return results;
}

export async function enrichReportMedia(report, cacheDir) {
  const hydrate = (item) =>
    enrichItem(item, cacheDir).catch(() => ({
      ...item,
      content: item.summary,
      pageDescription: item.summary,
      image: "",
      mediaCachedAt: null,
      mediaOffline: true
    }));
  const news = await mapWithConcurrency(report.news, 3, hydrate);
  const diy = await mapWithConcurrency(report.diy, 3, hydrate);
  return {
    ...report,
    news,
    diy,
    mediaStats: {
      cachedImages: [...news, ...diy].filter((item) => item.image).length,
      offlineItems: [...news, ...diy].filter((item) => item.mediaOffline).length
    }
  };
}

export function isSafeMediaFilename(filename) {
  return /^[a-f0-9]{24}\.(jpg|png|webp|gif|avif)$/.test(filename);
}
