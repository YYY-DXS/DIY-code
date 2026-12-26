/**
 * 英文 → 中文翻译。
 *
 * 优先复用本机 Lumen 译里已经配置好的 AI 线路（DeepSeek / OpenAI 兼容），
 * 批量翻译、速度快、没有免费接口的限流问题。只有没配 Key 时才退回
 * 有道 / MyMemory（这两条免费线路有限流：有道约 6 次后 411，MyMemory 约 25 次后 429，
 * 所以免费线路走全局串行队列 + 800ms 间隔 + 冷却时间）。
 */
import { readFileSync } from "node:fs";
import { readFile, writeFile, rename } from "node:fs/promises";
import path from "node:path";

const MYMEMORY_URL = "https://api.mymemory.translated.net/get";
const YOUDAO_URL = "https://aidemo.youdao.com/trans";
const USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TechPulse/3";
const CJK_RE = /[\u3400-\u9fff]/g;
const LATIN_RE = /[A-Za-z]/g;
const GAP_MS = 800;
const AI_BATCH = 12;
const AI_CHARS = 3_500;
const AI_SYSTEM_PROMPT =
  "你是科技新闻翻译助手。用户会给出一个 JSON 字符串数组，请逐条翻译成简体中文。" +
  "要求：只输出 JSON 字符串数组，长度和顺序与输入完全一致；不要输出解释或 Markdown 代码块；" +
  "公司名、产品名、人名保留英文；保留数字、单位和标点。";
const MYMEMORY_BAD = [
  "MYMEMORY WARNING",
  "QUERY LENGTH LIMIT",
  "INVALID SOURCE LANGUAGE",
  "INVALID LANGUAGE PAIR",
  "AUTO' IS"
];

/**
 * 找本机可用的 AI 翻译线路：优先环境变量，其次复用 Lumen 译的配置文件。
 * 返回 { key, baseUrl, model } 或 null（找不到就用免费线路）。
 */
export function discoverAi() {
  const env = process.env;
  const envKey = env.TECHPULSE_AI_KEY || env.DEEPSEEK_API_KEY || "";
  if (envKey) {
    return {
      key: envKey,
      baseUrl: env.TECHPULSE_AI_BASE_URL || env.DEEPSEEK_BASE_URL || "https://api.deepseek.com/v1",
      model: env.TECHPULSE_AI_MODEL || env.DEEPSEEK_MODEL || "deepseek-chat"
    };
  }
  const candidates = [];
  if (env.LOCALAPPDATA) {
    candidates.push(
      path.join(env.LOCALAPPDATA, "Programs", "CodexApps", "LumenTranslate", "data", "config.json"),
      path.join(env.LOCALAPPDATA, "LumenTranslate", "data", "config.json")
    );
  }
  if (env.APPDATA) {
    candidates.push(path.join(env.APPDATA, "LumenTranslate", "data", "config.json"));
  }
  candidates.push(path.resolve(process.cwd(), "..", "lumen-translate", "data", "config.json"));
  for (const file of candidates) {
    try {
      const config = JSON.parse(readFileSync(file, "utf8"));
      if (config?.ai_key) {
        return {
          key: String(config.ai_key),
          baseUrl: String(config.ai_base_url || "https://api.deepseek.com/v1"),
          model: String(config.ai_model || "deepseek-chat")
        };
      }
    } catch {
      // 没有这个文件或没有配置 Key，继续找下一个
    }
  }
  return null;
}

/** 真正需要翻译的英文（纯中文、纯数字、太短的都跳过）。 */
export function needsTranslation(value) {
  const text = String(value ?? "").trim();
  if (text.length < 3) return false;
  const latin = (text.match(LATIN_RE) || []).length;
  if (latin < 3) return false;
  const cjk = (text.match(CJK_RE) || []).length;
  return cjk / Math.max(1, latin + cjk) < 0.45;
}

function splitChunks(text, limit = 900) {
  if (text.length <= limit) return [text];
  const chunks = [];
  let rest = text;
  while (rest.length > limit) {
    let cut = rest.lastIndexOf(" ", limit);
    if (cut < limit * 0.5) cut = rest.lastIndexOf("。", limit);
    if (cut < limit * 0.5) cut = limit;
    chunks.push(rest.slice(0, cut));
    rest = rest.slice(cut).trimStart();
  }
  if (rest) chunks.push(rest);
  return chunks;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

class RateLimited extends Error {}

export class Translator {
  constructor({ cacheFile = "", maxCache = 6000, gapMs = GAP_MS } = {}) {
    this.cacheFile = cacheFile;
    this.maxCache = maxCache;
    this.gapMs = gapMs;
    this.cache = new Map();
    this.writeTimer = null;
    this.dirty = false;
    this.queue = [];
    this.pumping = false;
    this.lastCall = 0;
    this.blocks = { youdao: 0, mymemory: 0 };
  }

  async load() {
    if (!this.cacheFile) return;
    try {
      const raw = JSON.parse(await readFile(this.cacheFile, "utf8"));
      if (raw && typeof raw === "object") {
        for (const [key, value] of Object.entries(raw)) {
          if (typeof value === "string" && value) this.cache.set(key, value);
        }
      }
    } catch {
      // 没有缓存文件是正常情况
    }
  }

  scheduleSave() {
    if (!this.cacheFile || this.writeTimer) return;
    this.dirty = true;
    this.writeTimer = setTimeout(async () => {
      this.writeTimer = null;
      if (!this.dirty) return;
      this.dirty = false;
      try {
        const temp = `${this.cacheFile}.tmp`;
        await writeFile(temp, JSON.stringify(Object.fromEntries(this.cache)), "utf8");
        await rename(temp, this.cacheFile);
      } catch {
        // 写缓存失败不影响翻译
      }
    }, 1500);
    this.writeTimer.unref?.();
  }

  cached(text) {
    return this.cache.get(String(text ?? "").trim()) ?? "";
  }

  setAi(ai) {
    this.ai = ai || null;
  }

  /** 把缺失的文本交给 AI 线路批量翻译；返回与输入等长的数组（失败为空串）。 */
  async aiTranslate(texts, to) {
    const results = new Array(texts.length).fill("");
    let index = 0;
    while (index < texts.length) {
      const batch = [];
      let chars = 0;
      while (
        index < texts.length &&
        batch.length < AI_BATCH &&
        (batch.length === 0 || chars + texts[index].length <= AI_CHARS)
      ) {
        chars += texts[index].length;
        batch.push(texts[index]);
        index += 1;
      }
      const content = await this.aiRequest(batch, to);
      const parsed = parseJsonArray(content);
      if (Array.isArray(parsed) && parsed.length === batch.length) {
        parsed.forEach((value, offset) => {
          if (typeof value === "string" && value.trim()) {
            results[index - batch.length + offset] = value.trim();
          }
        });
      }
    }
    return results;
  }

  async aiRequest(batch, to) {
    const base = String(this.ai?.baseUrl || "").replace(/\/+$/, "");
    if (!base || !this.ai?.key) return "";
    try {
      const response = await fetch(`${base}/chat/completions`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${this.ai.key}`,
          "Content-Type": "application/json",
          "User-Agent": USER_AGENT
        },
        body: JSON.stringify({
          model: this.ai.model || "deepseek-chat",
          temperature: 0.2,
          messages: [
            { role: "system", content: AI_SYSTEM_PROMPT },
            { role: "user", content: JSON.stringify(batch) }
          ]
        }),
        signal: AbortSignal.timeout(60_000)
      });
      if (!response.ok) return "";
      const data = await response.json();
      return String(data?.choices?.[0]?.message?.content || "");
    } catch {
      return "";
    }
  }

  /** 把缺失的文本放进全局队列；返回与输入等长的译文数组（失败位置为原文）。 */
  async translate(values, { to = "zh-CN", priority = false } = {}) {
    const texts = (Array.isArray(values) ? values : []).map((value) => String(value ?? ""));
    const missing = [];
    const seen = new Set();
    for (const value of texts) {
      const text = value.trim();
      if (!text || !needsTranslation(text) || this.cache.has(text) || seen.has(text)) continue;
      seen.add(text);
      missing.push(text);
    }

    // 有 AI 线路时先批量翻完；失败/没配 Key 才落到免费线路队列。
    if (missing.length && this.ai) {
      const aiResults = await this.aiTranslate(missing, to);
      aiResults.forEach((value, index) => {
        if (!value) return;
        this.cache.set(missing[index], value);
        if (this.cache.size > this.maxCache) {
          this.cache.delete(this.cache.keys().next().value);
        }
      });
      if (aiResults.some(Boolean)) this.scheduleSave();
    }

    const remaining = missing.filter((text) => !this.cache.has(text));
    if (remaining.length) {
      const jobs = remaining.map(
        (text) =>
          new Promise((resolve) => {
            this.queue.push({ text, to, priority: Boolean(priority), resolve });
          })
      );
      this.pump();
      await Promise.all(jobs);
    }
    return texts.map((value) => {
      const text = value.trim();
      return (text && this.cache.get(text)) || value;
    });
  }

  async pump() {
    if (this.pumping) return;
    this.pumping = true;
    try {
      while (this.queue.length) {
        // 交互请求（展开正文/阅读器）优先于后台预翻译
        this.queue.sort((left, right) => Number(right.priority) - Number(left.priority));
        const job = this.queue.shift();
        let translated = "";
        try {
          translated = await this.translateOne(job.text, job.to);
        } catch (error) {
          translated = "";
        }
        if (translated) {
          this.cache.set(job.text, translated);
          if (this.cache.size > this.maxCache) {
            this.cache.delete(this.cache.keys().next().value);
          }
          this.scheduleSave();
        }
        job.resolve(translated);
      }
    } finally {
      this.pumping = false;
    }
  }

  async translateOne(text, to) {
    // 先走 MyMemory（约 25 次才限流），被冷却时再用有道（约 6 次）。
    for (const provider of ["mymemory", "youdao"]) {
      if (this.blocks[provider] > Date.now()) continue;
      try {
        const result =
          provider === "mymemory"
            ? await this.mymemory(text)
            : await this.youdao(text, youdaoCode(to));
        if (result) return result;
      } catch (error) {
        if (error instanceof RateLimited) {
          this.blocks[provider] = Date.now() + (provider === "youdao" ? 120_000 : 60_000);
        }
      }
    }
    return "";
  }

  async gap() {
    const wait = Math.max(0, this.gapMs - (Date.now() - this.lastCall));
    if (wait) await sleep(wait);
    this.lastCall = Date.now();
  }

  async mymemory(text) {
    const chunks = splitChunks(text, 450);
    const parts = [];
    for (const chunk of chunks) {
      await this.gap();
      const url = `${MYMEMORY_URL}?q=${encodeURIComponent(chunk)}&langpair=${encodeURIComponent(
        "en|zh-CN"
      )}`;
      const response = await fetch(url, {
        headers: { "User-Agent": USER_AGENT },
        signal: AbortSignal.timeout(15_000)
      });
      if (response.status === 429 || response.status === 403) throw new RateLimited("mymemory 429");
      if (!response.ok) return "";
      const data = await response.json();
      const translated = String(data?.responseData?.translatedText || "").trim();
      if (!translated) return "";
      if (MYMEMORY_BAD.some((bad) => translated.toUpperCase().includes(bad))) {
        throw new RateLimited("mymemory 限额");
      }
      parts.push(translated);
    }
    return parts.join("");
  }

  async youdao(text, target) {
    const chunks = splitChunks(text, 900);
    const parts = [];
    for (const chunk of chunks) {
      await this.gap();
      const response = await fetch(YOUDAO_URL, {
        method: "POST",
        headers: {
          "User-Agent": USER_AGENT,
          "Content-Type": "application/x-www-form-urlencoded"
        },
        body: new URLSearchParams({ q: chunk, from: "auto", to: target }),
        signal: AbortSignal.timeout(15_000)
      });
      if (!response.ok) return "";
      const data = await response.json();
      const code = String(data?.errorCode ?? "").trim();
      if (code === "411" || code === "429") throw new RateLimited("youdao 411");
      if (code !== "0" && code !== "") return "";
      const translated = (data.translation || []).join("").trim();
      if (!translated) return "";
      parts.push(translated);
    }
    return parts.join("");
  }
}

function parseJsonArray(content) {
  const text = String(content || "").trim();
  if (!text) return null;
  const cleaned = text
    .replace(/^```(?:json)?/i, "")
    .replace(/```$/i, "")
    .trim();
  try {
    const parsed = JSON.parse(cleaned);
    return Array.isArray(parsed) ? parsed : null;
  } catch {
    // 模型偶尔会带解释文字，截取第一个 JSON 数组
  }
  const start = cleaned.indexOf("[");
  const end = cleaned.lastIndexOf("]");
  if (start >= 0 && end > start) {
    try {
      const parsed = JSON.parse(cleaned.slice(start, end + 1));
      return Array.isArray(parsed) ? parsed : null;
    } catch {
      return null;
    }
  }
  return null;
}

function youdaoCode(target) {
  if (!target || target === "auto") return "zh-CHS";
  if (target === "zh-CN") return "zh-CHS";
  if (target === "zh-TW") return "zh-CHT";
  return target;
}
