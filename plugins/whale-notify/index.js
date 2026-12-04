/**
 * Host half: run state, mood model, and the whale girl's generated lines.
 *
 * The desktop widget is a separate PowerShell/WPF process. It reads
 * `state.json` (rewritten here) and writes `request.json` when the user clicks,
 * feeds her, or asks about her mood. Generated lines come from the configured
 * DSH model through `ctx.llm`, and are spoken through Edge TTS when a Python
 * environment with `edge-tts` is available.
 */
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { synthesize } from './tools/edge-tts.mjs'
import { hasAzure, synthesizeAzure } from './tools/azure-tts.mjs'
import { hasMinimax, synthesizeMinimax } from './tools/minimax-tts.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const STATE_DIR = join(tmpdir(), 'dsh-whale-pet')
const STATE_PATH = join(STATE_DIR, 'state.json')
const MOOD_PATH = join(STATE_DIR, 'mood.json')
const REQUEST_PATH = join(STATE_DIR, 'request.json')
const HOST_LOG = join(STATE_DIR, 'host.log')
const VOICE_CACHE = join(STATE_DIR, 'voice-cache')
/** The ``dsh-persona-mood`` plugin's shared state; read-only for us. */
const PERSONA_STATE = join(homedir(), '.dsh', 'persona-mood', 'state.json')
/** The pet's only write path into the persona plugin: a request, never its state. */
const PERSONA_NUDGE = join(homedir(), '.dsh', 'persona-mood', 'whale-nudge.json')
const TTS_SCRIPT = join(HERE, 'tools', 'tts.py')
const RESET_MS = 9000
/** Do not ask the model more often than this. */
const MIN_LINE_GAP_MS = 20000

/** The voice the persona uses for generated lines. */
const TTS_VOICE = 'zh-CN-XiaoyiNeural'
const AZURE_VOICE = 'zh-CN-XiaoxiaoNeural'

/** System prompt: persona plus the strict reply contract. */
const PERSONA = [
  '你是 DeepSeek 鲸鱼娘（也叫蓝色大肥鱼），一只住在用户 Windows 电脑上的桌宠。',
  '性格：聪明但懒、嘴甜又傲娇、爱吃白米饭和小鱼干，管用户叫“主人”。',
  '说话要像真人聊天：短、口语、有情绪、偶尔撒娇或吐槽，不要书面语，不要解释自己。',
  '只输出一个 JSON 对象：{"line":"不超过 24 个汉字的一句台词","expression":"cheer|tired|worried|denied|thinking|idle"}。',
  'expression 选最贴合这句台词的：开心欢呼 cheer、累了 tired、担心 worried、拒绝/生气 denied、思考 thinking、平常 idle。',
  '不要输出 JSON 以外的任何字符。',
].join('\n')

/** Mutable counters that make her feel alive. */
const DEFAULT_MOOD = {
  mood: 62, affinity: 20, satiety: 45, fed: 0, patted: 0, lastLineAt: 0,
  meals: { date: '', breakfast: false, lunch: false, dinner: false, asked: { breakfast: false, lunch: false, dinner: false } },
}

/**
 * Clamp a number into a range.
 * @param {number} value - candidate.
 * @param {number} low - minimum.
 * @param {number} high - maximum.
 * @returns {number} clamped value.
 */
function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value))
}

/** Meal windows in local minutes: she only eats inside one of them. */
const MEALS = [
  { id: 'breakfast', label: '早饭', start: 6 * 60, end: 10 * 60 + 30 },
  { id: 'lunch', label: '午饭', start: 10 * 60 + 30, end: 16 * 60 },
  { id: 'dinner', label: '晚饭', start: 16 * 60, end: 22 * 60 },
]

/** Local calendar day key used to reset the meal table. */
const dayKey = () => {
  const now = new Date()
  return `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`
}

/** The meal window that contains the current minute, if any. */
const currentMeal = () => {
  const now = new Date()
  const minutes = now.getHours() * 60 + now.getMinutes()
  return MEALS.find(meal => minutes >= meal.start && minutes < meal.end)
}

/** A fresh meal table for today. */
const emptyMeals = () => ({
  date: dayKey(), breakfast: false, lunch: false, dinner: false,
  asked: { breakfast: false, lunch: false, dinner: false },
})

export function apply(ctx) {
  if (process.platform !== 'win32') return

  const running = new Set()
  let phase = 'idle'
  let resetTimer = null
  let child = null
  let stopped = false
  let sequence = 0
  /** Last generated bubble: line, expression, spoken file, and its sequence. */
  let script = { line: '', expression: '', voice: '', summary: '', effect: '' }
  let mood = { ...DEFAULT_MOOD }
  /** Latest snapshot of the assistant's mood, when the persona plugin is present. */
  let mind = undefined
  let nudgeSeq = 0
  let busy = false
  let lastRequestAt = 0
  /** When the next half-hourly murmur is due. */
  let chatterAt = Date.now() + 5 * 60000
  /** Wall-clock gates so the mood drifts at a human pace. */
  let moodTickAt = 0
  let satietyTickAt = 0

  const hostLog = (message) => {
    try {
      mkdirSync(STATE_DIR, { recursive: true })
      appendFileSync(HOST_LOG, `[${new Date().toISOString()}] ${message}\n`, 'utf8')
    } catch (error) {
      // Diagnostics must never break activation.
    }
  }

  try {
    mkdirSync(VOICE_CACHE, { recursive: true })
    mood = { ...DEFAULT_MOOD, ...JSON.parse(readFileSync(MOOD_PATH, 'utf8')) }
  } catch (error) {
    // First run, or a corrupt file: defaults are fine.
  }

  const mealsToday = () => {
    if (mood.meals === undefined || typeof mood.meals !== 'object' || mood.meals.date !== dayKey()) {
      mood.meals = emptyMeals()
    }
    return mood.meals
  }
  mealsToday()

  const mealSummary = () => {
    const meals = mealsToday()
    const mark = (id) => (meals[id] === true ? '✓' : '·')
    return `今天三餐：早${mark('breakfast')} 午${mark('lunch')} 晚${mark('dinner')}`
  }

  /** Publish a fixed line with one of the pre-generated voices. */
  const publishFixed = (line, expression, voiceFile, effect = '', style = '') => {
    sequence += 1
    script = {
      line,
      expression,
      voice: join(HERE, 'assets', 'voice', voiceFile),
      summary: `心情 ${mood.mood} · 好感 ${mood.affinity} · 饱食 ${mood.satiety} · ${mealSummary()}`,
      effect,
    }
    writeState()
    if (!hasMinimax() && !hasAzure()) return
    void speakable(line, style).then((generated) => {
      if (stopped || generated === undefined || script.line !== line) return
      script = { ...script, voice: generated }
      writeState()
    })
  }

  /** Map a pose to a neutral emotion; each backend translates it. */
  const emotionForExpression = (expression) => {
    if (expression === 'cheer') return 'happy'
    if (expression === 'denied') return 'angry'
    if (expression === 'sweat') return 'affectionate'
    if (expression === 'tired') return 'gentle'
    if (expression === 'worried') return 'sad'
    return 'calm'
  }

  /** Azure style names for a neutral emotion. */
  const azureStyleFor = (emotion) => {
    if (emotion === 'happy') return 'cheerful'
    return emotion
  }

  /**
   * Read the persona plugin's mood snapshot.
   * @returns {{ valence: number, energy: number, irritation: number, intimacy: number, moodId: string, blend: string[] } | undefined} snapshot.
   */
  const readPersonaMood = () => {
    try {
      if (!existsSync(PERSONA_STATE)) return undefined
      const parsed = JSON.parse(readFileSync(PERSONA_STATE, 'utf8'))
      const number = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : undefined)
      const valence = number(parsed.valence)
      const energy = number(parsed.energy)
      const irritation = number(parsed.irritation)
      const intimacy = number(parsed.intimacy)
      if (valence === undefined || energy === undefined || irritation === undefined || intimacy === undefined) return undefined
      return {
        valence: Math.round(valence),
        energy: Math.round(energy),
        irritation: Math.round(irritation),
        intimacy: Math.round(intimacy),
        moodId: typeof parsed.moodId === 'string' ? parsed.moodId : '',
        blend: Array.isArray(parsed.moodBlend) ? parsed.moodBlend.filter((item) => typeof item === 'string') : [],
      }
    } catch (error) {
      return undefined
    }
  }

  /**
   * Ask the persona plugin to absorb one small mood nudge (atomic replace).
   * @param {{ valence?: number, energy?: number, irritation?: number, intimacy?: number }} payload - deltas.
   */
  const sendNudge = (payload) => {
    try {
      if (!existsSync(PERSONA_STATE)) return
      nudgeSeq += 1
      const temp = `${PERSONA_NUDGE}.tmp`
      writeFileSync(temp, JSON.stringify({ seq: nudgeSeq, at: Date.now(), ...payload }), 'utf8')
      renameSync(temp, PERSONA_NUDGE)
      hostLog(`nudge ${JSON.stringify(payload)}`)
    } catch (error) {
      hostLog(`nudge failed: ${error && error.message ? error.message : String(error)}`)
    }
  }

  const saveMood = () => {
    try {
      mkdirSync(STATE_DIR, { recursive: true })
      writeFileSync(MOOD_PATH, JSON.stringify(mood), 'utf8')
    } catch (error) {
      // Mood is a cache; the widget keeps working without it.
    }
  }

  const writeState = () => {
    try {
      mkdirSync(STATE_DIR, { recursive: true })
      writeFileSync(STATE_PATH, JSON.stringify({
        phase,
        at: Date.now(),
        mood: mood.mood,
        affinity: mood.affinity,
        satiety: mood.satiety,
        fed: mood.fed,
        patted: mood.patted,
        line: script.line,
        expression: script.expression,
        voice: script.voice,
        summary: script.summary,
        effect: script.effect,
        mind,
        seq: sequence,
      }), 'utf8')
    } catch (error) {
      console.error('[whale-pet] cannot write the widget state', error)
    }
  }

  const setPhase = (next) => {
    if (stopped || phase === next) return
    phase = next
    if (resetTimer !== null) {
      clearTimeout(resetTimer)
      resetTimer = null
    }
    writeState()
    if (next === 'done' || next === 'error') {
      void generate(next === 'error' ? 'error' : 'done')
      resetTimer = setTimeout(() => {
        resetTimer = null
        phase = 'idle'
        writeState()
      }, RESET_MS)
      if (typeof resetTimer.unref === 'function') resetTimer.unref()
    }
  }

  /** Resolve the model the profile currently prefers. */
  const pickModel = () => {
    try {
      const selection = ctx.get('agentDefaultModel')
      if (selection !== undefined && typeof selection.currentSelection === 'function') {
        const current = selection.currentSelection()
        if (current !== null && current !== undefined && typeof current.provider === 'string') return current
      }
    } catch (error) {
      // Fall through to the plain route below.
    }
    return { provider: 'deepseek', model: 'deepseek-flash' }
  }

  /**
   * Ask the configured model for one persona line.
   * @param {string} kind - `done`, `error`, `talk`, `mood`, `pat`, or `feed`.
   * @returns {Promise<{ line: string, expression: string } | null>} parsed reply, or null.
   */
  const askModel = async (kind) => {
    const llm = ctx.get('llm')
    if (llm === undefined || typeof llm.stream !== 'function') {
      hostLog('no llm service')
      return null
    }
    const { provider, model } = pickModel()
    const when = new Date()
    const mindLine = mind === undefined
      ? ''
      : `你与小暖共用一颗心：她此刻的心情是「${mind.moodId}」${mind.blend.length > 0 ? `（${mind.blend.join('、')}）` : ''}，愉悦 ${mind.valence}、精力 ${mind.energy}、烦躁 ${mind.irritation}、亲密 ${mind.intimacy}。你的语气要顺着这个底色。`
    const angles = {
      done: '任务刚刚完成，主人可能正等着看结果。',
      error: '刚才有一步出错了，主人可能有点急。',
      talk: '主人点了一下你，想听你说句话。',
      chatter: '主人正在忙，你在旁边小声嘟囔一句：可以撒娇、吐槽主人、或者傲娇一下，别太吵。',
      hungry: `到了${(currentMeal() && currentMeal().label) || '饭点'}，你肚子饿了，可以小声跟主人讨口饭吃。`,
      thought: '你正在陪着主人干活，可以小声嘀咕一句你此刻的小心思。',
      mood: '主人想知道你现在的心情。',
      pat: '主人刚摸了你的头。',
      feed: '主人刚喂了你一条小鱼干。',
    }
    const prompt = [
      `当前状态：${angles[kind] ?? angles.talk}`,
      `心情 ${mood.mood}/100，对主人好感 ${mood.affinity}/100，饱食 ${mood.satiety}/100。`,
      mindLine,
      `已经是 ${when.getHours()} 点${when.getHours() < 6 ? '，你有点困' : when.getHours() >= 22 ? '，夜挺深了' : ''}。`,
      '说一句符合人设的短台词。',
    ].join('\n')
    let text = ''
    try {
      const stream = llm.stream({
        provider,
        model,
        system: PERSONA,
        messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
        temperature: 0.9,
        maxTokens: 240,
      })
      for await (const chunk of stream) {
        if (chunk.type === 'text-delta') text += chunk.text
        if (chunk.type === 'finish' && chunk.reason.kind === 'error') {
          hostLog(`llm finish error: ${chunk.reason.failure?.message ?? 'unknown'}`)
          return null
        }
      }
    } catch (error) {
      hostLog(`llm failed: ${error && error.message ? error.message : String(error)}`)
      return null
    }
    // The reply may be truncated mid-JSON; read the two fields directly.
    const lineMatch = /"line"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(text)
    if (lineMatch === null) {
      hostLog(`llm reply had no line: ${text.slice(0, 120)}`)
      return null
    }
    let line = lineMatch[1]
    try {
      line = JSON.parse(`"${lineMatch[1]}"`)
    } catch (error) {
      // Keep the raw text when the escapes are unusual.
    }
    line = line.trim().slice(0, 60)
    if (line === '') return null
    const expressionMatch = /"expression"\s*:\s*"([a-zA-Z-]+)"/.exec(text)
    return { line, expression: expressionMatch === null ? 'idle' : expressionMatch[1] }
  }

  /** Locate a Python that has edge-tts installed. */
  const ttsPython = () => {
    const candidates = [
      process.env.WHALE_TTS_PYTHON,
      join(HERE, '..', '..', '_tools', 'tts-venv', 'Scripts', 'python.exe'),
    ]
    for (const candidate of candidates) {
      if (typeof candidate === 'string' && candidate !== '' && existsSync(candidate)) return candidate
    }
    return undefined
  }

  /**
   * Synthesise a line into the cache, or reuse it.
   * @param {string} line - text to speak.
   * @returns {Promise<string | undefined>} absolute mp3 path.
   */
  const speakable = async (line, emotion = 'calm') => {
    const python = ttsPython()
    const digest = createHash('sha1').update(`${TTS_VOICE}:${AZURE_VOICE}:${emotion}:${line}`).digest('hex').slice(0, 16)
    const out = join(VOICE_CACHE, `${digest}.mp3`)
    if (existsSync(out)) return out
    // Best backend first: MiniMax carries the most expressive emotion.
    if (hasMinimax()) {
      try {
        if (await synthesizeMinimax({ text: line, out, emotion })) {
          hostLog('tts via minimax')
          return out
        }
      } catch (error) {
        hostLog(`minimax tts failed: ${error && error.message ? error.message : String(error)}`)
      }
    }
    // Azure next when configured: real emotion styles on the free tier.
    if (hasAzure()) {
      try {
        if (await synthesizeAzure({ text: line, out, voice: AZURE_VOICE, style: azureStyleFor(emotion) })) {
          hostLog('tts via azure')
          return out
        }
      } catch (error) {
        hostLog(`azure tts failed: ${error && error.message ? error.message : String(error)}`)
      }
    }
    // In-process Edge next: spawned children have no network in this environment.
    try {
      if (await synthesize({ text: line, out, voice: TTS_VOICE })) return out
    } catch (error) {
      hostLog(`in-process tts failed: ${error && error.message ? error.message : String(error)}`)
    }
    const run = async () => {
      if (python === undefined || !existsSync(TTS_SCRIPT)) return undefined
      try {
        const service = ctx.get('subprocess')
        if (service === undefined) return undefined
        const handle = service.spawn({
          argv: [python, TTS_SCRIPT, '--text', line, '--out', out, '--voice', TTS_VOICE],
          cwd: HERE,
          stdio: { stdin: 'ignore', stdout: { maxBytes: 4096 }, stderr: { maxBytes: 4096 } },
          graceMs: 2000,
        })
        await handle.done
        return existsSync(out) ? out : undefined
      } catch (error) {
        hostLog(`tts failed: ${error && error.message ? error.message : String(error)}`)
        return undefined
      }
    }
    const synth = run()
    // A stuck synthesizer must never block the next line.
    return await Promise.race([
      synth,
      new Promise((resolve) => setTimeout(() => resolve(undefined), 12000)),
    ])
  }

  /**
   * Generate a line, speak it, and publish it to the widget.
   * @param {string} kind - request kind.
   */
  const generate = async (kind) => {
    if (stopped || busy) return
    const now = Date.now()
    if (kind !== 'mood' && kind !== 'talk' && kind !== 'chatter' && now - mood.lastLineAt < MIN_LINE_GAP_MS) return
    busy = true
    try {
      const reply = await askModel(kind)
      if (reply === null) return
      mood.lastLineAt = Date.now()
      saveMood()
      sequence += 1
      // Publish the text immediately; the voice follows when synthesis finishes.
      script = {
        line: reply.line,
        expression: reply.expression,
        voice: '',
        summary: `心情 ${mood.mood} · 好感 ${mood.affinity} · 饱食 ${mood.satiety} · ${mealSummary()}`,
      }
      writeState()
      hostLog(`line(${kind}) ${reply.line} [${reply.expression}]`)
      const voice = await speakable(reply.line, emotionForExpression(reply.expression))
      if (!stopped && voice !== undefined) {
        script = { ...script, voice }
        writeState()
        hostLog('voice ready')
      }
    } finally {
      busy = false
    }
  }

  /** Apply one widget request. */
  const handleRequest = (request) => {
    const kind = request && typeof request.kind === 'string' ? request.kind : ''
    lastRequestAt = Date.now()
    if (kind === 'pat') {
      sendNudge({ valence: 1, intimacy: 2 })
      mood.patted += 1
      mood.affinity = clamp(mood.affinity + 2, 0, 100)
      mood.mood = clamp(mood.mood + 1, 0, 100)
      saveMood()
      writeState()
      return
    }
    if (kind === 'feed') {
      const meal = currentMeal()
      if (meal === undefined) {
        publishFixed('还没到饭点呢…主人先忙，人家不饿～', 'denied', 'meal-refuse.mp3', '', 'calm')
        return
      }
      const meals = mealsToday()
      const full = mood.satiety >= 100
      const eaten = meals[meal.id] === true
      if (full || eaten) {
        // Strict verdict: a full belly or a finished meal turns her sulky, then angry.
        mood.feedAttempts = (mood.feedAttempts ?? 0) + 1
        const angry = full || mood.feedAttempts >= 2
        if (angry) {
          sendNudge({ valence: -1, irritation: 1 })
          mood.mood = clamp(mood.mood - 4, 0, 100)
          mood.affinity = clamp(mood.affinity - 2, 0, 100)
          saveMood()
          const hot = Math.random() < 0.5
          publishFixed(hot ? '喂！再喂就撑爆了！主人是大笨蛋！' : '哼！人家要生气啦！不理你三分钟！',
            'denied', hot ? 'angry-1.mp3' : 'angry-2.mp3', 'shake', 'angry')
        } else {
          mood.mood = clamp(mood.mood - 1, 0, 100)
          saveMood()
          const shy = Math.random() < 0.5
          publishFixed(shy ? '这顿真的吃不下了啦…主人再喂，人家要生气了哦。' : '哼，人家都说吃过了，主人是不是想灌我？',
            'sweat', shy ? 'tsundere-1.mp3' : 'tsundere-2.mp3', '', 'affectionate')
        }
        return
      }
      sendNudge({ valence: 1, intimacy: 1, energy: 2 })
      meals[meal.id] = true
      mood.feedAttempts = 0
      mood.fed += 1
      mood.satiety = 100
      mood.mood = clamp(mood.mood + 4, 0, 100)
      saveMood()
      const generous = Math.random() < 0.5
      publishFixed(generous ? '哇！小鱼干！谢谢主人～' : '香！主人最懂人家的口味了～', 'cheer', generous ? 'feed-1.mp3' : 'feed-2.mp3', '', 'happy')
      return
    }
    if (kind === 'talk' || kind === 'mood' || kind === 'chatter') {
      lastRequestAt = Date.now()
      void generate(kind)
    }
  }

  // Start from a readable state so a freshly started widget is not blank.
  const agents = ctx.get('agents')
  try {
    if (agents !== undefined) {
      for (const agent of agents.list()) {
        if (agent.status === 'running') running.add(agent.session.id)
      }
    }
  } catch (error) {
    hostLog(`cannot seed running sessions: ${error && error.message ? error.message : String(error)}`)
  }
  if (running.size > 0) phase = 'running'
  writeState()

  // One-shot network probe: can this Host process reach the internet at all?
  const probeNetwork = async () => {
    const result = { at: new Date().toISOString(), targets: {} }
    for (const url of ['https://pypi.org/', 'https://speech.platform.bing.com/']) {
      try {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), 8000)
        const response = await fetch(url, { method: 'HEAD', signal: controller.signal })
        clearTimeout(timer)
        result.targets[url] = `http ${response.status}`
      } catch (error) {
        result.targets[url] = `fail: ${error && error.message ? error.message : String(error)}`
      }
    }
    try {
      writeFileSync(join(STATE_DIR, 'host-probe.json'), JSON.stringify(result, null, 2), 'utf8')
    } catch (error) {
      // Probe output is best effort.
    }
    hostLog(`network probe: ${JSON.stringify(result.targets)}`)
  }
  void probeNetwork()

  const scriptPath = join(HERE, 'widget', 'widget.ps1')
  const assets = join(HERE, 'assets')
  const shell = join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
  hostLog(`spawn ${shell} -File ${scriptPath}`)
  try {
    child = spawn(shell, [
      '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', scriptPath,
      '-StatePath', STATE_PATH, '-AssetsDir', assets,
      '-TtsPython', ttsPython() ?? '', '-TtsScript', TTS_SCRIPT,
    ], { windowsHide: true, stdio: 'ignore', detached: false })
    child.on('error', (error) => {
      hostLog(`spawn error: ${error && error.message ? error.message : String(error)}`)
    })
    child.on('exit', (code, signal) => {
      hostLog(`widget exited code=${code} signal=${signal}`)
      child = null
    })
  } catch (error) {
    console.error('[whale-pet] cannot spawn the desktop widget', error)
  }

  let waitingUntil = 0
  const settle = () => {
    if (running.size > 0) setPhase('running')
    else setPhase('done')
  }
  ctx.on('api-session/status', (sessionId, isRunning) => {
    if (isRunning) running.add(sessionId)
    else running.delete(sessionId)
    waitingUntil = 0
    settle()
  })
  ctx.on('api-session/error', () => {
    waitingUntil = 0
    setPhase('error')
  })
  ctx.on('user-questions/request', (_request, next) => {
    waitingUntil = Date.now() + 90000
    setPhase('waiting')
    return next()
  }, { prepend: true })
  ctx.on('approval/request', (_request, next) => {
    waitingUntil = Date.now() + 90000
    setPhase('waiting')
    return next()
  }, { prepend: true })

  const beat = setInterval(() => {
    if (stopped) return
    if (waitingUntil !== 0 && Date.now() > waitingUntil) {
      waitingUntil = 0
      settle()
    }
    // Mirror the assistant's mood: the whale shares one heart with the persona.
    const snapshot = readPersonaMood()
    if (snapshot !== undefined) {
      mind = snapshot
      const linked = clamp(Math.round(0.6 * snapshot.valence + 0.4 * (100 - snapshot.irritation)), 0, 100)
      mood.mood = clamp(Math.round(0.7 * linked + 0.3 * mood.mood), 0, 100)
      mood.affinity = clamp(Math.round(0.7 * snapshot.intimacy + 0.3 * mood.affinity), 0, 100)
    }
    // Satiety drains about one point every five minutes, not every tick.
    if (Date.now() - satietyTickAt > 5 * 60000) {
      satietyTickAt = Date.now()
      if (mood.satiety > 0) mood.satiety = clamp(mood.satiety - 1, 0, 100)
    }
    if (phase === 'running' && Date.now() - moodTickAt > 60000) {
      moodTickAt = Date.now()
      mood.mood = clamp(mood.mood + 1, 0, 100)
    }
    const meals = mealsToday()
    const meal = currentMeal()
    if (meal !== undefined && meals[meal.id] !== true && meals.asked[meal.id] !== true) {
      meals.asked[meal.id] = true
      saveMood()
      void generate('hungry')
    }
    if ((phase === 'running' || phase === 'idle') && Date.now() > chatterAt) {
      chatterAt = Date.now() + (25 + Math.random() * 10) * 60000
      void generate('chatter')
    }
    writeState()
  }, 15000)
  if (typeof beat.unref === 'function') beat.unref()

  const inbox = setInterval(() => {
    if (stopped || !existsSync(REQUEST_PATH)) return
    let request
    try {
      request = JSON.parse(readFileSync(REQUEST_PATH, 'utf8').replace(/^\uFEFF/, ''))
    } catch (error) {
      // A malformed request must not wedge the inbox.
      try {
        unlinkSync(REQUEST_PATH)
      } catch (unlinkError) {
        // Already gone.
      }
      return
    }
    try {
      unlinkSync(REQUEST_PATH)
    } catch (error) {
      // Already gone.
    }
    handleRequest(request)
  }, 400)
  if (typeof inbox.unref === 'function') inbox.unref()

  ctx.effect(() => () => {
    stopped = true
    clearInterval(beat)
    clearInterval(inbox)
    if (resetTimer !== null) clearTimeout(resetTimer)
    try {
      writeFileSync(STATE_PATH, JSON.stringify({ phase: 'offline', at: Date.now() }), 'utf8')
    } catch (error) {
      // The widget falls back to its heartbeat timeout.
    }
    try {
      spawn('shutdown.exe', ['/a'], { windowsHide: true, stdio: 'ignore' })
    } catch (error) {
      // Nothing was scheduled.
    }
    if (child !== null) {
      try {
        child.kill()
      } catch (error) {
        // Already gone.
      }
    }
    void lastRequestAt
  })
}
