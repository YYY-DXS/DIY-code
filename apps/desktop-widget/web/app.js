/* ==========================================================================
   Lumen Desktop Cards — WebView2 layer front-end
   --------------------------------------------------------------------------
   The page is a full-screen, fully transparent canvas loaded by the WebView2
   desktop-layer host. Cards are absolutely positioned; the host is told which
   rectangles accept input through `window.chrome.webview.postMessage`.

   Bridge contract (all same-origin, no frameworks):
     GET  /state          every ~1s  -> card data (see README.md)
     GET  /layout         once       -> scale + card positions/spans/visibility
     POST /layout         on change  -> persist layout JSON
     POST /action         on input   -> {type:'volume_step'|'volume_mute'|
                                         'volapp'|'media', ...}
     page -> host         region     -> {type:'region', mode:'cards'|'full',
                                         scale, viewport, regions:[{id,kind,x,y,w,h}]}

   Static demo mode: with no /state endpoint (e.g. opened straight from disk)
   the page renders built-in mock data and (optionally) animates it, so it can
   be reviewed without the host.
   ========================================================================== */
'use strict';

(function () {
  // ------------------------------------------------------------------------
  // Constants
  // ------------------------------------------------------------------------
  var CARD_KEYS = [
    'weather', 'balance', 'system', 'volume', 'music', 'battery', 'calendar',
    'sim', 'mobile'
  ];

  var CARD_META = {
    weather:  { title: '天气',        desc: '温度、天气、空气质量',           icon: 'sun' },
    balance:  { title: 'DeepSeek 余额', desc: '余额、今日消耗、可用状态',       icon: 'wallet' },
    system:   { title: '系统资源',     desc: 'CPU、内存、磁盘占用',            icon: 'cpu' },
    volume:   { title: '音量混音器',   desc: '主音量 + 每个应用单独调音量',    icon: 'speaker' },
    music:    { title: '音乐播放器',   desc: '标题、歌手、播放状态与控制',     icon: 'music' },
    battery:  { title: '蓝牙电量',     desc: 'BLE / Windows 可读设备',        icon: 'battery' },
    calendar: { title: '日历',         desc: 'ICS 订阅或本地 .ics',           icon: 'calendar' },
    sim:      { title: 'SIM 流量',     desc: '运营商、信号、套餐余量与本月统计', icon: 'signal' },
    mobile:   { title: '话费余额',     desc: '运营商余额、本月消费与短信查询',   icon: 'phone' }
  };

  /* Default layout = the design board: 6 columns x 3 rows. Older saved layouts
     keep their original cards and receive the two SIM cards in the spare row. */
  var DEFAULT_SPANS = {
    weather: [1, 2], balance: [1, 1], system: [1, 2], volume: [1, 2],
    music: [2, 1], battery: [1, 1], calendar: [1, 1], sim: [1, 1], mobile: [1, 1]
  };
  var GRID_POS = {
    weather: [0, 0], balance: [1, 0], system: [2, 0], volume: [3, 0],
    music: [4, 0], battery: [1, 1], calendar: [4, 1], sim: [4, 2], mobile: [5, 2]
  };
  var ADD_GRID = [5, 1];

  var API = { state: '/state', layout: '/layout', action: '/action', lyrics: '/lyrics' };
  var SCALE_DEFAULT = 0.55, SCALE_MIN = 0.55, SCALE_MAX = 1.35;
  var SNAP_SMALL = 40, SNAP_LARGE = 20; // 1x1 snaps to 40px, spans to 20px
  var BASE_TILE_W = 260, BASE_TILE_H = 200, BASE_GAP = 12;
  /* http(s) = hosted by the bridge; file:// = static demo (no HTTP polling,
     so opening the page directly never spams CORS errors). */
  var httpBridge = location.protocol === 'http:' || location.protocol === 'https:';

  // ------------------------------------------------------------------------
  // DOM handles
  // ------------------------------------------------------------------------
  var docEl = document.documentElement;
  var stageEl = document.getElementById('stage');
  var addTile = document.getElementById('add-tile');
  var edgeAdd = document.getElementById('edge-add');
  var panelEl = document.getElementById('panel');
  var panelScrim = document.getElementById('panel-scrim');
  var panelListEl = document.getElementById('panel-list');
  var badgeEl = document.getElementById('demo-badge');
  var badgeTextEl = document.getElementById('demo-text');
  var debugEl = document.getElementById('region-debug');
  var guidesEl = document.getElementById('guides');
  var modeNoteEl = document.getElementById('mode-note');
  var gameLaunchEl = document.getElementById('game-launch');
  var gameScrimEl = document.getElementById('game-scrim');
  var gameModalEl = document.getElementById('game-modal');
  var gameBoardEl = document.getElementById('game-board');
  var gameOverlayEl = document.getElementById('game-overlay');
  var gameScoreEl = document.getElementById('game-score');
  var gameBestEl = document.getElementById('game-best');
  var gameOverlayTitleEl = document.getElementById('game-overlay-title');
  var gameOverlayTextEl = document.getElementById('game-overlay-text');
  var gameContinueEl = document.getElementById('game-continue');

  // ------------------------------------------------------------------------
  // Small utilities
  // ------------------------------------------------------------------------
  function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

  function num(v) {
    if (v === null || v === undefined || v === '') return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  function round3(v) { return Math.round(v * 1000) / 1000; }

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function fmtHM(d) {
    return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  }

  function fmtTime(seconds) {
    var s = Math.max(0, Math.round(num(seconds) || 0));
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }

  function fmtMoney(value, currency) {
    var sym = String(currency || 'CNY').toUpperCase() === 'USD' ? '$' : '¥';
    var v = num(value);
    if (v == null) return sym + ' --';
    if (Math.abs(v) >= 1000) {
      return sym + v.toLocaleString('en-US', { maximumFractionDigits: 0 });
    }
    return sym + v.toFixed(2);
  }

  /* widget.gb(): integer when big, strip trailing zeros */
  function fmtGB(value) {
    var v = num(value);
    if (v == null) return '—';
    var text;
    if (v >= 100) text = v.toFixed(0);
    else if (v >= 10) text = v.toFixed(1);
    else text = v.toFixed(2);
    return text.indexOf('.') >= 0 ? text.replace(/0+$/, '').replace(/\.$/, '') : text;
  }

  function fmtTraffic(value) {
    var v = num(value);
    if (v == null) return '—';
    if (Math.abs(v) >= 1000) return v.toFixed(0);
    if (Math.abs(v) >= 10) return v.toFixed(2);
    return v.toFixed(2);
  }

  function fmtRate(bytes) {
    var v = num(bytes) || 0;
    if (v >= 1048576) return (v / 1048576).toFixed(1) + ' MB/s';
    if (v >= 1024) return Math.round(v / 1024) + ' KB/s';
    return Math.round(v) + ' B/s';
  }

  function signalHTML(bars, max) {
    var count = clamp(Math.round(num(bars) || 0), 0, 5);
    var out = '<span class="signal-bars" aria-label="信号 ' + count + '/5 格">';
    for (var i = 1; i <= 5; i++) out += '<i class="' + (i <= count ? 'on' : '') + '"></i>';
    return out + '</span>';
  }

  function barPct(value) {
    var v = num(value);
    if (v == null) return 0;
    return clamp(Math.round(v), 0, 100);
  }

  function aqiInfo(value) {
    var v = num(value);
    if (v == null) return { value: '—', word: '', cls: 'dim' };
    var out;
    if (v <= 50) out = { value: String(Math.round(v)), word: '优', cls: 'accent' };
    else if (v <= 100) out = { value: String(Math.round(v)), word: '良', cls: 'accent' };
    else if (v <= 150) out = { value: String(Math.round(v)), word: '轻度', cls: 'warn' };
    else if (v <= 200) out = { value: String(Math.round(v)), word: '中度', cls: 'warn' };
    else out = { value: String(Math.round(v)), word: '重度', cls: 'bad' };
    return out;
  }

  function mediaKind(status) {
    var s = String(status || '').toLowerCase();
    if (!s) return '';
    if (/playing|正在播放|播放中/.test(s)) return 'playing';
    if (/paused|暂停/.test(s)) return 'paused';
    if (/stopped|停止/.test(s)) return 'stopped';
    return '';
  }

  var DEVICE_BRANDS = ['huawei', 'apple', 'sony', 'bose', 'samsung', 'xiaomi', 'redmi',
    'realtek', 'jbl', 'sennheiser', 'edifier', 'oppo', 'vivo', 'honor', 'lenovo',
    'dell', 'hp', 'logitech', 'razer', 'steelseries', 'hyperx', 'beats', 'soundcore'];

  /* "HUAWEI FreeBuds 6i" -> "FreeBuds 6i" (full name stays in the tooltip) */
  function shortDevice(name) {
    var raw = String(name || '').trim();
    if (!raw) return '';
    var base = raw;
    // strip parentheticals, including nested ones: "扬声器 (Realtek(R) Audio)"
    while (/\([^()]*\)/.test(base)) base = base.replace(/\([^()]*\)/g, ' ');
    base = base.replace(/[()]/g, ' ').replace(/\s+/g, ' ').trim();
    var parts = base.split(' ');
    if (parts.length > 1 && DEVICE_BRANDS.indexOf(parts[0].toLowerCase()) >= 0) {
      parts = parts.slice(1);
    }
    var text = parts.join(' ') || base;
    return text.length > 14 ? text.slice(0, 13) + '…' : text;
  }

  /* "Microsoft.ZuneMusic_8wekyb3d8bbwe!App" -> "Microsoft.ZuneMusic…" */
  function shortApp(app) {
    var raw = String(app || '').trim();
    if (!raw) return '';
    var base = raw.split('!')[0];
    if (base.indexOf('\\') >= 0) base = base.split('\\').pop();
    if (base.toLowerCase().endsWith('.exe')) base = base.slice(0, -4);
    return base.length > 14 ? base.slice(0, 13) + '…' : base;
  }

  function calendarDate(todayStr) {
    var now = new Date();
    var y = now.getFullYear(), m = now.getMonth() + 1, d = now.getDate();
    var s = String(todayStr || '');
    var match = s.match(/(\d{1,2})月(\d{1,2})日/);
    if (match) { m = Number(match[1]); d = Number(match[2]); }
    else if ((match = s.match(/(\d{4})-(\d{1,2})-(\d{1,2})/))) {
      y = Number(match[1]); m = Number(match[2]); d = Number(match[3]);
    }
    var dt = new Date(y, m - 1, d);
    if (isNaN(dt.getTime())) { y = now.getFullYear(); m = now.getMonth() + 1; d = now.getDate(); }
    var weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
    return { year: y, month: m, day: d, weekday: weekdays[new Date(y, m - 1, d).getDay()] };
  }

  // ------------------------------------------------------------------------
  // Inline SVG icon set (16px stroke family, no external assets)
  // ------------------------------------------------------------------------
  var ICONS = {
    sun: '<circle cx="12" cy="12" r="3.9"/><path d="M12 2.6v2.1M12 19.3v2.1M2.6 12h2.1M19.3 12h2.1M5.3 5.3l1.5 1.5M17.2 17.2l1.5 1.5M18.7 5.3l-1.5 1.5M6.8 17.2l-1.5 1.5"/>',
    wallet: '<rect x="3.2" y="6.4" width="17.6" height="12.2" rx="3.2"/><path d="M3.2 10.4h17.6"/><circle cx="16.7" cy="14.6" r="1.15"/>',
    cpu: '<rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.3"/><rect x="9.5" y="9.5" width="5" height="5" rx="1.1"/><path d="M9.5 3.4v3M14.5 3.4v3M9.5 17.6v3M14.5 17.6v3M3.4 9.5h3M3.4 14.5h3M17.6 9.5h3M17.6 14.5h3"/>',
    speaker: '<path d="M4 9.6h3.2L12 5.7v12.6L7.2 14.4H4z"/><path d="M15.3 9.3a3.9 3.9 0 0 1 0 5.4M17.7 6.9a7.3 7.3 0 0 1 0 10.2"/>',
    mute: '<path d="M4 9.6h3.2L12 5.7v12.6L7.2 14.4H4z"/><path d="M15.8 9.5l5 5M20.8 9.5l-5 5"/>',
    music: '<path d="M9.6 17.1V6.2l8.8-1.9v10.9"/><circle cx="6.9" cy="17.3" r="2.6"/><circle cx="15.7" cy="15.5" r="2.6"/>',
    battery: '<rect x="2.8" y="7.4" width="16.2" height="9.2" rx="2.5"/><path d="M21.2 10.5v3"/><path d="M5.4 10.3h5.2v3.4H5.4z" fill="currentColor" stroke="none"/>',
    calendar: '<rect x="4" y="5.4" width="16" height="15" rx="3"/><path d="M4 10.2h16M8.4 3.4v4M15.6 3.4v4"/>',
    plus: '<path d="M12 5.2v13.6M5.2 12h13.6"/>',
    minus: '<path d="M5.2 12h13.6"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    grip: '<path d="M14.8 4.5h4.7v4.7M19.5 4.5l-5.4 5.4M9.2 19.5H4.5v-4.7M4.5 19.5l5.4-5.4"/>',
    play: '<path d="M8.6 5.6l9.9 6.4-9.9 6.4z" fill="currentColor" stroke="none"/>',
    pause: '<path d="M8.7 5.5v13M15.3 5.5v13"/>',
    prev: '<path d="M18.3 5.9l-8.9 6.1 8.9 6.1z" fill="currentColor" stroke="none"/><path d="M6.1 5.5v13"/>',
    next: '<path d="M5.7 5.9l8.9 6.1-8.9 6.1z" fill="currentColor" stroke="none"/><path d="M17.9 5.5v13"/>',
    refresh: '<path d="M20.2 8.2A8.4 8.4 0 1 0 20.5 14"/><path d="M20.5 4.7v3.9h-3.9"/>',
    grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
    signal: '<path d="M4.2 18.8v-3.1M9.4 18.8v-6.2M14.6 18.8V9.5M19.8 18.8V5.2"/>',
    phone: '<rect x="6.2" y="2.8" width="11.6" height="18.4" rx="2.7"/><path d="M9.6 5.4h4.8M10.7 18h2.6"/><path d="M9.2 10.2c1.8 2.7 3.7 4.5 6.2 5.8" opacity=".55"/>'
  };

  function ico(name, cls) {
    var body = ICONS[name] || ICONS.plus;
    return '<svg class="' + (cls || '') + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      body + '</svg>';
  }

  function dotHTML(cls) {
    return '<i class="dot ' + (cls || '') + '"></i>';
  }

  function statusHTML(text, cls, dotCls) {
    return '<span class="status ' + (cls || '') + '">' + (dotCls ? dotHTML(dotCls) : '') +
      esc(text) + '</span>';
  }

  function headHTML(icon, kicker, metaHTML) {
    return '<div class="head">' + ico(icon, 'ic') +
      '<span class="kicker">' + esc(kicker) + '</span>' +
      (metaHTML ? '<span class="hmeta">' + metaHTML + '</span>' : '') +
      '</div>';
  }

  function metricHTML(label, valueHTML) {
    return '<div class="metric"><span class="mlabel">' + esc(label) + '</span>' +
      '<span class="mval">' + valueHTML + '</span></div>';
  }

  function sparkSVG(values) {
    var vals = (Array.isArray(values) ? values : []).slice(-40)
      .map(function (v) { return num(v); })
      .filter(function (v) { return v != null; });
    if (vals.length < 2) return '';
    var W = 100, H = 24, PAD = 2;
    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    var range = Math.max(1, hi - lo);
    var d = [];
    var last = null;
    for (var i = 0; i < vals.length; i++) {
      var x = (i / (vals.length - 1)) * W;
      var y = H - PAD - ((vals[i] - lo) / range) * (H - PAD * 2);
      d.push((i ? 'L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(1));
      last = [x, y];
    }
    return '<svg class="spark" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<path d="' + d.join(' ') + '" fill="none" stroke="currentColor" stroke-width="1.4" ' +
      'stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>' +
      '<circle cx="' + last[0].toFixed(1) + '" cy="' + last[1].toFixed(1) + '" r="1.6" fill="currentColor"/>' +
      '</svg>';
  }

  // ------------------------------------------------------------------------
  // State: mock data, normalisation, merge, polling
  // ------------------------------------------------------------------------
  var state = null;
  var usingMock = true;
  var connMode = 'demo';
  var fetchFails = 0;
  var lastStateSig = '';
  var stateTimer = null;
  var simEnabled = true;

  var pendingMaster = null;   // optimistic volume override until the next state
  var pendingMuted = null;
  var refreshUI = {
    pending: false, seq: 0, notice: '', tone: '',
    timeout: null, noticeTimer: null
  };
  var simQueryUI = {
    pending: false, seq: 0, notice: '', tone: '',
    timeout: null, noticeTimer: null
  };

  function makeHist(base, amp, count) {
    var arr = [];
    for (var i = 0; i < count; i++) {
      arr.push(clamp(base + Math.sin(i / 3.1) * amp + Math.sin(i / 7.7) * amp * 0.4, 0, 100));
    }
    return arr;
  }

  function makeMockState() {
    var now = new Date();
    var today = (now.getMonth() + 1) + '月' + now.getDate() + '日';
    return {
      weather: {
        city: '杭州', desc: '晴', temp: 11, temp_max: 13, temp_min: 7, aqi: 40,
        feels: null, humidity: 68, wind: 2.5, rain_prob: null,
        updated: fmtHM(now), offline: false, weather_source: '中国天气网'
      },
      balance: {
        balance_total: 14.51, balance_currency: 'CNY', balance_delta: 1.4,
        balance_updated: '09:24', balance_available: true,
        balance_granted: 12, balance_topped: 2.51, balance_note: '读取中…',
        balance_ok: true, balance_interval: 5
      },
      sim: {
        enabled: true, available: true, connected: true,
        carrier: 'China Telecom', carrier_label: '中国电信', network_type: 'LTE',
        sub_network_type: 'FDD_LTE', signal_bars: 5, signal_max: 5, rsrp: -95,
        monthly_rx_bytes: 4079665331, monthly_tx_bytes: 3215694228,
        monthly_used_gb: 6.8, session_seconds: 13993,
        download_bps: 137845, upload_bps: 81430,
        plan_total_gb: 110, plan_remaining_gb: 84.35, plan_used_gb: 25.65,
        plan_remaining_percent: 76.7, balance_amount: 8.31, monthly_spend: 63.71,
        balance_updated: '15:00', plan_updated: '15:00',
        updated_at: fmtHM(now) + ':20', stale: false, error: '',
        query: { running: false, seq: 0, ok: null, message: '' }
      },
      system: {
        cpu: 93, mem_pct: 89, disk_pct: 77,
        mem_used_gb: 14.2, mem_total_gb: 16, disk_used_gb: 456, disk_total_gb: 592,
        disk_name: 'C:',
        cpu_history: makeHist(93, 7, 40),
        mem_history: makeHist(89, 3, 40),
        disk_history: makeHist(77, 1, 40)
      },
      volume: {
        device: 'HUAWEI FreeBuds 6i', master: 0.6, muted: false,
        sessions: [
          { pid: 4021, name: 'Microsoft Edge', volume: 0.30 },
          { pid: 8820, name: 'QQ音乐', volume: 0.38 },
          { pid: 7331, name: 'Element', volume: 0.30 },
          { pid: 5127, name: '微信', volume: 0.30 }
        ]
      },
      media: {
        title: 'Midnight City', artist: 'M83', album: 'Midnight City (Remix EP)',
        status: 'Playing', position: 62, duration: 224, app: 'Spotify'
      },
      battery: [
        { name: 'HUAWEI FreeBuds 6i', percent: 60, left: 62, right: 58, estimate: '约 5h' }
      ],
      calendar: {
        today: today,
        events: [
          { when: '14:00', title: '设计评审' },
          { when: '19:30', title: '健身' }
        ],
        error: '', name: '我的日历'
      }
    };
  }

  var SECTIONS = {
    weather: ['city', 'desc', 'temp', 'temp_max', 'temp_min', 'aqi', 'feels', 'humidity',
      'wind', 'rain_prob', 'updated', 'offline', 'weather_source', 'code', 'kind'],
    balance: ['balance_total', 'balance_currency', 'balance_delta', 'balance_updated',
      'balance_available', 'balance_granted', 'balance_topped', 'balance_note',
      'balance_ok', 'balance_interval'],
    system: ['cpu', 'mem_pct', 'disk_pct', 'mem_used_gb', 'mem_total_gb', 'disk_used_gb',
      'disk_total_gb', 'disk_name', 'cpu_history', 'mem_history', 'disk_history'],
    volume: ['device', 'master', 'muted', 'masterMuted', 'sessions'],
    media: ['title', 'artist', 'album', 'status', 'position', 'duration', 'app', 'lyric', 'error'],
    calendar: ['today', 'events', 'error', 'name'],
    sim: []
  };

  /* Accepts both a nested document ({weather:{...}, volume:{...}, ...}) and the
     flat cards.py snapshot (weather/balance/system keys at top level), plus the
     optional {state:{...}} / {extra:{...}} wrappers of the old renderer. */
  function normalizeState(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    var src = raw;
    if (src.state && typeof src.state === 'object' && !Array.isArray(src.state)) {
      src = Object.assign({}, src.state, src);
    }
    if (src.extra && typeof src.extra === 'object' && !Array.isArray(src.extra)) {
      ['volume', 'media', 'battery', 'calendar'].forEach(function (k) {
        if (src.extra[k] !== undefined && src[k] === undefined) src[k] = src.extra[k];
      });
    }

    var out = {};
    Object.keys(SECTIONS).forEach(function (name) {
      var keys = SECTIONS[name];
      var merged = {};
      keys.forEach(function (k) {
        if (src[k] !== undefined) merged[k] = src[k];
      });
      var nested = src[name];
      if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
        Object.assign(merged, nested);
      }
      if (Object.keys(merged).length) out[name] = merged;
    });

    var bat = src.battery;
    if (bat === undefined && Array.isArray(src.devices)) bat = src.devices;
    if (bat !== undefined) {
      out.battery = Array.isArray(bat) ? bat
        : (bat && typeof bat === 'object' && Array.isArray(bat.devices) ? bat.devices : []);
    }

    var sc = num(src.scale);
    if (sc != null) out.scale = sc;
    if (src.refresh && typeof src.refresh === 'object' && !Array.isArray(src.refresh)) {
      out.refresh = {
        running: !!src.refresh.running,
        seq: num(src.refresh.seq) || 0,
        started_at: num(src.refresh.started_at),
        finished_at: num(src.refresh.finished_at),
        ok: src.refresh.ok === true || src.refresh.ok === false ? src.refresh.ok : null,
        message: String(src.refresh.message || '')
      };
    }
    return Object.keys(out).length ? out : null;
  }

  function mergeState(norm) {
    if (!norm) return false;
    ['weather', 'balance', 'system', 'volume', 'media', 'calendar', 'sim'].forEach(function (name) {
      if (norm[name] && typeof norm[name] === 'object') {
        state[name] = Object.assign({}, state[name] || {}, norm[name]);
      }
    });
    if (norm.battery !== undefined) state.battery = norm.battery;
    if (norm.refresh) state.refresh = Object.assign({}, state.refresh || {}, norm.refresh);
    return true;
  }

  function getJSON(url, timeoutMs) {
    var ms = timeoutMs || 900;
    var ctrl = null, timer = null;
    try {
      if (typeof AbortController !== 'undefined') {
        ctrl = new AbortController();
        timer = setTimeout(function () {
          try { ctrl.abort(); } catch (e) { /* ignore */ }
        }, ms);
      }
      return fetch(url, {
        method: 'GET',
        cache: 'no-store',
        signal: ctrl ? ctrl.signal : undefined
      }).then(function (res) {
        if (timer) clearTimeout(timer);
        if (!res || !res.ok) return null;
        return res.json().catch(function () { return null; });
      }).catch(function () {
        if (timer) clearTimeout(timer);
        return null;
      });
    } catch (e) {
      if (timer) clearTimeout(timer);
      return Promise.resolve(null);
    }
  }

  function postJSON(url, payload) {
    try {
      var p = fetch(url, {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (p && typeof p.catch === 'function') p.catch(function () {});
      return p;
    } catch (e) {
      return null;
    }
  }

  function applyActionState(payload, data) {
    if (!data || data.ok === false || !state || !state.volume) return;
    var type = payload && payload.type;
    if (type === 'volume_step' || type === 'volapp') {
      var value = num(data.volume);
      if (value == null) return;
      if (data.target === 'app' && data.pid != null) {
        var pid = Number(data.pid);
        var rows = state.volume.sessions || [];
        for (var i = 0; i < rows.length; i++) {
          if (Number(rows[i].pid) === pid) rows[i].volume = clamp(value, 0, 1);
        }
      } else {
        state.volume.master = clamp(value, 0, 1);
        pendingMaster = state.volume.master;
      }
      renderIfChanged(true);
      return;
    }
    if (type === 'volume_mute' && typeof data.muted === 'boolean') {
      state.volume.muted = data.muted;
      state.volume.masterMuted = data.muted;
      pendingMuted = data.muted;
      renderIfChanged(true);
    }
  }

  function postAction(payload) {
    // persistence/action endpoints only exist in bridge mode (http/https);
    // the static file:// demo deliberately has no network side effects
    if (!httpBridge) return null;
    var request = postJSON(API.action, payload);
    if (!request || typeof request.then !== 'function') return request;
    request.then(function (response) {
      if (!response || !response.ok) return null;
      return response.json();
    }).then(function (data) {
      applyActionState(payload, data);
    }).catch(function () { /* the next /state poll is authoritative */ });
    return request;
  }

  function setConn(mode) {
    connMode = mode;
    if (!badgeEl || !badgeTextEl) return;
    if (mode === 'live') { badgeEl.hidden = true; return; }
    badgeEl.hidden = false;
    badgeTextEl.textContent = mode === 'stale'
      ? '连接中断 · 显示最后数据'
      : '演示数据 · 未连接 /state';
  }

  function clearRefreshTimers() {
    if (refreshUI.timeout) clearTimeout(refreshUI.timeout);
    if (refreshUI.noticeTimer) clearTimeout(refreshUI.noticeTimer);
    refreshUI.timeout = null;
    refreshUI.noticeTimer = null;
  }

  function finishBalanceRefresh(ok, message) {
    if (!refreshUI.pending && refreshUI.notice) return;
    clearRefreshTimers();
    refreshUI.pending = false;
    refreshUI.seq = 0;
    refreshUI.notice = ok ? '已刷新' : '刷新失败';
    refreshUI.tone = ok ? 'good' : 'bad';
    if (!cards.balance) return;
    renderCard('balance');
    refreshUI.noticeTimer = setTimeout(function () {
      refreshUI.notice = '';
      refreshUI.tone = '';
      refreshUI.noticeTimer = null;
      if (cards.balance) renderCard('balance');
    }, 3200);
  }

  function observeBalanceRefresh() {
    if (!refreshUI.pending || usingMock) return;
    var r = state && state.refresh;
    if (!r || r.running) return;
    if (refreshUI.seq && num(r.seq) >= refreshUI.seq) {
      finishBalanceRefresh(r.ok === true, r.message);
    }
  }

  function beginBalanceRefresh() {
    if (refreshUI.pending) return;
    clearRefreshTimers();
    refreshUI.pending = true;
    refreshUI.seq = 0;
    refreshUI.notice = '';
    refreshUI.tone = '';
    if (cards.balance) renderCard('balance');

    // The static review page has no bridge. Keep the button useful there by
    // finishing with a local, honest "refreshed" acknowledgement.
    if (usingMock) {
      refreshUI.timeout = setTimeout(function () {
        finishBalanceRefresh(true, '');
      }, 680);
      return;
    }

    var request = postJSON(API.action, { type: 'refresh', target: 'balance' });
    if (!request || typeof request.then !== 'function') {
      finishBalanceRefresh(false, '');
      return;
    }
    refreshUI.timeout = setTimeout(function () {
      if (refreshUI.pending) finishBalanceRefresh(false, '');
    }, 15000);
    request.then(function (response) {
      if (!response || !response.ok) throw new Error('refresh request failed');
      return response.json();
    }).then(function (data) {
      if (!data || data.ok === false) throw new Error((data && data.error) || 'refresh failed');
      refreshUI.seq = num(data.seq) || 0;
      observeBalanceRefresh();
    }).catch(function () {
      if (refreshUI.pending) finishBalanceRefresh(false, '');
    });
  }

  function clearSimQueryTimers() {
    if (simQueryUI.timeout) clearTimeout(simQueryUI.timeout);
    if (simQueryUI.noticeTimer) clearTimeout(simQueryUI.noticeTimer);
    simQueryUI.timeout = null;
    simQueryUI.noticeTimer = null;
  }

  function renderSimCards() {
    if (cards.sim) renderCard('sim');
    if (cards.mobile) renderCard('mobile');
  }

  function finishSimQuery(ok, detail, notice) {
    if (!simQueryUI.pending && simQueryUI.notice) return;
    clearSimQueryTimers();
    simQueryUI.pending = false;
    simQueryUI.seq = 0;
    simQueryUI.notice = notice || (ok ? '已更新' : '查询失败');
    simQueryUI.tone = ok ? 'good' : 'bad';
    simQueryUI.detail = detail || '';
    renderSimCards();
    simQueryUI.noticeTimer = setTimeout(function () {
      simQueryUI.notice = '';
      simQueryUI.tone = '';
      simQueryUI.detail = '';
      simQueryUI.noticeTimer = null;
      renderSimCards();
    }, 4200);
  }

  function observeSimQuery() {
    var q = state && state.sim && state.sim.query;
    if (!q) return;
    if (q.running) {
      if (!simQueryUI.pending) {
        simQueryUI.pending = true;
        simQueryUI.seq = num(q.seq) || 0;
        simQueryUI.notice = '';
        simQueryUI.tone = '';
        renderSimCards();
      }
      return;
    }
    if (simQueryUI.pending && num(q.seq) && num(q.seq) >= (simQueryUI.seq || 0)) {
      var denied = !q.ok && /拒绝|未接受/.test(String(q.message || ''));
      finishSimQuery(q.ok === true, q.message || '', q.ok === true ? '已更新' : (denied ? '暂被拒发' : '查询失败'));
    }
  }

  function beginSimQuery() {
    if (simQueryUI.pending) return;
    var current = state && state.sim;
    if (current && current.query && current.query.running) {
      observeSimQuery();
      return;
    }
    clearSimQueryTimers();
    simQueryUI.pending = true;
    simQueryUI.seq = 0;
    simQueryUI.notice = '';
    simQueryUI.tone = '';
    simQueryUI.detail = '';
    renderSimCards();

    if (usingMock) {
      simQueryUI.timeout = setTimeout(function () {
        finishSimQuery(true, '', '已更新');
      }, 720);
      return;
    }

    var request = postJSON(API.action, { type: 'sim_refresh' });
    if (!request || typeof request.then !== 'function') {
      finishSimQuery(false, '本地桥接不可用', '查询失败');
      return;
    }
    simQueryUI.timeout = setTimeout(function () {
      if (simQueryUI.pending) finishSimQuery(false, '运营商回复超时', '查询失败');
    }, 70000);
    request.then(function (response) {
      return response && response.json ? response.json() : null;
    }).then(function (data) {
      if (!data || data.ok === false) throw new Error((data && data.error) || '查询启动失败');
      simQueryUI.seq = num(data.seq) || 0;
      if (data.started === false) {
        if (data.already_running) {
          observeSimQuery();
          return;
        }
        finishSimQuery(true, data.message || '', '稍后再查');
        return;
      }
      observeSimQuery();
    }).catch(function (error) {
      if (simQueryUI.pending) {
        finishSimQuery(false, error && error.message ? error.message : '', '查询失败');
      }
    });
  }

  function renderIfChanged(force) {
    var sig = JSON.stringify(state);
    if (!force && sig === lastStateSig) return;
    lastStateSig = sig;
    renderAll();
  }

  /* Demo only: nudge the mock values so the layout feels alive when the page
     is opened without the host. Never runs once /state has answered. */
  function simulateDemo() {
    if (!simEnabled || !usingMock || !state) return;
    var t = performance.now() / 1000;
    var s = state.system || {};
    s.cpu = clamp(93 + Math.sin(t / 3.2) * 4.5 + Math.random() * 1.6, 0, 100);
    s.mem_pct = clamp(89 + Math.sin(t / 5.1) * 1.4, 0, 100);
    s.disk_pct = clamp(77 + Math.sin(t / 9.3) * 0.4, 0, 100);
    pushHist(s.cpu_history, s.cpu);
    pushHist(s.mem_history, s.mem_pct);
    pushHist(s.disk_history, s.disk_pct);
    var m = state.media || {};
    if (mediaKind(m.status) === 'playing' && num(m.duration) > 0) {
      m.position = (num(m.position) + 1) % num(m.duration);
    }
    var w = state.weather || {};
    w.updated = fmtHM(new Date());
  }

  function pushHist(arr, value) {
    if (!Array.isArray(arr)) return;
    arr.push(value);
    while (arr.length > 40) arr.shift();
  }

  async function pollState() {
    var raw = await getJSON(API.state, 900);
    if (raw) {
      var norm = normalizeState(raw);
      if (norm) {
        fetchFails = 0;
        usingMock = false;
        if (!pointerBusy) {
          pendingMaster = null;
          pendingMuted = null;
        }
        mergeState(norm);
        syncMediaClock();
        observeBalanceRefresh();
        observeSimQuery();
        setConn('live');
        if (norm.scale) considerStateScale(norm.scale);
        ensureLyrics();
        renderIfChanged();
      }
    } else {
      fetchFails++;
      if (usingMock) {
        setConn('demo');
        simulateDemo();
        renderIfChanged();
      } else {
        setConn(fetchFails >= 2 ? 'stale' : 'live');
      }
    }
    stateTimer = setTimeout(pollState, 700);
  }

  // ------------------------------------------------------------------------
  // Scale / metrics / CSS variables
  // ------------------------------------------------------------------------
  var scale = SCALE_DEFAULT;
  var M = null;
  var scaleFromLayout = false;
  var scaleFromStateApplied = false;

  function computeMetrics(s) {
    var k = s / SCALE_DEFAULT;
    function t(base, min, max) {
      return Math.min(max, Math.max(min, Math.round(base * k * 10) / 10));
    }
    return {
      scale: s,
      tileW: Math.max(1, Math.round(BASE_TILE_W * s)),
      tileH: Math.max(1, Math.round(BASE_TILE_H * s)),
      gap: Math.max(2, Math.round(BASE_GAP * s)),
      radius: t(18, 15, 24),
      radiusIn: t(11, 9, 16),
      pad: t(11.5, 10, 19),
      gapIn: t(4, 3.5, 8),
      fsKicker: t(10.5, 10, 13),
      fsLabel: t(9.4, 9.2, 12),
      fsMicro: t(8.2, 8.1, 10.5),
      fsBody: t(10.5, 9.8, 13),
      fsValue: t(12.2, 11.2, 15),
      fsValueLg: t(13.2, 11.8, 16),
      fsHero: t(22.5, 20.5, 28),
      fsHeroMd: t(24, 21, 30),
      fsHeroLg: t(27, 22, 32),
      fsHeroXl: t(28, 23, 34),
      icon: t(15.5, 13.5, 20),
      hit: Math.max(26, Math.round(46 * s)),
      artW: t(40, 32, 52),
      artH: t(42, 34, 56)
    };
  }

  function applyCssVars() {
    var set = function (name, value) { docEl.style.setProperty(name, value); };
    set('--scale', String(scale));
    set('--radius', M.radius + 'px');
    set('--radius-in', M.radiusIn + 'px');
    set('--pad', M.pad + 'px');
    set('--gap', M.gapIn + 'px');
    set('--fs-kicker', M.fsKicker + 'px');
    set('--fs-label', M.fsLabel + 'px');
    set('--fs-micro', M.fsMicro + 'px');
    set('--fs-body', M.fsBody + 'px');
    set('--fs-value', M.fsValue + 'px');
    set('--fs-value-lg', M.fsValueLg + 'px');
    set('--fs-hero', M.fsHero + 'px');
    set('--fs-hero-md', M.fsHeroMd + 'px');
    set('--fs-hero-lg', M.fsHeroLg + 'px');
    set('--fs-hero-xl', M.fsHeroXl + 'px');
    set('--icon', M.icon + 'px');
    set('--hit', M.hit + 'px');
    set('--art-w', M.artW + 'px');
    set('--art-h', M.artH + 'px');
  }

  function setScale(next) {
    var s = clamp(num(next) == null ? SCALE_DEFAULT : num(next), SCALE_MIN, SCALE_MAX);
    if (M && Math.abs(s - scale) < 0.0005) return false;
    scale = s;
    M = computeMetrics(s);
    applyCssVars();
    return true;
  }

  // NOTE: SCALE_MIN is kept at 0.5; the compact tier is tuned for 0.55.
  function considerStateScale(s) {
    if (layoutLocked || scaleFromLayout || scaleFromStateApplied) return;
    if (Math.abs(s - scale) < 0.001) return;
    scaleFromStateApplied = true;
    setScale(s);
    layout = defaultLayout();
    applyLayout(layout);
    renderAll();
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  // ------------------------------------------------------------------------
  // Card elements + layout
  // ------------------------------------------------------------------------
  var cards = {};       // key -> {el, span, visible, x, y, w, h}
  var addPos = { x: 0, y: 0 };
  var layout = null;
  var layoutLocked = false;
  var layoutTries = 0;
  var zTop = 20;
  var pointerBusy = false;

  // v7: fixed-size mode vs free-size mode. Both modes keep their own layout.
  var sizeMode = 'fixed';
  var modeStore = { fixed: null, free: null };
  var layoutSavePending = null;
  var layoutSaveInFlight = false;
  var LOCAL_LAYOUT_KEY = 'lumen.widget.layout.v10';
  var GUIDES = 6;                // snap distance in CSS px
  var MIN_FREE_W = 108;          // content stays readable while resizing
  var MIN_FREE_H = 82;
  var activeGuideRects = [];     // [{kind:'v'|'h', pos, from, to, grid?}]
  var guideSession = null;
  var resizeInteractables = {};

  // v8: hideable add tile + lyrics
  var addVisible = true;
  var showLyrics = true;
  var lyrics = { key: '', loading: false, error: '', lines: [], synced: false, source: '' };
  var lyricsToken = 0;
  var lyricsTimer = null;
  var lyricsTickTimer = null;
  var mediaClock = { key: '', base: 0, at: 0, playing: false };
  var lastRenderedLyricIndex = -2;
  var renderMeta = { free: false, w: 0, h: 0, key: '' };

  function sizeForSpan(span) {
    return {
      w: span[0] * M.tileW + (span[0] - 1) * M.gap,
      h: span[1] * M.tileH + (span[1] - 1) * M.gap
    };
  }

  function nearestSpan(w, h) {
    var order = [[1, 1], [1, 2], [2, 1]];
    var best = order[0], bestD = Infinity;
    order.forEach(function (span) {
      var size = sizeForSpan(span);
      var d = Math.abs(size.w - w) + Math.abs(size.h - h) * 1.15;
      if (d < bestD) { bestD = d; best = span; }
    });
    return best.slice();
  }

  function templateSpanFor(c) {
    if (sizeMode === 'fixed') return c.span.slice();
    var ratio = c.w / Math.max(1, M.tileW);
    var vratio = c.h / Math.max(1, M.tileH);
    if (ratio >= 1.62 || (c.w >= c.h * 1.55 && vratio < 1.5)) return [2, 1];
    if (vratio >= 1.55 || (c.h >= c.w * 1.35 && ratio < 1.35)) return [1, 2];
    return [1, 1];
  }

  function defaultLayout() {
    var cols = 6;
    var margin = Math.max(10, Math.round(20 * scale));
    var groupW = cols * M.tileW + (cols - 1) * M.gap;
    var x0 = Math.max(margin, Math.round(innerWidth - groupW - margin));
    var y0 = margin;
    function place(col, row) {
      return { x: x0 + col * (M.tileW + M.gap), y: y0 + row * (M.tileH + M.gap) };
    }
    var outCards = {};
    CARD_KEYS.forEach(function (key) {
      var g = GRID_POS[key];
      var span = DEFAULT_SPANS[key].slice();
      var p = place(g[0], g[1]);
      outCards[key] = { x: p.x, y: p.y, span: span, visible: true };
    });
    var add = place(ADD_GRID[0], ADD_GRID[1]);
    return { scale: round3(scale), cards: outCards, add: { x: add.x, y: add.y } };
  }

  function buildCards() {
    CARD_KEYS.forEach(function (key) {
      var el = document.createElement('article');
      el.className = 'card';
      el.dataset.key = key;
      el.dataset.span = '1x1';
      el.dataset.sizeMode = sizeMode;
      el.setAttribute('aria-label', CARD_META[key].title);
      el.innerHTML = '<div class="card-body"></div>' +
        '<button class="grip" data-act="span" data-key="' + key + '" ' +
        'aria-label="切换卡片大小" title="切换大小（1×1 → 1×2 → 2×1）">' + ico('grip') + '</button>' +
        '<span class="rh rh-nw" data-rh="nw"></span><span class="rh rh-n" data-rh="n"></span>' +
        '<span class="rh rh-ne" data-rh="ne"></span><span class="rh rh-e" data-rh="e"></span>' +
        '<span class="rh rh-se" data-rh="se"></span><span class="rh rh-s" data-rh="s"></span>' +
        '<span class="rh rh-sw" data-rh="sw"></span><span class="rh rh-w" data-rh="w"></span>';
      stageEl.appendChild(el);
      cards[key] = {
        el: el,
        span: DEFAULT_SPANS[key].slice(),
        visible: true,
        x: 0, y: 0, w: 0, h: 0
      };
    });
  }

  function applyCardGeometry(key) {
    var c = cards[key];
    if (!c) return;
    if (sizeMode === 'free') {
      c.w = clamp(Math.round(c.w || sizeForSpan(c.span).w), MIN_FREE_W,
        Math.max(MIN_FREE_W, innerWidth));
      c.h = clamp(Math.round(c.h || sizeForSpan(c.span).h), MIN_FREE_H,
        Math.max(MIN_FREE_H, innerHeight));
      c.x = clamp(Math.round(c.x), 0, Math.max(0, innerWidth - c.w));
      c.y = clamp(Math.round(c.y), 0, Math.max(0, innerHeight - c.h));
      c.el.style.width = c.w + 'px';
      c.el.style.height = c.h + 'px';
      c.el.dataset.span = templateSpanFor(c).join('x');
    } else {
      var size = sizeForSpan(c.span);
      c.w = size.w;
      c.h = size.h;
      c.el.style.width = size.w + 'px';
      c.el.style.height = size.h + 'px';
      c.el.dataset.span = c.span[0] + 'x' + c.span[1];
    }
    c.el.style.left = Math.round(c.x) + 'px';
    c.el.style.top = Math.round(c.y) + 'px';
    c.el.dataset.sizeMode = sizeMode;
  }

  function applySizeModeAttr() {
    if (stageEl) stageEl.dataset.sizeMode = sizeMode;
    CARD_KEYS.forEach(function (key) {
      if (cards[key]) cards[key].el.dataset.sizeMode = sizeMode;
    });
  }

  function applyAddGeometry() {
    addTile.style.width = M.tileW + 'px';
    addTile.style.height = M.tileH + 'px';
    addTile.style.left = Math.round(addPos.x) + 'px';
    addTile.style.top = Math.round(addPos.y) + 'px';
  }

  function applyAddVisibility() {
    if (addTile) addTile.hidden = !addVisible;
    if (edgeAdd) edgeAdd.hidden = addVisible;
  }

  function toggleAddVisible() {
    addVisible = !addVisible;
    applyAddVisibility();
    syncModeStore();
    saveLayout();
    if (panelOpen) { renderPanel(); positionPanel(); }
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function normSpan(v) {
    var w = null, h = null;
    if (Array.isArray(v) && v.length >= 2) { w = Math.round(num(v[0])); h = Math.round(num(v[1])); }
    else if (v && typeof v === 'object') { w = Math.round(num(v.w)); h = Math.round(num(v.h)); }
    else if (typeof v === 'string') {
      var m = v.match(/^(\d+)\s*[x×]\s*(\d+)$/i);
      if (m) { w = Number(m[1]); h = Number(m[2]); }
    }
    if ((w === 1 && h === 1) || (w === 1 && h === 2) || (w === 2 && h === 1)) return [w, h];
    return null;
  }

  function normalizeModeSnapshot(raw) {
    if (!raw || typeof raw !== 'object' || !raw.cards || typeof raw.cards !== 'object') return null;
    var out = { cards: {}, add: null };
    CARD_KEYS.forEach(function (key) {
      var e = raw.cards[key];
      if (!e || typeof e !== 'object') return;
      var x = num(e.x), y = num(e.y);
      if (x == null || y == null) return;
      out.cards[key] = {
        x: x, y: y,
        w: num(e.w), h: num(e.h),
        span: normSpan(e.span) || DEFAULT_SPANS[key].slice(),
        visible: e.visible !== false
      };
    });
    if (raw.add && typeof raw.add === 'object') {
      out.add = { x: num(raw.add.x), y: num(raw.add.y) };
    }
    return Object.keys(out.cards).length ? out : null;
  }

  function normalizeLayout(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    var out = { scale: null, cards: {}, add: null, mode: 'fixed', layouts: {} };
    if (raw.mode === 'free' || raw.mode === 'fixed') out.mode = raw.mode;
    if (raw.layouts && typeof raw.layouts === 'object') {
      out.layouts.fixed = normalizeModeSnapshot(raw.layouts.fixed);
      out.layouts.free = normalizeModeSnapshot(raw.layouts.free);
    }
    var s = num(raw.scale);
    if (s != null && s >= SCALE_MIN && s <= SCALE_MAX) out.scale = s;
    var hidden = Array.isArray(raw.hidden) ? raw.hidden : [];
    var positions = (raw.positions && typeof raw.positions === 'object') ? raw.positions : {};
    var spans = (raw.spans && typeof raw.spans === 'object') ? raw.spans : {};
    /* the shipped config.json nests these under "cards" — accept that too */
    var cfg = (raw.cards && typeof raw.cards === 'object' && !Array.isArray(raw.cards)) ? raw.cards : null;
    if (cfg) {
      if (cfg.positions && typeof cfg.positions === 'object') positions = cfg.positions;
      if (cfg.spans && typeof cfg.spans === 'object') spans = cfg.spans;
      if (Array.isArray(cfg.hidden)) hidden = cfg.hidden;
    }

    if (Array.isArray(raw.cards)) {
      raw.cards.forEach(function (item) {
        if (!item || typeof item !== 'object') return;
        var key = item.id || item.key;
        if (CARD_KEYS.indexOf(key) < 0) return;
        var x = num(item.x), y = num(item.y);
        out.cards[key] = {
          x: x == null ? 0 : x,
          y: y == null ? 0 : y,
          w: num(item.w), h: num(item.h),
          span: normSpan(item.span) || DEFAULT_SPANS[key].slice(),
          visible: item.visible !== false
        };
      });
    } else {
      var src = (raw.cards && typeof raw.cards === 'object') ? raw.cards : {};
      CARD_KEYS.forEach(function (key) {
        var entry = src[key];
        var e = null;
        if (entry && typeof entry === 'object') {
          e = {
            x: num(entry.x), y: num(entry.y),
            w: num(entry.w), h: num(entry.h),
            span: normSpan(entry.span) || DEFAULT_SPANS[key].slice(),
            visible: entry.visible !== false
          };
        } else {
          var pos = Array.isArray(positions[key]) ? positions[key] : null;
          if (pos && pos.length >= 2) {
            e = {
              x: num(pos[0]), y: num(pos[1]),
              span: normSpan(spans[key]) || DEFAULT_SPANS[key].slice(),
              visible: hidden.indexOf(key) < 0
            };
          }
        }
        if (e && e.x != null && e.y != null) out.cards[key] = e;
      });
    }

    var add = raw.add || raw.addTile;
    if (add && typeof add === 'object') {
      var ax = num(add.x), ay = num(add.y);
      if (ax != null && ay != null) out.add = { x: ax, y: ay, visible: add.visible !== false };
      else if (add.visible === false) out.add = { visible: false };
    }
    // `hidden` is authoritative even when `cards` wasn't updated in lockstep.
    if (Array.isArray(hidden) && hidden.length) {
      CARD_KEYS.forEach(function (key) {
        if (out.cards[key] && hidden.indexOf(key) >= 0) out.cards[key].visible = false;
      });
    }
    out.showLyrics = raw.showLyrics !== false;
    return (Object.keys(out.cards).length || out.add || out.scale ||
      Object.keys(out.layouts).length) ? out : null;
  }

  function applyLayout(next) {
    if (!next) return;
    var scaleChanged = next.scale && Math.abs(next.scale - scale) > 0.001;
    if (scaleChanged) setScale(next.scale);
    // New card keys are absent from layouts saved by older versions. Always
    // keep a computed fallback so a release that adds cards never stacks them
    // at (0,0), while every existing saved card keeps its exact coordinates.
    var base = defaultLayout();

    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      if (!c) return;
      var entry = (next.cards && next.cards[key]) || (base && base.cards[key]) || null;
      if (!entry) return;
      if (entry.span) c.span = normSpan(entry.span) || c.span;
      c.visible = entry.visible !== false;
      if (entry.w != null) c.w = Math.round(num(entry.w));
      if (entry.h != null) c.h = Math.round(num(entry.h));
      var size = sizeMode === 'free'
        ? { w: c.w || sizeForSpan(c.span).w, h: c.h || sizeForSpan(c.span).h }
        : sizeForSpan(c.span);
      var x = num(entry.x), y = num(entry.y);
      c.x = clamp(x == null ? c.x : x, 0, Math.max(0, innerWidth - size.w));
      c.y = clamp(y == null ? c.y : y, 0, Math.max(0, innerHeight - size.h));
      c.el.classList.toggle('hidden', !c.visible);
      applyCardGeometry(key);
      renderCard(key);
    });

    var addEntry = next.add || (base && base.add) || null;
    if (addEntry) {
      addPos.x = clamp(Math.round(num(addEntry.x) || 0), 0, Math.max(0, innerWidth - M.tileW));
      addPos.y = clamp(Math.round(num(addEntry.y) || 0), 0, Math.max(0, innerHeight - M.tileH));
      if (addEntry.visible === false) addVisible = false;
      else addVisible = true;
    }
    if (next.showLyrics != null) showLyrics = !!next.showLyrics;
    applyAddVisibility();
    applyAddGeometry();
  }

  function snapshotCards() {
    var out = {};
    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      out[key] = {
        x: Math.round(c.x), y: Math.round(c.y),
        w: Math.round(c.w), h: Math.round(c.h),
        span: [c.span[0], c.span[1]],
        visible: !!c.visible
      };
    });
    return {
      cards: out,
      add: { x: Math.round(addPos.x), y: Math.round(addPos.y) },
      addVisible: !!addVisible
    };
  }

  function applySnapshot(snap) {
    if (!snap || !snap.cards) return;
    CARD_KEYS.forEach(function (key) {
      var c = cards[key], e = snap.cards[key];
      if (!c || !e) return;
      c.x = num(e.x) == null ? c.x : num(e.x);
      c.y = num(e.y) == null ? c.y : num(e.y);
      c.w = num(e.w) == null ? c.w : Math.round(num(e.w));
      c.h = num(e.h) == null ? c.h : Math.round(num(e.h));
      if (e.span) c.span = normSpan(e.span) || c.span;
      c.visible = e.visible !== false;
      c.el.classList.toggle('hidden', !c.visible);
      applyCardGeometry(key);
      renderCard(key);
    });
    if (snap.add) {
      addPos.x = clamp(Math.round(num(snap.add.x) || 0), 0, Math.max(0, innerWidth - M.tileW));
      addPos.y = clamp(Math.round(num(snap.add.y) || 0), 0, Math.max(0, innerHeight - M.tileH));
    }
    addVisible = snap.addVisible !== false;
    applyAddVisibility();
    applyAddGeometry();
  }

  function seedFreeLayout() {
    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      c.w = sizeForSpan(c.span).w;
      c.h = sizeForSpan(c.span).h;
      c.x = clamp(Math.round(c.x), 0, Math.max(0, innerWidth - c.w));
      c.y = clamp(Math.round(c.y), 0, Math.max(0, innerHeight - c.h));
      applyCardGeometry(key);
      renderCard(key);
    });
  }

  function seedFixedLayout() {
    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      c.span = nearestSpan(c.w || sizeForSpan(c.span).w, c.h || sizeForSpan(c.span).h);
      var size = sizeForSpan(c.span);
      c.x = clamp(Math.round(c.x), 0, Math.max(0, innerWidth - size.w));
      c.y = clamp(Math.round(c.y), 0, Math.max(0, innerHeight - size.h));
      applyCardGeometry(key);
      renderCard(key);
    });
  }

  function toggleLyrics() {
    showLyrics = !showLyrics;
    syncModeStore();
    saveLayout();
    updateModeUI();
    renderAll();
    if (showLyrics) { lyrics.key = ''; ensureLyrics(); }
    if (panelOpen) { renderPanel(); positionPanel(); }
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function updateModeUI() {
    document.querySelectorAll('[data-act="mode-fixed"],[data-act="mode-free"]').forEach(function (btn) {
      var active = btn.dataset.act === (sizeMode === 'free' ? 'mode-free' : 'mode-fixed');
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    var addBtn = document.querySelector('[data-act="toggle-add"]');
    if (addBtn) addBtn.setAttribute('aria-pressed', addVisible ? 'true' : 'false');
    var lyricBtn = document.querySelector('[data-act="toggle-lyrics"]');
    if (lyricBtn) lyricBtn.setAttribute('aria-pressed', showLyrics ? 'true' : 'false');
    if (modeNoteEl) {
      modeNoteEl.textContent = sizeMode === 'free'
        ? '任意宽高，8 向缩放；自动吸附对齐，Alt 暂时关闭'
        : '固定为 1×1 / 1×2 / 2×1；拖动显示对齐判定线';
    }
  }

  function setSizeMode(next) {
    if (next !== 'free' && next !== 'fixed') return;
    if (next === sizeMode) { updateModeUI(); return; }
    layoutLocked = true;
    modeStore[sizeMode] = snapshotCards();
    sizeMode = next;
    if (modeStore[sizeMode]) {
      applySnapshot(modeStore[sizeMode]);
    } else if (sizeMode === 'free') {
      seedFreeLayout();
    } else {
      seedFixedLayout();
    }
    applySizeModeAttr();
    syncResizeInteractions();
    updateModeUI();
    renderAll();
    saveLayout();
    if (panelOpen) positionPanel();
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function syncModeStore() {
    modeStore[sizeMode] = snapshotCards();
  }

  function layoutSnapshot() {
    var current = snapshotCards();
    modeStore[sizeMode] = current;
    var outCards = {}, positions = {}, spans = {}, hidden = [];
    CARD_KEYS.forEach(function (key) {
      var c = cards[key], e = current.cards[key];
      outCards[key] = {
        x: Math.round(c.x), y: Math.round(c.y),
        w: Math.round(c.w), h: Math.round(c.h),
        span: [c.span[0], c.span[1]], visible: !!c.visible
      };
      positions[key] = [Math.round(c.x), Math.round(c.y)];
      spans[key] = [c.span[0], c.span[1]];
      if (!c.visible) hidden.push(key);
    });
    return {
      scale: round3(scale),
      viewport: { w: innerWidth, h: innerHeight },
      mode: sizeMode,
      layouts: {
        fixed: modeStore.fixed || current,
        free: modeStore.free || null
      },
      cards: outCards,
      positions: positions,
      spans: spans,
      hidden: hidden,
      showLyrics: !!showLyrics,
      add: { x: Math.round(addPos.x), y: Math.round(addPos.y), span: [1, 1], visible: !!addVisible }
    };
  }

  function readLocalLayout() {
    try {
      var raw = localStorage.getItem(LOCAL_LAYOUT_KEY);
      if (!raw) return null;
      var data = JSON.parse(raw);
      return data && typeof data === 'object' ? data : null;
    } catch (e) {
      return null;
    }
  }

  function rememberLocalLayout(payload) {
    try { localStorage.setItem(LOCAL_LAYOUT_KEY, JSON.stringify(payload)); } catch (e) { /* ignore */ }
  }

  function flushLayoutSave() {
    if (layoutSaveInFlight || !layoutSavePending || !httpBridge) return;
    var payload = layoutSavePending;
    layoutSavePending = null;
    layoutSaveInFlight = true;
    var done = function () {
      layoutSaveInFlight = false;
      if (layoutSavePending) flushLayoutSave();
    };
    var request = postJSON(API.layout, payload);
    if (request && typeof request.then === 'function') request.then(done, done);
    else done();
  }

  function saveLayout() {
    var payload = layoutSnapshot();
    layout = { scale: payload.scale, cards: payload.cards, add: payload.add };
    rememberLocalLayout(payload);
    if (!httpBridge) return;
    // Multiple UI actions can fire within one JS tick (mode + hide + resize).
    // Serialize writes so an older request can never overwrite the newest one.
    layoutSavePending = payload;
    flushLayoutSave();
  }

  async function fetchLayoutOnce() {
    if (layoutLocked) return;
    var raw = await getJSON(API.layout, 1200);
    if (layoutLocked) return;
    var local = readLocalLayout();
    var useLocal = !!local && (!raw || raw.saved === false ||
      (!raw.cards && !raw.positions && !raw.mode));
    var source = useLocal ? local : raw;
    if (source) {
      var next = normalizeLayout(source);
      if (next) {
        layoutLocked = true;
        if (next.layouts.fixed) modeStore.fixed = next.layouts.fixed;
        if (next.layouts.free) modeStore.free = next.layouts.free;
        sizeMode = next.mode || 'fixed';
        applySizeModeAttr();
        updateModeUI();
        scaleFromLayout = !!(next.scale && Math.abs(next.scale - scale) > 0.001);
        applyLayout(next);
        if (queryMode) setSizeMode(queryMode);
        syncResizeInteractions();
        renderAll();
        postRegion(panelOpen ? 'full' : 'cards', true);
        if (useLocal) saveLayout();
        return;
      }
    }
    layoutTries++;
    if (layoutTries < 8 && !layoutLocked) setTimeout(fetchLayoutOnce, 700);
  }

  // ------------------------------------------------------------------------
  // Card templates — one kicker, one supporting line, hero, bottom footer
  // ------------------------------------------------------------------------
  function weatherCard(span, d) {
    var w = (d && d.weather) || {};
    var temp = w.temp == null ? '—' : String(w.temp);
    var hero = '<div class="hero-row"><span class="hero lg">' + esc(temp) +
      '<span class="unit">°</span></span></div>';
    var hl = (w.temp_max != null && w.temp_min != null)
      ? esc(String(w.temp_max)) + '° / ' + esc(String(w.temp_min)) + '°'
      : '高低温 —';
    var aqi = aqiInfo(w.aqi);
    var aqiLine = w.aqi == null ? '' :
      '<div class="aqi-row"><span class="status ' + aqi.cls + '">' + dotHTML('') +
      'AQI ' + esc(aqi.value) + ' ' + esc(aqi.word) + '</span>' +
      '<span class="muted">' + esc(w.wind == null ? '' : '风 ' + w.wind) + '</span></div>';
    var updated = w.updated ? w.updated + ' 更新' : '—';
    var foot = '<div class="foot"><span class="status ' + (w.offline ? '' : 'live') + '">' +
      dotHTML(w.offline ? 'warn' : 'good') + esc(w.weather_source || (w.offline ? '离线' : '实时')) +
      '</span><span class="right mono">' + esc(updated) + '</span></div>';
    var metrics = '<div class="metrics">' +
      metricHTML('体感', w.feels == null ? '—' : esc(w.feels + '°')) +
      metricHTML('湿度', w.humidity == null ? '—' : esc(w.humidity + '%')) +
      metricHTML('风', w.wind == null ? '—' : esc(String(w.wind))) +
      metricHTML('降水', w.rain_prob == null ? '—' : esc(w.rain_prob + '%')) +
      '</div>';
    var desc = w.desc ? esc(w.desc) : '';

    if (span[0] === 1 && span[1] === 1) {
      var aqiFoot = w.aqi == null ? foot :
        '<div class="foot"><span class="status ' + aqi.cls + '">' + dotHTML('') +
        'AQI ' + esc(aqi.value) + ' ' + esc(aqi.word) + '</span>' +
        '<span class="right mono">' + esc(w.updated || '—') + '</span></div>';
      return headHTML('sun', w.city || '天气', desc) +
        '<div class="card-main"><div class="wx-top">' + hero +
        '<div class="sub">' + hl + '</div></div></div>' + aqiFoot;
    }
    if (span[0] === 2) {
      return headHTML('sun', w.city || '天气', desc) +
        '<div class="card-main"><div class="wx-wide"><div class="wx-left">' + hero +
        '<div class="sub">' + hl + '</div>' + aqiLine + '</div>' + metrics + '</div></div>' +
        foot;
    }
    return headHTML('sun', w.city || '天气', desc) +
      '<div class="card-main"><div class="wx-top">' + hero +
      '<div class="sub">' + hl + '</div></div>' +
      '<div class="wx-lower">' + aqiLine + '<div class="divider"></div>' + metrics +
      '</div></div>' + foot;
  }

  function balanceCard(span, d) {
    var b = (d && d.balance) || {};
    var avail = b.balance_available !== false;
    var money = fmtMoney(b.balance_total, b.balance_currency);
    var delta = num(b.balance_delta);
    var pill = delta == null ? '' :
      '<span class="pill ' + (delta >= 0 ? '' : 'warn') + '">24h ' +
      (delta >= 0 ? '+' : '−') + Math.abs(delta).toFixed(2) + '</span>';
    var updated = b.balance_updated ? b.balance_updated + ' 更新' : '—';
    var refreshing = refreshUI.pending;
    var refreshButton = '<button class="icon-btn sm refresh-btn' + (refreshing ? ' refreshing' : '') +
      '" data-act="balance-refresh" aria-label="' + (refreshing ? '正在刷新余额' : '立即刷新余额') +
      '" aria-busy="' + (refreshing ? 'true' : 'false') + '" title="' +
      (refreshing ? '正在刷新余额' : '立即刷新余额') + '"' +
      (refreshing ? ' disabled' : '') + '>' + ico('refresh') + '</button>';
    var head = headHTML('wallet', '余额', '<span class="balance-tools"><span class="mono currency">' +
      esc(b.balance_currency || 'CNY') + '</span>' + refreshButton + '</span>');
    var hero = '<div class="hero-row"><span class="hero">' + esc(money) + '</span></div>';
    var note = refreshing ? '正在刷新…' : refreshUI.notice;
    var noteClass = refreshing ? 'accent' : (refreshUI.tone || 'accent');
    var footRight = '<span class="right mono refresh-note ' + noteClass + '">' +
      esc(note || updated) + '</span>';
    var foot = '<div class="foot"><span class="status ' + (avail ? 'live' : '') + '">' +
      dotHTML(avail ? 'good' : 'warn') + (avail ? '可用' : '不可用') +
      '</span>' + footRight + '</div>';
    var top = '<div class="row"><span class="rlabel">充值</span><span class="rval">' +
      esc(fmtMoney(b.balance_topped, b.balance_currency)) + '</span></div>';
    var granted = '<div class="row"><span class="rlabel">赠送</span><span class="rval">' +
      esc(fmtMoney(b.balance_granted, b.balance_currency)) + '</span></div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main"><div class="wx-top">' + hero +
        '<div class="row-line">' + pill + '</div></div></div>' + foot;
    }
    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="bal-wide"><div class="bal-left">' +
        hero + '<div class="row-line">' + pill + '</div></div>' +
        '<div class="rows bal-rows">' + top + granted + '</div></div></div>' + foot;
    }
    return head + '<div class="card-main"><div class="wx-top">' + hero +
      '<div class="row-line">' + pill + '</div></div>' +
      '<div class="bal-lower"><div class="divider"></div>' +
      '<div class="rows">' + top + granted +
      '<div class="row"><span class="rlabel">状态</span><span class="rval ' +
      (avail ? '' : 'warn') + '">' + (avail ? '可用' : '不可用') + '</span></div>' +
      '</div></div></div>' + foot;
  }

  function simQueryBusy() {
    var q = state && state.sim && state.sim.query;
    return simQueryUI.pending || !!(q && q.running);
  }

  function simRefreshButton() {
    var busy = simQueryBusy();
    return '<button class="icon-btn sm refresh-btn sim-refresh-btn' + (busy ? ' refreshing' : '') +
      '" data-act="sim-query" aria-label="' + (busy ? '正在查询运营商' : '查询话费和流量') +
      '" aria-busy="' + (busy ? 'true' : 'false') + '" title="' +
      (busy ? '正在查询，请稍候' : '向运营商查询话费余额和套餐流量') + '"' +
      (busy ? ' disabled' : '') + '>' + ico('refresh') + '</button>';
  }

  function simQueryNote(fallback) {
    var busy = simQueryBusy();
    var text = busy ? '查询中…' : (simQueryUI.notice || fallback || '');
    var tone = busy ? 'accent' : (simQueryUI.tone || 'accent');
    var detail = busy ? '' : (simQueryUI.detail || '');
    return {
      text: text,
      html: '<span class="right mono refresh-note ' + tone + '"' +
        (detail ? ' title="' + esc(detail) + '"' : '') + '>' + esc(text) + '</span>'
    };
  }

  function simCard(span, d) {
    var s = (d && d.sim) || {};
    var available = s.available === true;
    var connected = s.connected === true;
    var remaining = num(s.plan_remaining_gb);
    var total = num(s.plan_total_gb);
    var usedPlan = num(s.plan_used_gb);
    var measured = num(s.monthly_used_gb);
    var remainPct = num(s.plan_remaining_percent);
    var carrier = s.carrier_label || s.carrier || '蜂窝网络';
    var carrierShort = carrier.replace(/^中国/, '');
    var cached = !available && (remaining != null || measured != null);
    var network = s.network_type || (available ? '在线' : '离线');
    var head = headHTML('signal', 'SIM 流量', simRefreshButton());

    if (!available && remaining == null && measured == null) {
      var errorText = simQueryBusy() ? '正在读取流量…' : (s.error || s.message || '未检测到 SIM 网关');
      return head + '<div class="card-main"><div class="wx-top">' +
        '<div class="hero-row"><span class="hero dim">—</span><span class="unit sim-unit">GB</span></div>' +
        '<div class="sub sim-empty" title="' + esc(errorText) + '">' + esc(errorText) + '</div>' +
        '</div></div><div class="foot"><span class="status">' + dotHTML('warn') +
        '等待 SIM</span><span class="right mono">未连接</span></div>';
    }

    var hasPlan = remaining != null && total != null;
    var value = remaining != null ? remaining : measured;
    var valueClass = remaining != null && remaining < 1 ? 'warn' : '';
    var hero = '<div class="hero-row sim-hero-row"><span class="hero sim-hero ' + valueClass + '">' +
      esc(fmtTraffic(value)) + '</span><span class="unit sim-unit">GB</span></div>';
    var subText = remaining != null
      ? (total != null ? '剩余 · 共 ' + fmtTraffic(total) + ' GB' : '运营商回复剩余流量')
      : '本机本月已用';
    var progress = hasPlan
      ? '<div class="bar dot-end sim-bar ' + (remainPct != null && remainPct < 10 ? 'warn' : '') +
        '"><i style="width:' + barPct(remainPct) + '%"></i></div>'
      : '';
    var signal = signalHTML(s.signal_bars, s.signal_max);
    var note = simQueryNote(cached ? '缓存' : (s.plan_updated || s.updated_at || '—'));
    var foot = '<div class="foot sim-foot"><span class="status sim-carrier ' + (cached ? 'warn' : '') + '" title="' +
      esc(carrier) + '">' + signal + '<span>' + esc(carrierShort) +
      '</span></span>' + note.html + '</div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main"><div class="wx-top sim-top">' + hero +
        '<div class="sub sim-sub">' + esc(subText) + '</div>' + progress +
        '</div></div>' + foot;
    }

    var rows = [
      ['套餐已用', usedPlan == null ? '—' : fmtTraffic(usedPlan) + ' GB'],
      ['套餐余量', remaining == null ? '—' : fmtTraffic(remaining) + ' GB'],
      ['本机月统计', measured == null ? '—' : fmtTraffic(measured) + ' GB']
    ];
    var rowHTML = rows.map(function (row) {
      return '<div class="row"><span class="rlabel">' + esc(row[0]) + '</span>' +
        '<span class="rval">' + esc(row[1]) + '</span></div>';
    }).join('');

    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="sim-wide"><div class="sim-left">' +
        hero + '<div class="sub">' + esc(subText) + '</div>' + progress + '</div>' +
        '<div class="sim-wide-rows">' + rowHTML + '</div></div></div>' + foot;
    }
    return head + '<div class="card-main"><div class="wx-top sim-top">' + hero +
      '<div class="sub sim-sub">' + esc(subText) + '</div>' + progress +
      '</div><div class="sim-lower"><div class="divider"></div><div class="rows compact">' +
      rowHTML + '</div></div></div>' + foot;
  }

  function mobileCard(span, d) {
    var s = (d && d.sim) || {};
    var available = s.available === true;
    var balance = num(s.balance_amount);
    var spend = num(s.monthly_spend);
    var carrier = s.carrier_label || s.carrier || '运营商';
    var head = headHTML('phone', '话费余额', simRefreshButton());
    var money = fmtMoney(balance, 'CNY');
    var hero = '<div class="hero-row"><span class="hero ' + (balance == null ? 'dim' : '') + '">' +
      esc(money) + '</span></div>';
    var subText = spend == null
      ? (available ? '点刷新向运营商查询' : (s.error || '未检测到 SIM 网关'))
      : '本月消费 ' + fmtMoney(spend, 'CNY');
    var tone = balance != null && balance <= 0 ? 'warn' : '';
    var cached = balance != null && !available;
    var note = simQueryNote(cached ? '缓存' : (s.balance_updated ? s.balance_updated + ' 更新' : '待查询'));
    var statusText = balance != null ? (cached ? '上次余额' : '实时余额') : (available ? '尚未查询' : '离线');
    var foot = '<div class="foot"><span class="status ' + (balance != null && !cached ? 'live' : '') + '">' +
      dotHTML(balance != null && !cached ? 'good' : (balance != null || available ? 'warn' : 'bad')) +
      esc(statusText) + '</span>' + note.html + '</div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main"><div class="wx-top mobile-top">' + hero +
        '<div class="sub mobile-sub ' + tone + '" title="' + esc(subText) + '">' +
        esc(subText) + '</div></div></div>' + foot;
    }

    var planRemain = num(s.plan_remaining_gb);
    var rows = [
      ['本月消费', spend == null ? '—' : fmtMoney(spend, 'CNY')],
      ['套餐余量', planRemain == null ? '—' : fmtTraffic(planRemain) + ' GB'],
      ['查询来源', balance == null ? '短信营业厅' : '运营商短信']
    ];
    var rowHTML = rows.map(function (row) {
      return '<div class="row"><span class="rlabel">' + esc(row[0]) + '</span>' +
        '<span class="rval">' + esc(row[1]) + '</span></div>';
    }).join('');
    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="bal-wide"><div class="bal-left">' +
        hero + '<div class="sub">' + esc(subText) + '</div></div>' +
        '<div class="rows bal-rows">' + rowHTML + '</div></div></div>' + foot;
    }
    return head + '<div class="card-main"><div class="wx-top">' + hero +
      '<div class="sub mobile-sub">' + esc(subText) + '</div></div>' +
      '<div class="bal-lower"><div class="divider"></div><div class="rows compact">' +
      rowHTML + '</div></div></div>' + foot;
  }

  function systemCard(span, d) {
    var s = (d && d.system) || {};
    var rows = [
      { label: 'CPU', value: num(s.cpu), hist: s.cpu_history },
      { label: '内存', value: num(s.mem_pct), hist: s.mem_history },
      { label: '磁盘', value: num(s.disk_pct), hist: s.disk_history }
    ];
    var metaParts = [];
    if (s.disk_name) metaParts.push(esc(s.disk_name));
    if (num(s.disk_total_gb) != null) {
      metaParts.push('<span class="mono">' + fmtGB(s.disk_total_gb) + 'G</span>');
    }
    var head = headHTML('cpu', '系统', metaParts.join(' '));
    var histLen = 0;
    rows.forEach(function (r) { if (Array.isArray(r.hist)) histLen = Math.max(histLen, r.hist.length); });
    var memTxt = num(s.mem_used_gb) == null ? '—' : fmtGB(s.mem_used_gb) + 'G';
    var diskTxt = num(s.disk_used_gb) == null ? '—' : fmtGB(s.disk_used_gb) + 'G';
    var foot = '<div class="foot"><span class="mono">采样 ' + histLen + ' 点</span>' +
      '<span class="right mono">内存 ' + esc(memTxt) + '</span></div>';

    function valueTxt(r) {
      return r.value == null ? '—' : Math.round(r.value) + '%';
    }
    function isWarn(r) { return r.value != null && r.value >= 90; }

    if (span[0] === 1 && span[1] === 1) {
      var compact = rows.map(function (r) {
        return '<div class="row-block"><div class="row"><span class="rlabel mono">' +
          esc(r.label) + '</span><span class="rval ' + (isWarn(r) ? 'warn' : '') + '">' +
          esc(valueTxt(r)) + '</span></div><div class="bar thin"><i style="width:' +
          barPct(r.value) + '%"></i></div></div>';
      }).join('');
      return head + '<div class="card-main"><div class="rows compact">' + compact +
        '</div></div><div class="foot"><span class="mono">实时采样</span>' +
        '<span class="right mono">磁盘 ' + esc(diskTxt) + '</span></div>';
    }
    if (span[0] === 2) {
      var cols = rows.map(function (r) {
        return '<div class="sys-col"><div class="row"><span class="rlabel mono">' +
          esc(r.label) + '</span><span class="rval ' + (isWarn(r) ? 'warn' : '') + '">' +
          esc(valueTxt(r)) + '</span></div><div class="bar"><i style="width:' +
          barPct(r.value) + '%"></i></div>' + sparkSVG(r.hist) + '</div>';
      }).join('');
      return head + '<div class="card-main"><div class="sys-cols">' + cols +
        '</div></div>' + foot;
    }
    var blocks = rows.map(function (r) {
      return '<div class="row-block"><div class="row"><span class="rlabel mono">' +
        esc(r.label) + '</span><span class="rval ' + (isWarn(r) ? 'warn' : '') + '">' +
        esc(valueTxt(r)) + '</span></div><div class="bar"><i style="width:' +
        barPct(r.value) + '%"></i></div>' + sparkSVG(r.hist) + '</div>';
    }).join('');
    return head + '<div class="card-main"><div class="rows sys-rows">' + blocks +
      '</div></div>' + foot;
  }

  function volumeCard(span, d) {
    var v = (d && d.volume) || {};
    var master = num(v.master);
    var muted = pendingMuted != null ? pendingMuted : !!(v.muted || v.masterMuted);
    if (pendingMaster != null) master = pendingMaster;
    var pctNum = master == null ? 0 : Math.round(clamp(master, 0, 1) * 100);
    var pctTxt = master == null ? '--' : pctNum + '%';
    var hero = '<div class="hero-row"><span class="hero md ' + (muted ? 'dim' : '') + '">' +
      pctTxt + '</span><button class="icon-btn ' + (muted ? 'accent' : '') +
      '" data-act="mute" aria-label="' + (muted ? '取消静音' : '静音') + '" title="' +
      (muted ? '取消静音' : '静音') + '">' + ico(muted ? 'mute' : 'speaker') + '</button></div>';
    var slider = '<div class="slider" data-act="vol-slide" role="slider" tabindex="0" ' +
      'aria-label="主音量" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + pctNum +
      '" aria-valuetext="' + pctTxt + '"><div class="bar master dot-end"><i style="width:' +
      pctNum + '%"></i></div></div>';
    var sessions = Array.isArray(v.sessions) ? v.sessions.filter(function (x) {
      return x && typeof x === 'object';
    }) : [];
    var head = headHTML('speaker', '音量', v.device
      ? '<span class="mono" title="' + esc(v.device) + '">' + esc(shortDevice(v.device)) + '</span>'
      : '');
    var foot = '<div class="foot"><span class="status ' + (muted ? 'warn' : 'live') + '">' +
      dotHTML(muted ? 'warn' : 'good') + (muted ? '已静音' : '未静音') +
      '</span><span class="right mono">' + (sessions.length ? sessions.length + ' 会话' : '') +
      '</span></div>';

    var maxRows = span[0] === 2 ? 2 : 3;
    var shown = sessions.slice(0, maxRows);
    var sessionRows = shown.map(function (s) {
      var name = s.name || '应用';
      var vol = Math.round(clamp(num(s.volume) || 0, 0, 1) * 100);
      var pid = num(s.pid);
      return '<div class="session"><span class="sname" title="' + esc(name) + '">' +
        esc(name) + '</span><span class="sval">' + vol + '%</span>' +
        '<div class="bar thin"><i style="width:' + barPct(vol) + '%"></i></div>' +
        '<span class="sact">' +
        '<button class="icon-btn sm" data-act="volapp" data-pid="' + (pid == null ? '' : pid) +
        '" data-dir="down" aria-label="降低 ' + esc(name) + ' 音量" title="' +
        esc(name) + ' −5%">' + ico('minus') + '</button>' +
        '<button class="icon-btn sm" data-act="volapp" data-pid="' + (pid == null ? '' : pid) +
        '" data-dir="up" aria-label="提高 ' + esc(name) + ' 音量" title="' +
        esc(name) + ' +5%">' + ico('plus') + '</button></span></div>';
    }).join('');
    var empty = '<div class="empty">暂无活跃音频会话</div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main"><div class="vol-head">' + hero + slider +
        '</div></div>' + foot;
    }
    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="vol-wide"><div class="vol-left">' +
        hero + slider + '</div><div class="vdiv"></div><div class="sessions">' +
        (sessionRows || empty) + '</div></div></div>' + foot;
    }
    return head + '<div class="card-main"><div class="vol-head">' + hero + slider +
      '</div><div class="divider"></div><div class="vol-sessions">' +
      '<div class="section-row"><span>应用音量</span><span class="right">' +
      sessions.length + ' 个会话</span></div><div class="sessions">' +
      (sessionRows || empty) + '</div></div></div>' + foot;
  }

  function mediaKey(m) {
    m = m || {};
    return String(m.title || '') + '\u0001' + String(m.artist || '');
  }

  // v10: SMTC position is sampled once per second. Keep an anchor + local
  // monotonic clock so lyric lines switch exactly on time between polls.
  function mediaPlaying(m) {
    return String((m && m.status) || '').toLowerCase() === 'playing';
  }

  function syncMediaClock() {
    var m = (state && state.media) || {};
    var key = mediaKey(m);
    var playing = mediaPlaying(m);
    var pos = num(m.position);
    if (pos == null) return;
    var now = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    var updated = num(m.position_updated);
    var age = 0;
    if (updated != null && playing) {
      var stampMs = updated > 1e12 ? updated : updated * 1000;
      var wallAge = (Date.now() - stampMs) / 1000;
      if (wallAge >= 0 && wallAge < 8) age = wallAge;
    }
    var serverPos = pos + age;
    if (mediaClock.key !== key || mediaClock.playing !== playing) {
      mediaClock = { key: key, base: serverPos, at: now, playing: playing };
      return;
    }
    if (!playing) {
      mediaClock.base = pos;
      mediaClock.at = now;
      return;
    }
    var estimate = mediaClock.base + (now - mediaClock.at) / 1000;
    if (Math.abs(serverPos - estimate) > 0.7) {
      // Seek or a long poll gap: trust the SMTC sample + its stamp.
      mediaClock.base = serverPos;
      mediaClock.at = now;
    }
  }

  function mediaPosition() {
    var m = (state && state.media) || {};
    var pos = num(m.position);
    if (pos == null) return 0;
    if (!mediaPlaying(m)) return pos;
    if (mediaClock.key !== mediaKey(m)) return pos;
    var now = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    return mediaClock.base + Math.max(0, now - mediaClock.at) / 1000;
  }

  function tickLyrics() {
    if (!state || !showLyrics || !lyrics.lines.length || lyrics.loading) return;
    if (!mediaPlaying(state.media)) return;
    var idx = lyrics.synced ? lyricIndexAt(mediaPosition()) : 0;
    if (idx !== lastRenderedLyricIndex) {
      lastRenderedLyricIndex = idx;
      renderCard('music');
    }
  }

  function startLyricsClock() {
    if (lyricsTickTimer) clearInterval(lyricsTickTimer);
    lyricsTickTimer = setInterval(tickLyrics, 100);
  }

  function ensureLyrics(force) {
    var m = (state && state.media) || {};
    if (!httpBridge) return;
    if (!showLyrics || !m.title) {
      if (!showLyrics) {
        lyrics.key = '';
        lyrics.lines = [];
        lyrics.loading = false;
        lyrics.error = '';
      }
      return;
    }
    var key = mediaKey(m);
    if (!force && lyrics.key === key) return;
    lyrics.key = key;
    lyrics.loading = true;
    lyrics.error = '';
    lyrics.lines = [];
    lyrics.synced = false;
    lastRenderedLyricIndex = -2;
    var token = ++lyricsToken;
    var qs = '?title=' + encodeURIComponent(m.title || '') +
      '&artist=' + encodeURIComponent(m.artist || '');
    if (num(m.duration) != null) qs += '&duration=' + encodeURIComponent(String(Math.round(num(m.duration))));
    getJSON(API.lyrics + qs, 7000).then(function (data) {
      if (token !== lyricsToken || lyrics.key !== key) return;
      lyrics.loading = false;
      if (data && data.ok && Array.isArray(data.lines) && data.lines.length) {
        lyrics.lines = data.lines.filter(function (line) {
          return line && line.text;
        });
        lyrics.synced = !!data.synced;
        lyrics.source = data.source || '';
      } else {
        lyrics.lines = [];
        lyrics.error = (data && data.error) || '暂无歌词';
      }
      lastRenderedLyricIndex = -2;
      renderAll();
    }).catch(function () {
      if (token !== lyricsToken) return;
      lyrics.loading = false;
      lyrics.error = '歌词获取失败';
      renderAll();
    });
  }

  function lyricIndexAt(pos) {
    if (!lyrics.synced || !lyrics.lines.length) return -1;
    var idx = -1;
    for (var i = 0; i < lyrics.lines.length; i++) {
      var t = num(lyrics.lines[i].t);
      if (t != null && t <= pos + 0.05) idx = i;
      else if (t != null && t > pos + 0.05) break;
    }
    return idx;
  }

  function lyricBlock(span) {
    if (!showLyrics) return '';
    var m = (state && state.media) || {};
    if (!m.title) return '';
    if (lyrics.loading) return '<div class="lyrics loading">歌词加载中…</div>';
    if (!lyrics.lines.length) {
      return '<div class="lyrics empty">' + esc(lyrics.error || '暂无歌词') + '</div>';
    }
    var limit = span[0] === 2 ? 2 : (span[1] === 2 ? 3 : 1);
    var pos = mediaPosition();
    var idx = pos == null ? -1 : lyricIndexAt(pos);
    var start = 0;
    if (idx >= 0) start = Math.max(0, Math.min(idx, lyrics.lines.length - limit));
    var out = [];
    for (var i = start; i < Math.min(lyrics.lines.length, start + limit); i++) {
      var cls = 'lyric-line' + (i === idx || (idx < 0 && i === 0) ? ' current' : '');
      out.push('<div class="' + cls + '">' + esc(lyrics.lines[i].text) + '</div>');
    }
    return '<div class="lyrics" title="' + esc(lyrics.synced ? '同步歌词 · LRCLIB' : '歌词 · LRCLIB') + '">' +
      out.join('') + '</div>';
  }

  function lyricInline() {
    if (!showLyrics) return '';
    var m = (state && state.media) || {};
    if (!m.title) return '';
    if (lyrics.loading) return '<div class="lyric-inline loading">歌词加载中…</div>';
    if (!lyrics.lines.length) return '<div class="lyric-inline empty">' +
      esc(lyrics.error || '暂无歌词') + '</div>';
    var pos = mediaPosition();
    var idx = pos == null ? -1 : lyricIndexAt(pos);
    if (idx < 0) idx = 0;
    return '<div class="lyric-inline"><span class="note">♪</span><span class="lyric-line current">' +
      esc(lyrics.lines[idx].text) + '</span></div>';
  }

  function musicFreeCard(span, d, width, height) {
    var m = (d && d.media) || {};
    var has = !!(m.title || m.artist);
    var kind = mediaKind(m.status);
    var playing = kind === 'playing';
    var paused = kind === 'paused';
    var title = has ? (m.title || '未知曲目') : '未在播放';
    var artistFull = has
      ? ([m.artist, m.album].filter(Boolean).join(' · ') || '未知艺术家')
      : (m.error || '打开任意播放器后自动出现');
    var statusTxt = has ? (playing ? '正在播放' : paused ? '已暂停'
      : kind === 'stopped' ? '已停止' : '') : '';
    var statusNode = statusTxt
      ? '<span class="status ' + (playing ? 'live' : '') + '">' +
        dotHTML(playing ? 'good' : '') + esc(statusTxt) + '</span>'
      : '';
    var disabled = has ? '' : ' disabled';
    var transport = '<div class="transport">' +
      '<button class="icon-btn" data-act="media" data-media="prev" aria-label="上一首" title="上一首"' +
      disabled + '>' + ico('prev') + '</button>' +
      '<button class="play-btn" data-act="media" data-media="play" aria-label="' +
      (playing ? '暂停' : '播放') + '" title="' + (playing ? '暂停' : '播放') + '"' +
      disabled + '>' + ico(playing ? 'pause' : 'play') + '</button>' +
      '<button class="icon-btn" data-act="media" data-media="next" aria-label="下一首" title="下一首"' +
      disabled + '>' + ico('next') + '</button></div>';
    var dur = num(m.duration) || 0;
    var pos = mediaPosition();
    var progress = dur > 0
      ? '<div class="mf-progress"><div class="bar"><i style="width:' +
        barPct((pos / dur) * 100) + '%"></i></div><div class="times"><span>' +
        fmtTime(pos) + '</span><span>' + fmtTime(dur) + '</span></div></div>'
      : '';

    var lineHeight = Math.max(14, Math.round(16 * (scale / SCALE_DEFAULT)));
    var available = Math.max(0, height - 104);
    var limit = clamp(Math.floor(available / lineHeight), 2, 18);
    var body = '';
    if (showLyrics) {
      if (lyrics.loading) {
        body = '<div class="lyrics-free-empty">歌词加载中…</div>';
      } else if (!lyrics.lines.length) {
        body = '<div class="lyrics-free-empty">' + esc(lyrics.error || '暂无歌词') + '</div>';
      } else {
        var idx = lyrics.synced ? lyricIndexAt(pos) : 0;
        if (idx < 0) idx = 0;
        var start = Math.max(0, idx - Math.floor(limit / 2));
        start = Math.min(start, Math.max(0, lyrics.lines.length - limit));
        var rows = [];
        for (var i = start; i < Math.min(lyrics.lines.length, start + limit); i++) {
          var cls = 'lyric-line' + (i === idx ? ' current' : '');
          rows.push('<div class="' + cls + '">' + esc(lyrics.lines[i].text) + '</div>');
        }
        body = '<div class="lyrics-free">' + rows.join('') + '</div>';
      }
    }

    return '<div class="music-free">' +
      '<div class="mf-head"><span class="mf-art">' + ico('music') + '</span>' +
      '<div class="mf-meta"><div class="mtitle" title="' + esc(title) + '">' + esc(title) +
      '</div><div class="martist" title="' + esc(artistFull) + '">' + esc(artistFull) +
      '</div></div><div class="mf-status">' + statusNode + '</div></div>' +
      (showLyrics ? body : '') +
      progress +
      '<div class="mf-foot">' + transport + '</div></div>';
  }

  function musicCard(span, d) {
    if (renderMeta.free && showLyrics && (renderMeta.w >= 220 || renderMeta.h >= 150)) {
      return musicFreeCard(span, d, renderMeta.w, renderMeta.h);
    }
    var m = (d && d.media) || {};
    var has = !!(m.title || m.artist);
    var kind = mediaKind(m.status);
    var playing = kind === 'playing';
    var paused = kind === 'paused';
    var title = has ? (m.title || '未知曲目') : '未在播放';
    var artistFull = has
      ? ([m.artist, m.album].filter(Boolean).join(' · ') || '未知艺术家')
      : (m.error || '打开任意播放器后自动出现');
    var artistOnly = has ? (m.artist || '未知艺术家') : artistFull;
    var statusTxt = has ? (playing ? '正在播放' : paused ? '已暂停'
      : kind === 'stopped' ? '已停止' : '') : '';
    var app = shortApp(m.app);
    var statusNode = statusTxt
      ? '<span class="status ' + (playing ? 'live' : '') + '">' +
        dotHTML(playing ? 'good' : '') + esc(statusTxt) + '</span>'
      : '';
    var art = '<div class="art ' + (has && !paused ? '' : 'paused') +
      '" aria-hidden="true">' + ico('music') + '</div>';
    var disabled = has ? '' : ' disabled';
    var transport = '<div class="transport">' +
      '<button class="icon-btn" data-act="media" data-media="prev" aria-label="上一首" title="上一首"' +
      disabled + '>' + ico('prev') + '</button>' +
      '<button class="play-btn" data-act="media" data-media="play" aria-label="' +
      (playing ? '暂停' : '播放') + '" title="' + (playing ? '暂停' : '播放') + '"' +
      disabled + '>' + ico(playing ? 'pause' : 'play') + '</button>' +
      '<button class="icon-btn" data-act="media" data-media="next" aria-label="下一首" title="下一首"' +
      disabled + '>' + ico('next') + '</button></div>';
    var dur = num(m.duration) || 0;
    var pos = mediaPosition();
    var progress = dur > 0
      ? '<div class="progress"><div class="bar"><i style="width:' +
        barPct((pos / dur) * 100) + '%"></i></div><div class="times"><span>' +
        fmtTime(pos) + '</span><span>' + fmtTime(dur) + '</span></div></div>'
      : '';
    var metaTop = '<div class="music-meta"><div class="mtitle" title="' + esc(title) + '">' +
      esc(title) + '</div><div class="martist" title="' + esc(artistFull) + '">' +
      esc(artistFull) + '</div>' + (span[0] === 2 ? lyricInline() : '') + '</div>';

    if (span[0] === 1 && span[1] === 1) {
      return headHTML('music', '音乐', statusNode) +
        '<div class="card-main"><div class="music-top">' + art +
        '<div class="music-meta"><div class="mtitle">' + esc(title) +
        '</div><div class="martist">' + esc(artistFull) + '</div>' +
        lyricInline() + '</div></div></div>' +
        '<div class="music-foot">' + transport + '</div>';
    }
    if (span[0] === 2) {
      return '<div class="music-top">' + art + metaTop +
        '<div class="mstatus">' + statusNode +
        '<span class="right mono">' + esc(app) + '</span></div></div></div>' +
        progress +
        '<div class="music-foot">' + transport + '</div>';
    }
    return '<div class="card-main music-tall">' +
      '<div class="music-titleblock"><div class="mtitle" title="' + esc(title) + '">' +
      esc(title) + '</div><div class="martist" title="' + esc(artistOnly) + '">' +
      esc(artistOnly) + '</div></div>' +
      '<div class="music-mid">' + art +
      '<div class="music-mid-info"><div class="mstatus">' + statusNode + '</div></div></div>' +
      (m.album ? '<div class="section-row"><span>' + esc(m.album) + '</span></div>' : '') +
      lyricBlock(span) +
      progress + '</div>' +
      '<div class="music-foot">' + transport + '</div>';
  }

  function batteryCard(span, d) {
    var list = Array.isArray(d && d.battery) ? d.battery.filter(function (x) {
      return x && typeof x === 'object';
    }) : [];
    var first = list[0] || {};
    var rawPct = num(first.percent);
    var pct = rawPct == null ? null : clamp(rawPct, 0, 100);
    var lvl = pct == null ? null : pct < 10 ? 'bad' : pct < 20 ? 'warn' : 'ok';
    var hero = '<div class="hero-row"><span class="hero ' + (lvl === 'warn' ? 'warn' : '') +
      ' ' + (lvl === 'bad' ? 'bad' : '') + '">' + (pct == null ? '—' : Math.round(pct)) +
      '<span class="unit">%</span></span></div>';
    var bar = '<div class="bar dot-end ' + (lvl === 'warn' ? 'warn' : '') + ' ' +
      (lvl === 'bad' ? 'bad' : '') + '"><i style="width:' + (pct || 0) + '%"></i></div>';
    var connected = pct != null;
    var head = headHTML('battery', '蓝牙电量', connected
      ? '<span class="status good">' + dotHTML('good') + '已连接</span>'
      : '<span class="status warn">' + dotHTML('warn') + '未连接</span>');
    var devTxt = shortDevice(first.name);
    var sub = devTxt
      ? '<div class="sub battery-dev" title="' + esc(first.name) + '">' + esc(devTxt) + '</div>'
      : '<div class="sub">暂无可读电量</div>';
    var lr = (first.left != null || first.right != null)
      ? '左耳 ' + (first.left == null ? '—' : Math.round(first.left) + '%') +
        ' · 右耳 ' + (first.right == null ? '—' : Math.round(first.right) + '%')
      : (list.length ? list.length + ' 台设备' : '未发现设备');
    var est = first.estimate ? String(first.estimate) : 'BLE';
    var foot = '<div class="foot"><span class="' + (connected ? '' : 'warn') + '">' +
      esc(lr) + '</span><span class="right mono">' + esc(est) + '</span></div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main"><div class="wx-top">' + hero + sub + bar +
        '</div></div>' + foot;
    }
    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="bat-wide"><div class="bat-left">' +
        hero + '</div><div class="bat-right">' + sub + bar + '</div></div></div>' + foot;
    }
    if (list.length <= 1) {
      return head + '<div class="card-main"><div class="wx-top">' + hero + sub + bar +
        '</div></div>' + foot;
    }
    var deviceRows = list.slice(0, 3).map(function (it) {
      var q = num(it.percent);
      var v = q == null ? '—' : Math.round(clamp(q, 0, 100)) + '%';
      return '<div class="row-block"><div class="row"><span class="rlabel" title="' +
        esc(it.name || '') + '">' + esc(shortDevice(it.name) || '设备') + '</span>' +
        '<span class="rval">' + v + '</span></div><div class="bar thin"><i style="width:' +
        (q == null ? 0 : barPct(q)) + '%"></i></div></div>';
    }).join('');
    return head + '<div class="card-main"><div class="wx-top">' + hero + sub + bar +
      '</div><div class="divider"></div><div class="rows">' +
      (deviceRows || '<div class="empty">未发现可读电量设备</div>') + '</div></div>' + foot;
  }

  function calendarCard(span, d) {
    var c = (d && d.calendar) || {};
    var date = calendarDate(c.today);
    var events = Array.isArray(c.events) ? c.events.filter(function (e) {
      return e && typeof e === 'object' && (e.title || e.when);
    }) : [];
    var head = headHTML('calendar', '日历', '<span class="cal-month">' + date.month + '月</span>');
    var hero = '<div class="cal-hero"><span class="cal-day">' + date.day +
      '</span><div class="cal-side"><span class="cal-week">' + esc(date.weekday) +
      '</span><span class="cal-year mono">' + date.year + '</span></div></div>';
    var emptyTxt = c.error ? String(c.error) : '今天没有安排';
    function eventRows(limit) {
      return events.slice(0, limit).map(function (e) {
        return '<div class="event"><span class="etime" title="' + esc(e.when || '') + '">' +
          esc(e.when || '') + '</span><span class="etitle" title="' + esc(e.title || '') + '">' +
          esc(e.title || '（无标题）') + '</span></div>';
      }).join('');
    }
    var foot = events.length
      ? '<div class="foot"><span>今天还有 ' + events.length + ' 个日程</span>' +
        '<span class="right mono">' + esc(c.name || '') + '</span></div>'
      : '<div class="foot"><span>' + esc(c.name || '') + '</span>' +
        '<span class="right mono">' + (c.error ? '未连接' : '') + '</span></div>';

    if (span[0] === 1 && span[1] === 1) {
      return head + '<div class="card-main">' + hero +
        (events.length
          ? '<div class="divider"></div><div class="events">' + eventRows(2) + '</div>'
          : '<div class="sub">' + esc(emptyTxt) + '</div>') +
        '</div>' + foot;
    }
    if (span[0] === 2) {
      return head + '<div class="card-main"><div class="cal-wide">' + hero +
        '<div class="events">' + (events.length ? eventRows(3)
          : '<div class="empty">' + esc(emptyTxt) + '</div>') +
        '</div></div></div>' + foot;
    }
    return head + '<div class="card-main">' + hero +
      '<div class="cal-lower"><div class="divider"></div><div class="events">' +
      (events.length ? eventRows(5) : '<div class="empty">' + esc(emptyTxt) + '</div>') +
      '</div></div></div>' + foot;
  }

  var TEMPLATES = {
    weather: weatherCard,
    balance: balanceCard,
    system: systemCard,
    volume: volumeCard,
    music: musicCard,
    battery: batteryCard,
    calendar: calendarCard,
    sim: simCard,
    mobile: mobileCard
  };

  function renderCard(key) {
    var c = cards[key];
    if (!c) return;
    var body = c.el.querySelector('.card-body');
    if (!body) return;
    var fn = TEMPLATES[key];
    renderMeta = { free: sizeMode === 'free', w: c.w, h: c.h, key: key };
    body.innerHTML = fn ? fn(templateSpanFor(c), state) : '';
    if (key === 'music') {
      lastRenderedLyricIndex = lyrics.lines.length
        ? (lyrics.synced ? lyricIndexAt(mediaPosition()) : 0)
        : -2;
    }
  }

  function renderAll() {
    if (pointerBusy) return;
    CARD_KEYS.forEach(renderCard);
    if (panelOpen) renderPanel();
  }

  // ------------------------------------------------------------------------
  // Built-in 2048
  // ------------------------------------------------------------------------
  var GAME_SIZE = 4;
  var GAME_BEST_KEY = 'lumen.widget.2048.best';
  var gameOpen = false;
  var gameSwipe = null;
  var gameState = {
    board: new Array(16).fill(0), score: 0, best: 0,
    won: false, over: false, claimed2048: false,
    newIndex: -1, mergedIndices: [], initialized: false
  };

  function gameLoadBest() {
    try {
      var raw = localStorage.getItem(GAME_BEST_KEY);
      var n = num(raw);
      return n == null ? 0 : Math.max(0, Math.round(n));
    } catch (e) { return 0; }
  }

  function gameSaveBest() {
    try { localStorage.setItem(GAME_BEST_KEY, String(gameState.best)); } catch (e) { /* ignore */ }
  }

  function gameEmptyBoard() {
    var out = [];
    for (var i = 0; i < GAME_SIZE * GAME_SIZE; i++) out.push(0);
    return out;
  }

  function gameAddRandomTile() {
    var empty = [];
    for (var i = 0; i < gameState.board.length; i++) {
      if (!gameState.board[i]) empty.push(i);
    }
    if (!empty.length) return false;
    var index = empty[Math.floor(Math.random() * empty.length)];
    gameState.board[index] = Math.random() < 0.9 ? 2 : 4;
    gameState.newIndex = index;
    return true;
  }

  function gameCanMove() {
    for (var i = 0; i < gameState.board.length; i++) {
      if (!gameState.board[i]) return true;
      var r = Math.floor(i / GAME_SIZE), c = i % GAME_SIZE;
      if (c < GAME_SIZE - 1 && gameState.board[i] === gameState.board[i + 1]) return true;
      if (r < GAME_SIZE - 1 && gameState.board[i] === gameState.board[i + GAME_SIZE]) return true;
    }
    return false;
  }

  function gameCollapse(line) {
    var values = line.filter(function (v) { return v !== 0; });
    var out = [];
    var merged = [];
    var gained = 0;
    for (var i = 0; i < values.length; i++) {
      if (i + 1 < values.length && values[i] === values[i + 1]) {
        var next = values[i] * 2;
        merged.push(out.length);
        out.push(next);
        gained += next;
        i++;
      } else {
        out.push(values[i]);
      }
    }
    while (out.length < GAME_SIZE) out.push(0);
    return { values: out, merged: merged, gained: gained };
  }

  function gameMove(direction) {
    if (!gameState.initialized || !gameOpen || gameState.won || gameState.over) return false;
    var old = gameState.board.slice();
    var next = gameEmptyBoard();
    var gained = 0;
    var mergedIndices = [];
    for (var lineNo = 0; lineNo < GAME_SIZE; lineNo++) {
      var positions = [];
      var values = [];
      for (var step = 0; step < GAME_SIZE; step++) {
        var r, c;
        if (direction === 'left') { r = lineNo; c = step; }
        else if (direction === 'right') { r = lineNo; c = GAME_SIZE - 1 - step; }
        else if (direction === 'up') { r = step; c = lineNo; }
        else { r = GAME_SIZE - 1 - step; c = lineNo; }
        var pos = r * GAME_SIZE + c;
        positions.push(pos);
        values.push(old[pos]);
      }
      var folded = gameCollapse(values);
      gained += folded.gained;
      for (var k = 0; k < GAME_SIZE; k++) next[positions[k]] = folded.values[k];
      folded.merged.forEach(function (slot) { mergedIndices.push(positions[slot]); });
    }
    var changed = false;
    for (var i = 0; i < next.length; i++) {
      if (next[i] !== old[i]) { changed = true; break; }
    }
    if (!changed) return false;

    gameState.board = next;
    gameState.score += gained;
    gameState.mergedIndices = mergedIndices;
    gameState.newIndex = -1;
    gameAddRandomTile();
    if (!gameState.claimed2048 && gameState.board.some(function (v) { return v >= 2048; })) {
      gameState.claimed2048 = true;
      gameState.won = true;
    }
    if (!gameCanMove()) gameState.over = true;
    if (gameState.score > gameState.best) {
      gameState.best = gameState.score;
      gameSaveBest();
    }
    gameRender();
    return true;
  }

  function gameOverlayTitle(text) {
    if (gameOverlayTitleEl) gameOverlayTitleEl.textContent = text;
  }

  function gameOverlayText(text) {
    if (gameOverlayTextEl) gameOverlayTextEl.textContent = text;
  }

  function gameRender() {
    if (!gameBoardEl) return;
    gameBoardEl.innerHTML = gameState.board.map(function (value, index) {
      if (!value) return '<div class="g-cell" role="gridcell" aria-label="空"></div>';
      var cls = value > 2048 ? 'tile-super' : ('tile-' + value);
      if (index === gameState.newIndex) cls += ' is-new';
      if (gameState.mergedIndices.indexOf(index) >= 0) cls += ' is-merged';
      return '<div class="g-tile ' + cls + '" role="gridcell" aria-label="' + value + '">' +
        '<span>' + value + '</span></div>';
    }).join('');
    if (gameScoreEl) gameScoreEl.textContent = String(gameState.score);
    if (gameBestEl) gameBestEl.textContent = String(gameState.best);
    if (gameOverlayEl) {
      gameOverlayEl.hidden = !(gameState.won || gameState.over);
      if (gameState.won) {
        gameOverlayTitle('2048，合成了');
        gameOverlayText('很漂亮。要继续向更高的数字出发吗？');
      } else if (gameState.over) {
        gameOverlayTitle('这一局到这里');
        gameOverlayText('没有可以移动的方向了，换个节奏再来一局。');
      }
      if (gameContinueEl) gameContinueEl.hidden = !gameState.won;
    }
  }

  function gameNew() {
    gameState.board = gameEmptyBoard();
    gameState.score = 0;
    gameState.won = false;
    gameState.over = false;
    gameState.claimed2048 = false;
    gameState.newIndex = -1;
    gameState.mergedIndices = [];
    gameState.best = Math.max(gameState.best || 0, gameLoadBest());
    gameState.initialized = true;
    gameAddRandomTile();
    gameAddRandomTile();
    gameRender();
  }

  function gameContinue() {
    if (!gameState.won) return;
    gameState.won = false;
    if (!gameCanMove()) gameState.over = true;
    gameRender();
  }

  function openGame() {
    if (gameOpen) return;
    if (panelOpen) closePanel();
    if (!gameState.initialized) gameNew();
    gameOpen = true;
    if (gameLaunchEl) gameLaunchEl.hidden = true;
    if (gameScrimEl) gameScrimEl.hidden = false;
    if (gameModalEl) {
      gameModalEl.hidden = false;
      gameModalEl.classList.remove('anim');
      void gameModalEl.offsetWidth;
      gameModalEl.classList.add('anim');
    }
    gameRender();
    postRegion('full', true);
    setTimeout(function () {
      if (!gameOpen || !gameModalEl) return;
      var focusTarget = gameModalEl.querySelector('.game-close');
      if (focusTarget) {
        try { focusTarget.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }
    }, 40);
  }

  function closeGame() {
    if (!gameOpen) return;
    gameOpen = false;
    gameSwipe = null;
    if (gameScrimEl) gameScrimEl.hidden = true;
    if (gameModalEl) {
      gameModalEl.hidden = true;
      gameModalEl.classList.remove('anim');
    }
    if (gameLaunchEl) gameLaunchEl.hidden = false;
    postRegion('cards', true);
    if (gameLaunchEl) {
      try { gameLaunchEl.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
    }
  }

  // ------------------------------------------------------------------------
  // Add / hide panel
  // ------------------------------------------------------------------------
  var panelOpen = false;

  function renderPanel() {
    if (!panelListEl) return;
    panelListEl.innerHTML = CARD_KEYS.map(function (key) {
      var c = cards[key];
      if (!c) return '';
      var meta = CARD_META[key];
      var on = !!c.visible;
      return '<button class="panel-row ' + (on ? 'on' : 'off') + '" data-act="toggle-card" ' +
        'data-key="' + key + '" aria-pressed="' + on + '">' +
        '<span class="pic" aria-hidden="true">' + ico(meta.icon) + '</span>' +
        '<span class="ptext"><span class="ptitle">' + esc(meta.title) + '</span>' +
        '<span class="pdesc">' + esc(meta.desc) + '</span></span>' +
        '<span class="pstate">' + (on ? dotHTML('good') + '已显示' : '已隐藏') + '</span>' +
        '</button>';
    }).join('');
    updateModeUI();
  }

  function positionPanel() {
    if (!panelEl || panelEl.hidden) return;
    var w = panelEl.offsetWidth, h = panelEl.offsetHeight;
    var left = clamp(Math.round((innerWidth - w) / 2), 8, Math.max(8, innerWidth - w - 8));
    var top = clamp(Math.round((innerHeight - h) / 2), 8, Math.max(8, innerHeight - h - 8));
    panelEl.style.left = left + 'px';
    panelEl.style.top = top + 'px';
  }

  function openPanel() {
    if (panelOpen) return;
    if (gameOpen) closeGame();
    panelOpen = true;
    renderPanel();
    panelEl.hidden = false;
    panelScrim.hidden = false;
    positionPanel();
    panelEl.classList.remove('anim');
    void panelEl.offsetWidth;
    panelEl.classList.add('anim');
    postRegion('full', true);
    // re-report once the open animation settled (panel rect must be exact)
    setTimeout(function () {
      if (panelOpen) postRegion('full', true);
    }, 180);
    var first = panelListEl.querySelector('.panel-row');
    if (first) {
      setTimeout(function () {
        try { first.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }, 30);
    }
  }

  function closePanel() {
    if (!panelOpen) return;
    panelOpen = false;
    panelEl.hidden = true;
    panelScrim.hidden = true;
    panelEl.classList.remove('anim');
    postRegion('cards', true);
    try { addTile.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
  }

  function toggleCard(key) {
    var c = cards[key];
    if (!c) return;
    layoutLocked = true;
    c.visible = !c.visible;
    if (c.visible) {
      c.x = clamp(c.x, 0, Math.max(0, innerWidth - c.w));
      c.y = clamp(c.y, 0, Math.max(0, innerHeight - c.h));
      applyCardGeometry(key);
      renderCard(key);
    }
    c.el.classList.toggle('hidden', !c.visible);
    renderPanel();
    positionPanel();
    syncModeStore();
    saveLayout();
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function cycleSpan(key) {
    var c = cards[key];
    if (!c) return;
    if (sizeMode === 'free') return; // free mode uses the 8 resize handles
    layoutLocked = true;
    var order = [[1, 1], [1, 2], [2, 1]];
    var idx = -1;
    for (var i = 0; i < order.length; i++) {
      if (order[i][0] === c.span[0] && order[i][1] === c.span[1]) { idx = i; break; }
    }
    c.span = order[(idx + 1) % order.length];
    applyCardGeometry(key);       // keeps the top-left corner in place
    renderCard(key);
    syncModeStore();
    saveLayout();
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function tidyLayout() {
    layoutLocked = true;
    if (sizeMode === 'free') {
      var margin = viewMargin();
      var gap = M.gap;
      var x = margin, y = margin, rowH = 0;
      CARD_KEYS.forEach(function (key) {
        var c = cards[key];
        if (!c || !c.visible) return;
        if (x > margin && x + c.w > innerWidth - margin) {
          x = margin;
          y += rowH + gap;
          rowH = 0;
        }
        c.x = x;
        c.y = y;
        rowH = Math.max(rowH, c.h);
        x += c.w + gap;
        applyCardGeometry(key);
      });
    } else {
      var hidden = CARD_KEYS.filter(function (key) { return cards[key] && !cards[key].visible; });
      var next = defaultLayout();
      hidden.forEach(function (key) { next.cards[key].visible = false; });
      applyLayout(next);
      hidden.forEach(function (key) {
        cards[key].visible = false;
        cards[key].el.classList.add('hidden');
      });
    }
    syncModeStore();
    saveLayout();
    renderAll();
    if (panelOpen) { renderPanel(); positionPanel(); }
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  function resetLayout() {
    layoutLocked = true;
    modeStore.fixed = null;
    modeStore.free = null;
    layout = defaultLayout();
    applyLayout(layout);
    if (sizeMode === 'free') seedFreeLayout();
    CARD_KEYS.forEach(function (key) { cards[key].visible = true; cards[key].el.classList.remove('hidden'); });
    addVisible = true;
    applyAddVisibility();
    applySizeModeAttr();
    syncResizeInteractions();
    updateModeUI();
    renderAll();
    syncModeStore();
    saveLayout();
    if (panelOpen) { renderPanel(); positionPanel(); }
    postRegion(panelOpen ? 'full' : 'cards', true);
  }

  // ------------------------------------------------------------------------
  // Region messaging to the WebView2 host
  // ------------------------------------------------------------------------
  var lastRegionSig = '';

  function collectRegions() {
    var regions = [];
    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      if (!c || !c.visible) return;
      var r = c.el.getBoundingClientRect();
      regions.push({
        id: key, kind: 'card',
        x: Math.round(r.left), y: Math.round(r.top),
        w: Math.round(r.width), h: Math.round(r.height),
        span: [c.span[0], c.span[1]]
      });
    });
    if (addVisible) {
      var ar = addTile.getBoundingClientRect();
      regions.push({
        id: 'add', kind: 'add',
        x: Math.round(ar.left), y: Math.round(ar.top),
        w: Math.round(ar.width), h: Math.round(ar.height)
      });
    } else if (edgeAdd && !edgeAdd.hidden) {
      var er = edgeAdd.getBoundingClientRect();
      regions.push({
        id: 'edge-add', kind: 'add',
        x: Math.round(er.left), y: Math.round(er.top),
        w: Math.round(er.width), h: Math.round(er.height)
      });
    }
    if (panelOpen && panelEl && !panelEl.hidden) {
      var pr = panelEl.getBoundingClientRect();
      regions.push({
        id: 'panel', kind: 'panel',
        x: Math.round(pr.left), y: Math.round(pr.top),
        w: Math.round(pr.width), h: Math.round(pr.height)
      });
    }
    if (gameOpen && gameModalEl && !gameModalEl.hidden) {
      var gr = gameModalEl.getBoundingClientRect();
      regions.push({
        id: 'game', kind: 'game',
        x: Math.round(gr.left), y: Math.round(gr.top),
        w: Math.round(gr.width), h: Math.round(gr.height)
      });
    } else if (gameLaunchEl && !gameLaunchEl.hidden) {
      var lr = gameLaunchEl.getBoundingClientRect();
      regions.push({
        id: 'game-launch', kind: 'action',
        x: Math.round(lr.left), y: Math.round(lr.top),
        w: Math.round(lr.width), h: Math.round(lr.height)
      });
    }
    return regions;
  }

  function bridgePost(msg) {
    var wv = window.chrome && window.chrome.webview;
    if (wv && typeof wv.postMessage === 'function') {
      try { wv.postMessage(msg); } catch (e) { /* host gone: ignore */ }
    }
    if (Array.isArray(window.__lumenMessages)) window.__lumenMessages.push(msg);
  }

  function postRegion(mode, force) {
    if (panelOpen || gameOpen) mode = 'full';
    var regions = collectRegions();
    var msg = {
      type: 'region',
      mode: mode,
      scale: round3(scale),
      viewport: { w: innerWidth, h: innerHeight },
      regions: regions,
      // Host protocol uses `rects`; keep `regions` for debug/other hosts.
      rects: regions.map(function (r) {
        return { x: r.x, y: r.y, w: r.w, h: r.h, r: 13 };
      })
    };
    var sig = JSON.stringify(msg);
    if (!force && sig === lastRegionSig) return;
    lastRegionSig = sig;
    bridgePost(msg);
    drawRegionDebug(msg.regions);
  }

  function drawRegionDebug(regions) {
    if (!debugFlag || !debugEl) return;
    debugEl.hidden = false;
    debugEl.innerHTML = regions.map(function (r) {
      return '<div class="rbox kind-' + r.kind + '" style="left:' + r.x + 'px;top:' + r.y +
        'px;width:' + r.w + 'px;height:' + r.h + 'px"><span class="rlabel">' +
        esc(r.id) + '</span></div>';
    }).join('');
  }

  // ------------------------------------------------------------------------
  // Smart alignment guides (drag + resize)
  // ------------------------------------------------------------------------
  function viewMargin() {
    return Math.max(10, Math.round(20 * scale));
  }

  function gridAnchors() {
    var margin = viewMargin();
    var cols = 6;
    var groupW = cols * M.tileW + (cols - 1) * M.gap;
    var x0 = Math.max(margin, Math.round(innerWidth - groupW - margin));
    var y0 = margin;
    var xs = [], ys = [];
    for (var col = 0; col <= cols; col++) xs.push(x0 + col * (M.tileW + M.gap));
    for (var row = 0; row <= 3; row++) ys.push(y0 + row * (M.tileH + M.gap));
    return { xs: xs, ys: ys, x0: x0, y0: y0, margin: margin };
  }

  function buildGuideTargets(excludeKey) {
    var xTargets = [], yTargets = [];
    function addRect(rect, id) {
      xTargets.push(
        { pos: rect.x, from: rect.y, to: rect.y + rect.h, id: id, edge: 'left' },
        { pos: rect.x + rect.w / 2, from: rect.y, to: rect.y + rect.h, id: id, edge: 'center' },
        { pos: rect.x + rect.w, from: rect.y, to: rect.y + rect.h, id: id, edge: 'right' }
      );
      yTargets.push(
        { pos: rect.y, from: rect.x, to: rect.x + rect.w, id: id, edge: 'top' },
        { pos: rect.y + rect.h / 2, from: rect.x, to: rect.x + rect.w, id: id, edge: 'middle' },
        { pos: rect.y + rect.h, from: rect.x, to: rect.x + rect.w, id: id, edge: 'bottom' }
      );
    }
    CARD_KEYS.forEach(function (key) {
      var c = cards[key];
      if (!c || !c.visible || key === excludeKey) return;
      addRect({ x: c.x, y: c.y, w: c.w, h: c.h }, key);
    });
    if (excludeKey !== 'add') {
      addRect({ x: addPos.x, y: addPos.y, w: M.tileW, h: M.tileH }, 'add');
    }

    var margin = viewMargin();
    xTargets.push(
      { pos: margin, from: 0, to: innerHeight, id: 'viewport', edge: 'left', viewport: true },
      { pos: innerWidth - margin, from: 0, to: innerHeight, id: 'viewport', edge: 'right', viewport: true }
    );
    yTargets.push(
      { pos: margin, from: 0, to: innerWidth, id: 'viewport', edge: 'top', viewport: true },
      { pos: innerHeight - margin, from: 0, to: innerWidth, id: 'viewport', edge: 'bottom', viewport: true }
    );

    // Faint grid lanes are useful in both modes; they never force a snap
    // outside the normal 6px threshold.
    var g = gridAnchors();
    g.xs.forEach(function (pos) {
      xTargets.push({ pos: pos, from: g.y0, to: innerHeight - margin, id: 'grid', edge: 'grid', grid: true });
    });
    g.ys.forEach(function (pos) {
      yTargets.push({ pos: pos, from: g.x0, to: innerWidth - margin, id: 'grid', edge: 'grid', grid: true });
    });
    return { x: xTargets, y: yTargets };
  }

  function closestGuide(moving, targets, threshold) {
    var best = null;
    moving.forEach(function (m) {
      targets.forEach(function (t) {
        var delta = t.pos - m.pos;
        var dist = Math.abs(delta);
        if (dist <= threshold && (!best || dist < best.dist)) {
          best = { delta: delta, dist: dist, target: t, moving: m };
        }
      });
    });
    return best;
  }

  function guideLine(g, vertical) {
    if (!g) return null;
    var t = g.target;
    var from = t.from, to = t.to;
    if (vertical) {
      from = Math.min(t.from, g.moving.from);
      to = Math.max(t.to, g.moving.to);
      return { kind: 'v', pos: Math.round(t.pos), from: Math.round(from), to: Math.round(to), grid: !!t.grid };
    }
    from = Math.min(t.from, g.moving.from);
    to = Math.max(t.to, g.moving.to);
    return { kind: 'h', pos: Math.round(t.pos), from: Math.round(from), to: Math.round(to), grid: !!t.grid };
  }

  function snapDragRect(key, x, y, w, h, alt) {
    if (alt) return { x: x, y: y, lines: [] };
    var targets = buildGuideTargets(key);
    var mx = [
      { pos: x, from: y, to: y + h },
      { pos: x + w / 2, from: y, to: y + h },
      { pos: x + w, from: y, to: y + h }
    ];
    var my = [
      { pos: y, from: x, to: x + w },
      { pos: y + h / 2, from: x, to: x + w },
      { pos: y + h, from: x, to: x + w }
    ];
    var gx = closestGuide(mx, targets.x, GUIDES);
    var gy = closestGuide(my, targets.y, GUIDES);
    var lines = [];
    if (gx) {
      x += gx.delta;
      var lx = guideLine(gx, true);
      if (lx) lines.push(lx);
    }
    if (gy) {
      y += gy.delta;
      var ly = guideLine(gy, false);
      if (ly) lines.push(ly);
    }
    return { x: x, y: y, lines: lines };
  }

  function snapResizeRect(key, x, y, w, h, edges, alt) {
    if (alt) return { x: x, y: y, w: w, h: h, lines: [] };
    var targets = buildGuideTargets(key);
    var lines = [];
    var movingX = [];
    if (edges && edges.left) movingX.push({ pos: x, from: y, to: y + h });
    if (edges && edges.right) movingX.push({ pos: x + w, from: y, to: y + h });
    if (!movingX.length) {
      movingX.push({ pos: x + w / 2, from: y, to: y + h });
    }
    var movingY = [];
    if (edges && edges.top) movingY.push({ pos: y, from: x, to: x + w });
    if (edges && edges.bottom) movingY.push({ pos: y + h, from: x, to: x + w });
    if (!movingY.length) {
      movingY.push({ pos: y + h / 2, from: x, to: x + w });
    }

    var gx = closestGuide(movingX, targets.x, GUIDES);
    if (gx) {
      var tx = gx.target.pos;
      if (edges && edges.left && !edges.right) {
        var nx = Math.min(tx, x + w - MIN_FREE_W);
        w += x - nx;
        x = nx;
      } else if (edges && edges.right && !edges.left) {
        w = Math.max(MIN_FREE_W, tx - x);
      }
      var lx = guideLine(gx, true);
      if (lx) lines.push(lx);
    }
    var gy = closestGuide(movingY, targets.y, GUIDES);
    if (gy) {
      var ty = gy.target.pos;
      if (edges && edges.top && !edges.bottom) {
        var ny = Math.min(ty, y + h - MIN_FREE_H);
        h += y - ny;
        y = ny;
      } else if (edges && edges.bottom && !edges.top) {
        h = Math.max(MIN_FREE_H, ty - y);
      }
      var ly = guideLine(gy, false);
      if (ly) lines.push(ly);
    }
    return { x: x, y: y, w: w, h: h, lines: lines };
  }

  function showGuides(lines) {
    activeGuideRects = lines || [];
    if (!guidesEl) return;
    if (!lines || !lines.length) { hideGuides(); return; }
    guidesEl.innerHTML = lines.map(function (g) {
      var cls = 'gl ' + g.kind + (g.grid ? ' grid' : '');
      if (g.kind === 'v') {
        return '<i class="' + cls + '" style="left:' + g.pos + 'px;top:' + g.from +
          'px;height:' + Math.max(1, g.to - g.from) + 'px"></i>';
      }
      return '<i class="' + cls + '" style="top:' + g.pos + 'px;left:' + g.from +
        'px;width:' + Math.max(1, g.to - g.from) + 'px"></i>';
    }).join('');
    guidesEl.hidden = false;
  }

  function hideGuides() {
    activeGuideRects = [];
    if (guidesEl) { guidesEl.hidden = true; guidesEl.innerHTML = ''; }
  }


  var drag = null;
  var volDrag = null;

  function startCardDrag(e, cardEl) {
    var key = cardEl.dataset.key;
    var c = cards[key];
    if (!c || !c.visible) return;
    layoutLocked = true;
    pointerBusy = true;
    try { e.preventDefault(); } catch (err) { /* ignore */ }
    cardEl.style.zIndex = String(++zTop);
    drag = {
      key: key, el: cardEl, id: e.pointerId,
      sx: e.clientX, sy: e.clientY,
      x0: c.x, y0: c.y, moved: false
    };
    guideSession = { key: key, type: 'drag' };
    hideGuides();
    try { cardEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    cardEl.classList.add('dragging');
    postRegion('full', true); // widen host input for the whole drag
  }

  function isNearCardEdge(cardEl, clientX, clientY) {
    var r = cardEl.getBoundingClientRect();
    var m = 12;
    return clientX <= r.left + m || clientX >= r.right - m ||
      clientY <= r.top + m || clientY >= r.bottom - m;
  }

  function onPointerDown(e) {
    if (e.button != null && e.button !== 0) return;
    var target = e.target;
    if (!target || !target.closest) return;

    var slider = target.closest('.slider');
    if (slider) { startSlider(e, slider); return; }

    var cardEl = target.closest('.card');
    if (!cardEl) return;
    if (panelOpen) return;

    // In free mode Interact.js owns the 12px edge band for resizing.
    if (sizeMode === 'free' && isNearCardEdge(cardEl, e.clientX, e.clientY)) return;

    // interacting with a card brings it to the front (also for its buttons)
    var key = cardEl.dataset.key;
    if (key && cards[key]) {
      var z = Number(cardEl.style.zIndex) || 0;
      if (z < zTop) cardEl.style.zIndex = String(++zTop);
    }
    if (target.closest('button, .grip, .slider, .rh, [data-nodrag]')) return;
    startCardDrag(e, cardEl);
  }

  function onPointerMove(e) {
    if (volDrag && e.pointerId === volDrag.id) { updateSlider(e); return; }
    if (!drag || e.pointerId !== drag.id) return;
    var c = cards[drag.key];
    if (!c) return;
    var dx = e.clientX - drag.sx;
    var dy = e.clientY - drag.sy;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) >= 3) drag.moved = true;
    var nx = clamp(drag.x0 + dx, 0, Math.max(0, innerWidth - c.w));
    var ny = clamp(drag.y0 + dy, 0, Math.max(0, innerHeight - c.h));
    var snapped = snapDragRect(drag.key, nx, ny, c.w, c.h, e.altKey);
    c.x = clamp(snapped.x, 0, Math.max(0, innerWidth - c.w));
    c.y = clamp(snapped.y, 0, Math.max(0, innerHeight - c.h));
    c.el.style.left = Math.round(c.x) + 'px';
    c.el.style.top = Math.round(c.y) + 'px';
    if (drag.moved) showGuides(snapped.lines); else hideGuides();
  }

  function finishDrag(e, cancelled) {
    var d = drag;
    drag = null;
    pointerBusy = false;
    if (!d) return;
    var c = cards[d.key];
    d.el.classList.remove('dragging');
    try { d.el.releasePointerCapture(d.id); } catch (err) { /* ignore */ }

    if (c && cancelled) {
      c.x = d.x0;
      c.y = d.y0;
      applyCardGeometry(d.key);
    } else if (c && d.moved) {
      c.x = Math.round(c.x);
      c.y = Math.round(c.y);
      c.el.style.left = Math.round(c.x) + 'px';
      c.el.style.top = Math.round(c.y) + 'px';
      syncModeStore();
      saveLayout();                 // persist first…
    }
    guideSession = null;
    hideGuides();
    postRegion('cards', true);      // …then narrow the host input region back
    renderAll();
  }

  function onPointerUp(e) {
    if (volDrag && e.pointerId === volDrag.id) { endSlider(e, false); return; }
    if (!drag || e.pointerId !== drag.id) return;
    finishDrag(e, false);
  }

  function onPointerCancel(e) {
    if (volDrag && e.pointerId === volDrag.id) { endSlider(e, true); return; }
    if (!drag || e.pointerId !== drag.id) return;
    finishDrag(e, true);
  }

  // ------------------------------------------------------------------------
  // Free-size resize handles (Interact.js) + guide snapping
  // ------------------------------------------------------------------------
  function resizeOptionsFor(key) {
    var c = cards[key];
    return {
      edges: { top: true, right: true, bottom: true, left: true },
      margin: 12,
      modifiers: [
        interact.modifiers.restrictSize({
          minWidth: MIN_FREE_W,
          minHeight: MIN_FREE_H,
          maxWidth: Math.max(MIN_FREE_W, innerWidth),
          maxHeight: Math.max(MIN_FREE_H, innerHeight)
        })
      ],
      listeners: {
        start: function (event) {
          if (sizeMode !== 'free') return;
          if (event.preventDefault) event.preventDefault();
          layoutLocked = true;
          pointerBusy = true;
          guideSession = { key: key, type: 'resize' };
          c.el.classList.add('resizing');
          hideGuides();
          postRegion('full', true);
        },
        move: function (event) {
          if (sizeMode !== 'free') return;
          var r = event.rect;
          var alt = !!(event.altKey || (event.inputEvent && event.inputEvent.altKey));
          var x = clamp(r.left, 0, Math.max(0, innerWidth - MIN_FREE_W));
          var y = clamp(r.top, 0, Math.max(0, innerHeight - MIN_FREE_H));
          var w = clamp(r.width, MIN_FREE_W, Math.max(MIN_FREE_W, innerWidth - x));
          var h = clamp(r.height, MIN_FREE_H, Math.max(MIN_FREE_H, innerHeight - y));
          var snapped = snapResizeRect(key, x, y, w, h, event.edges, alt);
          c.x = clamp(snapped.x, 0, Math.max(0, innerWidth - MIN_FREE_W));
          c.y = clamp(snapped.y, 0, Math.max(0, innerHeight - MIN_FREE_H));
          c.w = clamp(snapped.w, MIN_FREE_W, Math.max(MIN_FREE_W, innerWidth - c.x));
          c.h = clamp(snapped.h, MIN_FREE_H, Math.max(MIN_FREE_H, innerHeight - c.y));
          applyCardGeometry(key);
          showGuides(snapped.lines);
        },
        end: function () {
          c.el.classList.remove('resizing');
          pointerBusy = false;
          guideSession = null;
          hideGuides();
          syncModeStore();
          saveLayout();
          renderCard(key);
          postRegion(panelOpen ? 'full' : 'cards', true);
          if (panelOpen) positionPanel();
        }
      }
    };
  }

  function disableResizeFor(key) {
    var it = resizeInteractables[key];
    if (!it) return;
    try { it.resizable(false); } catch (e) { /* ignore */ }
  }

  function enableResizeFor(key) {
    if (typeof interact !== 'function') return;
    var c = cards[key];
    if (!c) return;
    if (!resizeInteractables[key]) {
      try {
        resizeInteractables[key] = interact(c.el).resizable(resizeOptionsFor(key));
      } catch (e) {
        resizeInteractables[key] = null;
        return;
      }
    }
    try { resizeInteractables[key].resizable(resizeOptionsFor(key)); } catch (e2) { /* ignore */ }
  }

  function syncResizeInteractions() {
    CARD_KEYS.forEach(function (key) {
      if (sizeMode === 'free') enableResizeFor(key);
      else disableResizeFor(key);
    });
  }


  function startSlider(e, slider) {
    e.preventDefault();
    pointerBusy = true;
    var master = pendingMaster != null ? pendingMaster : num(state.volume && state.volume.master);
    var rect = slider.getBoundingClientRect();
    volDrag = {
      slider: slider, rect: rect, id: e.pointerId,
      startMaster: master == null ? 0 : master,
      target: master == null ? 0 : master
    };
    try { slider.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    updateSlider(e);
  }

  function updateSlider(e) {
    if (!volDrag) return;
    var r = volDrag.rect;
    var ratio = clamp((e.clientX - r.left) / Math.max(1, r.width), 0, 1);
    volDrag.target = ratio;
    var fill = volDrag.slider.querySelector('.bar > i');
    if (fill) fill.style.width = Math.round(ratio * 100) + '%';
    volDrag.slider.setAttribute('aria-valuenow', String(Math.round(ratio * 100)));
    volDrag.slider.setAttribute('aria-valuetext', Math.round(ratio * 100) + '%');
  }

  function endSlider(e, cancelled) {
    var d = volDrag;
    volDrag = null;
    pointerBusy = false;
    if (!d) return;
    try { d.slider.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    if (!cancelled) {
      var delta = d.target - d.startMaster;
      if (Math.abs(delta) >= 0.005) {
        pendingMaster = clamp(d.target, 0, 1);
        postAction({ type: 'volume_step', delta: Number(delta.toFixed(3)) });
      }
    }
    renderAll();
  }

  // ------------------------------------------------------------------------
  // Click / keyboard delegation
  // ------------------------------------------------------------------------
  function onActionClick(e) {
    var target = e.target;
    if (!target || !target.closest) return;
    var btn = target.closest('[data-act]');
    if (!btn) return;
    var act = btn.dataset.act;
    switch (act) {
      case 'balance-refresh':
        beginBalanceRefresh();
        break;
      case 'sim-query':
        beginSimQuery();
        break;
      case 'game-open':
        openGame();
        break;
      case 'game-close':
        closeGame();
        break;
      case 'game-new':
        gameNew();
        break;
      case 'game-continue':
        gameContinue();
        break;
      case 'game-move':
        gameMove(btn.dataset.dir);
        break;
      case 'panel-open':
        openPanel();
        break;
      case 'panel-close':
        closePanel();
        break;
      case 'toggle-card':
        toggleCard(btn.dataset.key);
        break;
      case 'span':
        cycleSpan(btn.dataset.key);
        break;
      case 'layout-reset':
        resetLayout();
        break;
      case 'tidy':
        tidyLayout();
        break;
      case 'mode-fixed':
        setSizeMode('fixed');
        break;
      case 'mode-free':
        setSizeMode('free');
        break;
      case 'toggle-add':
        toggleAddVisible();
        break;
      case 'toggle-lyrics':
        toggleLyrics();
        break;
      case 'app-quit':
        postAction({ type: 'quit' });
        closePanel();
        break;
      case 'mute': {
        var v = state.volume || {};
        var cur = pendingMuted != null ? pendingMuted : !!(v.muted || v.masterMuted);
        pendingMuted = !cur;
        postAction({ type: 'volume_mute' });
        renderAll();
        break;
      }
      case 'volapp': {
        var pid = num(btn.dataset.pid);
        var dir = btn.dataset.dir === 'up' ? 1 : -1;
        if (usingMock && pid != null && state.volume) {
          var sessions = (state.volume.sessions || []).map(function (s) {
            if (num(s.pid) !== pid) return s;
            return Object.assign({}, s, {
              volume: clamp((num(s.volume) || 0) + dir * 0.05, 0, 1)
            });
          });
          state.volume = Object.assign({}, state.volume, { sessions: sessions });
          renderAll();
        }
        postAction({ type: 'volapp', pid: pid, direction: btn.dataset.dir });
        break;
      }
      case 'media': {
        var action = btn.dataset.media;
        if (usingMock && state.media) {
          if (action === 'play') {
            state.media.status = mediaKind(state.media.status) === 'playing' ? 'Paused' : 'Playing';
          }
          renderAll();
        }
        postAction({ type: 'media', action: action });
        break;
      }
      default:
        break;
    }
  }

  function onKeyDown(e) {
    if (gameOpen) {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeGame();
        return;
      }
      if (!e.altKey && !e.ctrlKey && !e.metaKey) {
        var key = String(e.key || '').toLowerCase();
        var dir = key === 'arrowup' || key === 'w' ? 'up'
          : key === 'arrowdown' || key === 's' ? 'down'
          : key === 'arrowleft' || key === 'a' ? 'left'
          : key === 'arrowright' || key === 'd' ? 'right' : '';
        if (dir) {
          e.preventDefault();
          gameMove(dir);
          return;
        }
      }
    }
    if (e.key === 'Escape' && panelOpen) {
      e.preventDefault();
      closePanel();
      return;
    }
    var target = e.target;
    if (!target || !target.classList || !target.classList.contains('slider')) return;
    var cur = pendingMaster != null ? pendingMaster : num(state.volume && state.volume.master);
    if (cur == null) cur = 0;
    var delta = 0;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') delta = -0.05;
    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') delta = 0.05;
    else return;
    e.preventDefault();
    pendingMaster = clamp(cur + delta, 0, 1);
    var fill = target.querySelector('.bar > i');
    if (fill) fill.style.width = Math.round(pendingMaster * 100) + '%';
    postAction({ type: 'volume_step', delta: delta });
  }

  // ------------------------------------------------------------------------
  // Boot
  // ------------------------------------------------------------------------
  var debugFlag = false;
  var queryPanel = false;
  var queryScale = null;
  var queryMode = null;
  var resizeTimer = null;

  function parseQuery() {
    var qs;
    try { qs = new URLSearchParams(location.search); } catch (e) { qs = null; }
    if (!qs) return;
    debugFlag = qs.get('debug') === '1' || qs.get('debug') === 'true';
    queryPanel = qs.get('panel') === '1' || qs.get('panel') === 'true';
    var sc = num(qs.get('scale'));
    if (sc != null) queryScale = sc;
    var qm = qs.get('mode');
    if (qm === 'free' || qm === 'fixed') queryMode = qm;
    if (qs.get('sim') === '0') simEnabled = false;
    if (debugFlag) window.__lumenMessages = window.__lumenMessages || [];
  }

  function installEvents() {
    document.addEventListener('pointerdown', onPointerDown, false);
    document.addEventListener('pointermove', onPointerMove, false);
    document.addEventListener('pointerup', onPointerUp, false);
    document.addEventListener('pointercancel', onPointerCancel, false);
    document.addEventListener('click', onActionClick, false);
    document.addEventListener('keydown', onKeyDown, false);

    panelScrim.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      closePanel();
    });
    if (gameScrimEl) {
      gameScrimEl.addEventListener('pointerdown', function (e) {
        e.preventDefault();
        closeGame();
      });
    }
    if (gameBoardEl) {
      gameBoardEl.addEventListener('pointerdown', function (e) {
        if (e.button != null && e.button !== 0) return;
        gameSwipe = { id: e.pointerId, x: e.clientX, y: e.clientY };
        try { gameBoardEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      });
      gameBoardEl.addEventListener('pointerup', function (e) {
        if (!gameSwipe || gameSwipe.id !== e.pointerId) return;
        var dx = e.clientX - gameSwipe.x;
        var dy = e.clientY - gameSwipe.y;
        gameSwipe = null;
        try { gameBoardEl.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
        if (Math.max(Math.abs(dx), Math.abs(dy)) < 24) return;
        gameMove(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left')
          : (dy > 0 ? 'down' : 'up'));
      });
      gameBoardEl.addEventListener('pointercancel', function () { gameSwipe = null; });
    }

    document.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    function flushOnExit() {
      if (!httpBridge) return;
      var payload = layoutSnapshot();
      rememberLocalLayout(payload);
      try {
        var blob = new Blob([JSON.stringify(payload)], { type: 'application/json' });
        if (navigator.sendBeacon) navigator.sendBeacon(API.layout, blob);
      } catch (e) { /* ignore */ }
    }
    window.addEventListener('beforeunload', flushOnExit);
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') flushOnExit();
    });
    document.addEventListener('selectstart', function (e) { e.preventDefault(); });
    document.addEventListener('dragstart', function (e) { e.preventDefault(); });

    window.addEventListener('wheel', function (e) {
      var t = e.target;
      if (t && t.closest && t.closest('.panel-list')) return;
      e.preventDefault();
    }, { passive: false });

    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        CARD_KEYS.forEach(function (key) {
          var c = cards[key];
          c.x = clamp(c.x, 0, Math.max(0, innerWidth - c.w));
          c.y = clamp(c.y, 0, Math.max(0, innerHeight - c.h));
          applyCardGeometry(key);
        });
        addPos.x = clamp(addPos.x, 0, Math.max(0, innerWidth - M.tileW));
        addPos.y = clamp(addPos.y, 0, Math.max(0, innerHeight - M.tileH));
        applyAddGeometry();
        if (panelOpen) positionPanel();
        postRegion(panelOpen ? 'full' : 'cards', true);
      }, 120);
    });

    // Optional host -> page messages (not required by the contract)
    var wv = window.chrome && window.chrome.webview;
    if (wv && typeof wv.addEventListener === 'function') {
      wv.addEventListener('message', function (ev) {
        var data = ev && ev.data;
        if (typeof data === 'string') {
          try { data = JSON.parse(data); } catch (err) { return; }
        }
        if (!data || typeof data !== 'object') return;
        if (data.type === 'state' && data.payload) {
          var norm = normalizeState(data.payload);
          if (norm) {
            usingMock = false;
            pendingMaster = null;
            pendingMuted = null;
            mergeState(norm);
            observeBalanceRefresh();
            observeSimQuery();
            setConn('live');
            renderIfChanged(true);
          }
        } else if (data.type === 'layout' && data.payload && !layoutLocked) {
          var next = normalizeLayout(data.payload);
          if (next) {
            layoutLocked = true;
            applyLayout(next);
            renderAll();
            postRegion(panelOpen ? 'full' : 'cards', true);
          }
        } else if (data.type === 'request-region') {
          postRegion(panelOpen ? 'full' : 'cards', true);
        }
      });
    }
  }

  function exposeDebug() {
    window.__lumen = {
      getState: function () { return state; },
      getLayout: function () { return layoutSnapshot(); },
      getScale: function () { return scale; },
      getMetrics: function () { return Object.assign({}, M); },
      getRegions: function () {
        return {
          type: 'region',
          mode: (panelOpen || gameOpen) ? 'full' : 'cards',
          scale: round3(scale),
          viewport: { w: innerWidth, h: innerHeight },
          regions: collectRegions()
        };
      },
      isDemo: function () { return usingMock; },
      conn: function () { return connMode; },
      openPanel: openPanel,
      closePanel: closePanel,
      openGame: openGame,
      closeGame: closeGame,
      gameNew: gameNew,
      gameMove: gameMove,
      refreshBalance: beginBalanceRefresh,
      refreshSim: beginSimQuery,
      getGameState: function () {
        return {
          open: gameOpen, board: gameState.board.slice(), score: gameState.score,
          best: gameState.best, won: gameState.won, over: gameState.over
        };
      },
      setGameForTest: function (board) {
        if (!Array.isArray(board) || board.length !== GAME_SIZE * GAME_SIZE) return false;
        gameState.board = board.map(function (v) { return Math.max(0, Math.floor(num(v) || 0)); });
        gameState.score = 0;
        gameState.won = false;
        gameState.over = false;
        gameState.claimed2048 = false;
        gameState.newIndex = -1;
        gameState.mergedIndices = [];
        gameState.initialized = true;
        gameRender();
        return true;
      },
      postRegion: function (mode, force) {
        postRegion(mode || ((panelOpen || gameOpen) ? 'full' : 'cards'), force !== false);
      },
      toggleCard: toggleCard,
      cycleSpan: cycleSpan,
      resetLayout: resetLayout,
      tidyLayout: tidyLayout,
      saveLayout: saveLayout,
      getMode: function () { return sizeMode; },
      setMode: setSizeMode,
      getGuides: function () { return activeGuideRects.slice(); },
      setLyricsForTest: function (lines, synced) {
        lyrics.lines = Array.isArray(lines) ? lines.slice() : [];
        lyrics.synced = !!synced;
        lyrics.loading = false;
        lyrics.error = '';
        lastRenderedLyricIndex = -2;
        renderAll();
      },
      setMediaForTest: function (media) {
        if (state) state.media = media || {};
        syncMediaClock();
        renderAll();
      },
      debugResize: function (key) {
        var it = resizeInteractables[key];
        var out = { hasInteract: typeof interact === 'function', hasInstance: !!it };
        if (it && typeof it.resizable === 'function') {
          try { out.options = it.resizable(); } catch (e) { out.optionsError = String(e); }
        }
        var c = cards[key];
        if (c) {
          var h = c.el.querySelector('.rh-se');
          var r = h ? h.getBoundingClientRect() : null;
          out.se = r ? { x: r.left, y: r.top, w: r.width, h: r.height } : null;
          out.pointer = h ? getComputedStyle(h).pointerEvents : null;
          out.card = { x: c.x, y: c.y, w: c.w, h: c.h };
        }
        return out;
      },
      setFreeSize: function (key, w, h) {
        var c = cards[key];
        if (!c) return false;
        if (sizeMode !== 'free') setSizeMode('free');
        c.w = clamp(Math.round(w), MIN_FREE_W, innerWidth);
        c.h = clamp(Math.round(h), MIN_FREE_H, innerHeight);
        c.x = clamp(c.x, 0, Math.max(0, innerWidth - c.w));
        c.y = clamp(c.y, 0, Math.max(0, innerHeight - c.h));
        applyCardGeometry(key);
        renderCard(key);
        syncModeStore();
        saveLayout();
        postRegion(panelOpen ? 'full' : 'cards', true);
        return true;
      },
      setFreeRect: function (key, x, y, w, h) {
        var c = cards[key];
        if (!c) return false;
        if (sizeMode !== 'free') setSizeMode('free');
        c.x = clamp(Math.round(x), 0, Math.max(0, innerWidth - MIN_FREE_W));
        c.y = clamp(Math.round(y), 0, Math.max(0, innerHeight - MIN_FREE_H));
        c.w = clamp(Math.round(w), MIN_FREE_W, Math.max(MIN_FREE_W, innerWidth - c.x));
        c.h = clamp(Math.round(h), MIN_FREE_H, Math.max(MIN_FREE_H, innerHeight - c.y));
        applyCardGeometry(key);
        renderCard(key);
        syncModeStore();
        saveLayout();
        postRegion(panelOpen ? 'full' : 'cards', true);
        return true;
      },
      setAddVisible: function (visible) {
        addVisible = !!visible;
        applyAddVisibility();
        syncModeStore();
        saveLayout();
        postRegion(panelOpen ? 'full' : 'cards', true);
      },
      render: renderAll,
      setSpan: function (key, span) {
        var c = cards[key];
        var ns = normSpan(span);
        if (!c || !ns) return false;
        layoutLocked = true;
        c.span = ns;
        applyCardGeometry(key);
        renderCard(key);
        saveLayout();
        postRegion(panelOpen ? 'full' : 'cards', true);
        return true;
      },
      applyLayoutJSON: function (raw) {
        var next = normalizeLayout(raw);
        if (!next) return false;
        layoutLocked = true;
        applyLayout(next);
        renderAll();
        postRegion(panelOpen ? 'full' : 'cards', true);
        return true;
      },
      setScale: function (s) {
        setScale(s);
        layout = defaultLayout();
        applyLayout(layout);
        renderAll();
      }
    };
  }

  function init() {
    parseQuery();
    setScale(queryScale == null ? SCALE_DEFAULT : queryScale);
    buildCards();
    applySizeModeAttr();
    updateModeUI();
    syncResizeInteractions();

    state = makeMockState();
    layout = defaultLayout();
    applyLayout(layout);
    addPos.x = layout.add ? layout.add.x : 0;
    addPos.y = layout.add ? layout.add.y : 0;
    applyAddVisibility();
    applyAddGeometry();
    if (queryMode && queryMode !== sizeMode) setSizeMode(queryMode);
    renderPanel();
    renderAll();
    gameNew();
    setConn('demo');

    installEvents();
    startLyricsClock();
    exposeDebug();

    postRegion('cards', true);
    // Late-attached host message handlers: repeat the region a few times.
    setTimeout(function () { postRegion(panelOpen ? 'full' : 'cards', true); }, 500);
    setTimeout(function () { postRegion(panelOpen ? 'full' : 'cards', true); }, 1600);

    if (httpBridge) {
      fetchLayoutOnce();
      pollState();
    } else {
      setConn('demo');
    }

    if (queryPanel) setTimeout(openPanel, 120);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
