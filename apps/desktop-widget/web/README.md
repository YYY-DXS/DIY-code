# Lumen Desktop Cards — WebView2 front-end

The seven-card desktop widget (weather, DeepSeek balance, system, volume, music,
battery, calendar) implemented as a **full-screen transparent HTML page** for a
WebView2 desktop-layer host. No frameworks, no external network assets, system
fonts only, inline SVG icons.

- **Look:** Direction B (near-black Linear/Raycast) from `docs/design-review.md` —
  opaque `#0b0d11` cards, 1 px `rgba(255,255,255,.10)` ring, 13 px radius,
  `#8ab4ff` blue accent, green only for positive/live state, amber warnings.
- **Geometry:** at `scale = 0.55` → 1×1 `143×110`, 1×2 `143×227`, 2×1 `293×110`,
  gap `7 px`. `scale` comes from `GET /layout` (`0.55 … 1.35`, default `0.55`).
- **Size modes (v7):** fixed mode uses 1×1 / 1×2 / 2×1 and the grip; free mode
  uses arbitrary pixel sizes with eight Interact.js resize edges and min sizes.
  Both modes keep separate layouts; switching is in the add/hide panel.
- **Smart guides (v7):** while dragging or resizing, edges/centers snap to other
  cards, the add tile, viewport margins and faint grid lanes within 6 px; hold
  `Alt` to disable snapping.
- **Page:** transparent full-screen canvas, absolutely positioned cards, plus an
  8th "＋ 添加组件" tile in the empty grid cell and an add/hide panel that is
  part of the page (its rect is reported to the host while open).

## Files

| File | Purpose |
|---|---|
| `index.html` | page shell: card stage, guides layer, add tile, add/hide panel, demo badge, region-debug layer |
| `style.css` | Direction B tokens, card anatomy, typography ramp, panel, grip, resize handles, guides |
| `app.js` | data polling + mock fallback, layout GET/POST, drag/guides, dual size modes, Interact.js resize, panel, actions, region messages |
| `vendor/interact.min.js` | Interact.js 1.10.27 (MIT), vendored for offline use |
| `README.md` | this contract |

## Run it

### 1. Static demo (no host, no server)

Open `web/index.html` directly (double-click or `start web\index.html`).
`file://` is detected, HTTP polling is disabled and the page renders built-in
mock data with a small "演示数据 · 未连接 /state" badge; the mock is gently
animated so the layout feels alive. Drag / snap / Alt / resize / panel / volume
controls all work locally (persistence and actions are no-ops without a bridge).

Debug flags (query string, demo only):

| Flag | Effect |
|---|---|
| `?debug=1` | draw region rectangles, set `window.__lumenMessages` |
| `?panel=1` | open the add/hide panel on load (screenshot helper) |
| `?sim=0` | freeze the demo simulation |
| `?scale=0.7` | initial scale until `/layout` provides one |

### 2. Bridge mode (WebView2 host)

The host must serve this directory over **HTTP(S)** (e.g. WebView2
`SetVirtualHostNameToFolderMapping`) and route `/state`, `/layout`, `/action`
on the **same origin**. When the page is loaded over `http:`/`https:` it starts
polling `GET /state` every second and loads the saved layout from `GET /layout`.

Host requirements:

1. Full-screen WebView2 at screen `(0,0)`; CSS pixels == host pixels
   (set the controller's rasterization scale / DPI awareness consistently).
2. `CoreWebView2Controller.DefaultBackgroundColor = Color.Transparent` and let
   the page stay transparent — the page never paints a background.
3. Relay `window.chrome.webview.postMessage` region messages into the input
   hit-region: `mode: "full"` → whole viewport accepts input; `mode: "cards"`
   → only the reported rectangles do, everything else is click-through.
4. Keep `/state` cheap (the page polls at 1 Hz); POST bodies are small JSON.
5. Optional: send content back to the page with
   `webview.CoreWebView2.PostWebMessageAsString(...)` (see "Optional host →
   page messages").

## Bridge API

Endpoints are root-absolute (`/state`, `/layout`, `/action`); the page should be
served at any path on the same origin.

### `GET /state` — card data (polled every ~1 s)

Canonical shape is **nested by card**; the page also accepts the flat `cards.py`
snapshot (`city`/`temp`/… at top level), an `state` wrapper, and an `extra`
wrapper for `volume`/`media`/`battery`/`calendar`. Arrays are replaced, objects
are merged, so partial updates are fine.

```json
{
  "scale": 0.55,
  "weather": {
    "city": "杭州", "desc": "晴", "temp": 11, "temp_max": 13, "temp_min": 7,
    "aqi": 40, "feels": null, "humidity": 68, "wind": 2.5, "rain_prob": null,
    "updated": "21:20", "offline": false, "weather_source": "中国天气网"
  },
  "balance": {
    "balance_total": 14.51, "balance_currency": "CNY", "balance_delta": 1.4,
    "balance_updated": "09:24", "balance_available": true,
    "balance_granted": 12, "balance_topped": 2.51, "balance_interval": 5
  },
  "system": {
    "cpu": 93, "mem_pct": 89, "disk_pct": 77,
    "mem_used_gb": 14.2, "mem_total_gb": 16,
    "disk_used_gb": 456, "disk_total_gb": 592, "disk_name": "C:",
    "cpu_history": [12, 30, 22, 40, 55, 42, 38, 44, 42],
    "mem_history": [55, 58, 60, 59, 61, 61],
    "disk_history": [33, 33, 33, 33]
  },
  "volume": {
    "device": "HUAWEI FreeBuds 6i", "master": 0.6, "muted": false,
    "sessions": [
      { "pid": 4021, "name": "Microsoft Edge", "volume": 0.30 },
      { "pid": 8820, "name": "QQ音乐", "volume": 0.38 }
    ]
  },
  "media": {
    "title": "Midnight City", "artist": "M83", "album": "Midnight City (Remix EP)",
    "status": "Playing", "position": 62, "duration": 224, "app": "Spotify"
  },
  "battery": [
    { "name": "HUAWEI FreeBuds 6i", "percent": 60 }
  ],
  "calendar": {
    "today": "11月22日",
    "events": [ { "when": "14:00", "title": "设计评审" } ],
    "error": "", "name": "我的日历"
  }
}
```

Key notes / accepted aliases:

| Card | Keys (all optional) | Notes |
|---|---|---|
| weather | `city, desc, temp, temp_max, temp_min, aqi, feels, humidity, wind, rain_prob, updated, offline, weather_source` | `temp` is °C number; `aqi` gets a semantic colour; `offline: true` shows amber state |
| balance | `balance_total, balance_currency ("CNY"/"USD"), balance_delta, balance_updated, balance_available, balance_granted, balance_topped, balance_interval` | `balance_delta` renders the "24h ±x.xx" pill (negative → amber) |
| system | `cpu, mem_pct, disk_pct, mem_used_gb, mem_total_gb, disk_used_gb, disk_total_gb, disk_name, cpu_history, mem_history, disk_history` | values ≥ 90 % render amber; histories are sparklines (last 40 points used) |
| volume | `device, master (0..1), muted, sessions[{pid,name,volume (0..1)}]` | `masterMuted` is accepted as an alias for `muted` |
| media | `title, artist, album, status, position (s), duration (s), app, error` | `status` accepts `Playing`/`Paused`/`Stopped` (or 正在播放/已暂停); `app` is the source app id |
| battery | array of `{name, percent}` | optional per-item `left/right/estimate` are rendered when present (demo uses them); otherwise a compact footer is shown |
| calendar | `today ("11月22日" or "YYYY-MM-DD"), events[{when,title}], error, name` | weekday/year are derived locally; a non-empty `error` is shown as the empty-state line |

`scale` in `/state` is only used before `/layout` arrives (layout wins).

### `GET /layout` — saved layout (once at startup)

```json
{
  "scale": 0.55,
  "cards": {
    "weather":  { "x": 1016, "y": 11,  "span": [1, 2], "visible": true },
    "balance":  { "x": 1166, "y": 11,  "span": [1, 1], "visible": true },
    "system":   { "x": 1316, "y": 11,  "span": [1, 2], "visible": true },
    "volume":   { "x": 1466, "y": 11,  "span": [1, 2], "visible": true },
    "music":    { "x": 1616, "y": 11,  "span": [2, 1], "visible": true },
    "battery":  { "x": 1166, "y": 128, "span": [1, 1], "visible": true },
    "calendar": { "x": 1616, "y": 128, "span": [1, 1], "visible": true }
  },
  "add": { "x": 1766, "y": 128 }
}
```

- `x`,`y` are CSS pixels relative to the full-screen host `(0,0)` (top-left of
  the card). `span` is `[w,h]` with `w,h ∈ {1,2}` and exactly one of
  `1x1`, `1x2`, `2x1`.
- `add` is the "＋" tile (always 1×1). If missing, the page places it in the
  default empty grid cell.
- Accepted fallbacks: `positions: {key:[x,y]}`, `spans: {key:[w,h]}`,
  `hidden: [key]`, `cards: [{id,x,y,span,visible}]`, or the shipped
  `config.json` document itself (`scale` + `cards.positions/spans/hidden`).
- If the endpoint is missing, the page keeps its built-in default layout
  (6×2 grid, right-aligned, one empty cell for the add tile) and never blocks.

### `POST /layout` — persist layout

Sent after every drag drop, resize, add/hide toggle and "重置布局":
`Content-Type: application/json`, body:

```json
{
  "scale": 0.55,
  "viewport": { "w": 1920, "h": 1040 },
  "cards": {
    "weather": { "x": 1060, "y": 40, "span": [1, 2], "visible": true }
  },
  "positions": { "weather": [1060, 40] },
  "spans": { "weather": [1, 2] },
  "hidden": [],
  "add": { "x": 1766, "y": 128, "span": [1, 1], "visible": true }
}
```

`cards` is canonical; `positions` / `spans` / `hidden` are the `config.json`
compatible maps (same shape `cards.py` already writes). The host should persist
them and return the same document from `GET /layout` next boot.

### `POST /action` — user actions

Exactly these four payloads (no extra keys), matching `cards.py` semantics:

```json
{ "type": "volume_step", "delta": 0.05 }
{ "type": "volume_mute" }
{ "type": "volapp", "pid": 4021, "direction": "up" }
{ "type": "media", "action": "prev" }
```

| Action | Trigger | Host handling |
|---|---|---|
| `volume_step` | master slider click/drag, arrow keys on the slider (±0.05) | add `delta` (fraction −1…1) to master volume, clamp 0…1 |
| `volume_mute` | speaker button on the volume card | toggle master mute |
| `volapp` | per-session −/+ buttons (revealed on hover) | adjust session `pid` volume by ±0.05 |
| `media` | prev / play-pause / next buttons on the music card | `action` ∈ `prev` \| `play` \| `next`; `play` toggles play/pause |

### Page → host message: input regions

Posted through `window.chrome.webview.postMessage` only when
`window.chrome?.webview` exists; otherwise a silent no-op. Coordinates are CSS
pixels relative to the full-screen host `(0,0)`.

```json
{
  "type": "region",
  "mode": "cards",
  "scale": 0.55,
  "viewport": { "w": 1920, "h": 1040 },
  "regions": [
    { "id": "weather", "kind": "card", "x": 1016, "y": 11, "w": 143, "h": 227, "span": [1, 2] },
    { "id": "add", "kind": "add", "x": 1766, "y": 128, "w": 143, "h": 110 },
    { "id": "panel", "kind": "panel", "x": 790, "y": 313, "w": 340, "h": 454 }
  ]
}
```

- `mode: "cards"` — normal state: hit region = union of `regions`; everything
  else click-through. Posted on load (repeated at ~0.5 s and ~1.6 s so a late
  host message handler still receives it), after drag/resize, after add/hide,
  after "重置布局", on window resize, and when the panel closes.
- `mode: "full"` — posted when a card drag starts and while the add/hide panel is
  open: the host should let the whole viewport accept input (the pointer must keep
  moving outside the original card rect during a drag, and the panel needs its
  dismiss backdrop). Includes the panel rect as `kind: "panel"` while open.
- Hidden cards are omitted; the add tile is always present.
- Rounding: integer pixels; `scale`/`viewport` included for host-side checks.

### Optional host → page messages

Not required, but supported if the host wants push updates or wants the page to
re-announce regions after attaching:

```js
{ "type": "state", "payload": { /* same shape as GET /state */ } }
{ "type": "layout", "payload": { /* same shape as GET /layout */ } }
{ "type": "request-region" }
```

`request-region` makes the page post its current region message again.

## Interaction spec (implemented)

- **Drag:** pointer-down on the card body (not on buttons/the grip) → pointer
  capture, free movement, card raised to front. Drag start posts `mode:"full"`.
  On release it snaps to a 40 px grid for 1×1 cards, 20 px for 1×2/2×1; holding
  **Alt** drops at the exact position. It then `POST /layout` and re-posts the
  `mode:"cards"` region.
- **Resize:** the bottom-right icon-only grip (24×24 hit area, hover-revealed)
  cycles `1×1 → 1×2 → 2×1 → 1×1`, keeping the top-left corner in place,
  persists and re-reports regions.
- **Add / hide panel:** the 8th "＋ 添加组件" tile opens a centered panel that
  lists all seven cards with their live visibility; clicking a row toggles the
  card (persists + updates regions), the backdrop or `Esc` closes. While open,
  regions are reported with `mode:"full"` and the panel rectangle.
- **Volume card:** the master bar is a real slider (click/drag/arrow keys) that
  emits `volume_step`; the speaker button emits `volume_mute`; session rows
  reveal −/+ on hover and emit `volapp`.
- **Music card:** prev / play-pause / next emit `media`.
- Hit targets for all icon buttons are ≥ 24×24 CSS px at `scale 0.55`.
- No scrollbars, no text selection, no native context menu, no drag-and-drop of
  images: the page is a passive transparent canvas.

## Window `__lumen` debug hook

Exposed for host-side QA only (no effect on normal use):

```js
window.__lumen.getState()            // current merged state
window.__lumen.getLayout()           // canonical layout snapshot (as POSTed)
window.__lumen.getScale()
window.__lumen.getMetrics()          // tile/gap/type sizes for the current scale
window.__lumen.getRegions()          // { type:'region', mode, scale, viewport, regions }
window.__lumen.postRegion(mode, force)
window.__lumen.openPanel() / closePanel()
window.__lumen.toggleCard(key) / cycleSpan(key) / resetLayout()
window.__lumen.setSpan(key, [w,h])   // debug only
window.__lumen.applyLayoutJSON(obj)  // debug only, same shape as GET /layout
window.__lumen.setScale(n)           // debug only (0.55 … 1.35)
```

## Design notes (Direction B)

- Surface `#0b0d11` (opaque) + a 1 px `rgba(255,255,255,.10)` ring and a 1 px
  inner top highlight; no shadow (elevation via surface contrast), no white
  icon chips, no permanent diagonal grip scratches.
- Accent `#8ab4ff` for the single "accent moment" per card (AQI, delta pill,
  master meter, play button, battery meter, event count); green `#5cd7a0` is
  reserved for positive/live state (connected, playing, balance available);
  amber `#f0b45e` for warnings (CPU ≥ 90 %, negative delta, low battery, muted,
  offline).
- Type ramp in live px at `scale 0.55`: kicker 10, label 9, micro 8, body 10,
  value 12–13, hero 22–28 (weather 27, calendar 28, volume 24, balance/battery 22).
  Sizes scale with `scale` between 0.55 and 1.35 with clamps so they never drop
  below the compact tier.
- Card anatomy: one kicker + one supporting line + hero + bottom-anchored footer.
  Music is the exception by design: the track title *is* the kicker (2×1 has no
  separate card title).
- Spans are all supported for all seven cards: widgets reflow into compact
  (1×1), tall (1×2) and wide (2×1) variants with the same data.

## Known constraints

- Bridge endpoints only work when the page is served over HTTP(S) on the same
  origin as the API; `file://` is intentionally the static demo (no polling, no
  persistence, no action POSTs).
- `scale` is clamped to `0.55 … 1.35`; below 0.55 the compact typography tier
  can no longer fit its 24 px hit targets and required text sizes.
- Cards may overlap freely (like `cards.py`); interacting with a card raises it,
  but a fully covered card (or grip) cannot be clicked until it is moved.
- The panel has a fixed 340 px width (independent of card scale), max 340 px or
  viewport-width − 24 px.
- Only the primary screen is assumed (`x,y` are page CSS pixels).
- Icons are inline SVG; no external fonts, images or network assets.

## QA

`_staging/lumen-web/qa.mjs` drives headless Edge over CDP against this page
(no extra packages) and currently passes **83/83** checks covering geometry,
typography, region messages, drag/snap/Alt, resize cycle, panel, all four
actions, live `/state` + `/layout` + POST persistence, and clip/overflow
detection at 0.55 / 0.7 / 1.0 and every span. Screenshots from the run
(`shot-default.png`, `shot-panel.png`, `shot-all-1x1.png`, `shot-all-1x2.png`,
`shot-all-2x1.png`, `shot-scale-0.7.png`, `shot-scale-1.0.png`,
`shot-live-0.7.png`) are in `_staging/lumen-web/`.

Run: `node _staging/lumen-web/qa.mjs` (launches `msedge --headless=new`).
