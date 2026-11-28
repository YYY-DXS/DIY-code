# Lumen Desktop Cards — Visual Design Review & Optimization Proposal

**Scope:** the seven dark desktop cards rendered by `cards.py` (weather, balance, system, volume, music, battery, calendar).
**Constraints:** proposal only — no changes to `cards.py`, `widget.py`, `config.json` or `README.md` in this pass.
**Inputs:** live screenshot `.tmp/dark-layered2.png`, renderer `_github/DIY-code/apps/desktop-widget/cards.py`, style references `.tmp/codex-ref.jpg` and `Desktop/未命名.html`, plus the earlier `.tmp/` iterations (`glass-desktop*.png`, `ui-architectures.png`, `vectra-grid-final.png`).
**Deliverables:** this document + [`design-board.png`](design-board.png) (1800×1100, three variants of the same 7-card set).

---

## 1. Executive summary

The *direction* of the current dark cards is right, but the screenshot is dominated by rendering defects rather than design decisions:

1. **Alpha is being destroyed on the paint path.** The screenshot contains **6.1 % pure-white pixels on the 1×2 system card and 9.4 % on the 1×1 balance card** (`#FFFFFF`, measured after cropping each card from `.tmp/dark-layered2.png`). Those are not "bright accents": they are the intended 7 %-white icon wells and the 59 %-white 1 px outline **blown out to solid white** by non-premultiplied alpha (`present_layered`, `cards.py:190-228`) or by the RGBA→RGB conversion in the GDI path (`cards.py:817-846`). Until this is fixed, no visual polish can be judged.
2. **Typography collapses at the user's current scale.** Live scale is `0.55`, so a 1×1 card is **143×110 px**. With the renderer's 9 px font floor (`widget.py:645`) and the scale-then-clamp logic (`cards.py:2140-2166`), roughly **90 % of all text renders at 9 px**: card titles, subtitles, labels and values are all the same size. The only surviving hierarchy is a 14–17 px hero number. Apple's HIG explicitly asks for ≥ 11 pt text in widgets ([Apple HIG — Widgets](https://developer.apple.com/design/human-interface-guidelines/widgets)); 143 px cards are smaller than an iOS *small* widget (158–170 pt), so a dedicated compact type tier is required rather than scaling one design down.
3. **There is no shared card system.** Seven renderers each position text in absolute `* scale` offsets, with five different accent uses and four different data colours. `_card_shell`, `_tile_shell`, the gallery and the renderers each carry their own radii, borders and colour literals.

**Recommendation.** Ship **Direction B (near-black Linear/Raycast)** as the default theme first because it is visually robust over any wallpaper *and* survives both paint paths; keep **Direction A (dark glass/acrylic)** as the visual north star to graduate to after the alpha fix, and **Direction C (warm graphite/Codex)** as an optional theme. All three directions share **one layout + typography system**; only tokens and surface treatment change. The concrete card anatomy for all three is on [`design-board.png`](design-board.png).

![Three visual directions for the same 7-card set](design-board.png)

---

## 2. Current state, measured

The running instance (publish build, `scale: 0.55`) renders:

| Card | Span | Live size | Text that survives | Notes |
|---|---|---|---|---|
| weather | 1×2 | 143 × 227 | hero 17 px; everything else 9 px | 4 metric rows stacked, trailing empty area |
| balance | 1×1 | 143 × 110 | amount 14 px; everything else 9 px | delta/status/last-updated compete |
| system | 1×2 | 143 × 227 | row values 9 px | 3 rows with bars + sparklines |
| volume | 1×2 | 143 × 227 | hero 17 px; everything else 9 px | 2–5 session rows + 3 text buttons |
| music | 2×1 | 293 × 110 | title 9 px | wide card with left-aligned content only |
| battery | 1×1 | 143 × 110 | percent 14 px; rest 9 px | bar + 2 footer lines |
| calendar | 1×1 | 143 × 110 | day 10 px; rest 9 px | 2 event rows |

Measured/derived facts used throughout this review:

- Card geometry: `TILE_W=260`, `TILE_H=200`, `CARD_GAP=12`, `scale=0.55` → 143×110, 1×2 = 143×227, 2×1 = 293×110, outer gap ≈ 7 px (`cards.py:33-51, 2185-2190`).
- Radius: `CARD_THEME["RADIUS"]=26` × 0.55 ≈ **14 px**. The shell and the window region are kept aligned today only because `render_custom` temporarily copies `CARD_THEME` onto `W.RADIUS` (`cards.py:810-815, 2140-2166`); the drag shadow (`W.RADIUS + 4`), the gallery (`20/12/9`) and the old widget canvas (`34`) use separate hard-coded radii. A token refactor must route paint, region, shadow and gallery through one value.
- Font floor: `MIN_FONT_PX = 9` with `font(size)` clamping to 9 (`widget.py:645, 674-690`). Render path: design size × `scale` × `font_factor` (1.12 tall / 1.16 wide) → clamp.
- Icon well: `ICON_SLOT = 64` (`cards.py:39`) → **35 px well on a 143 px card (24.5 % of card width)**, filled `(255,255,255,18)` and outlined `(255,255,255,38)` (`cards.py:286-291`).
- Shadow: created with a 10 px margin (`cards.py:231-259`, `CARD_MARGIN=10`) but `CardWindow` crops exactly to the card rectangle (`cards.py:749-751`), so **the drop shadow is never shown**; in the layered path the desktop just sees the card's own edge.
- Text buttons: 20 logical px tall → **11 px live hit height** (`cards.py:271-283, 545-586, 604-630`) — far below the 24×24 CSS px target size in WCAG 2.2 ([WCAG 2.2 SC 2.5.8](https://www.w3.org/TR/WCAG22/#target-size-minimum)).
- Colour usage in the current render: mint green (`GOOD`) is used for icons, bars, status, delta, buttons and AQI simultaneously; the system card adds a second orange and a third blue for its three data series (`cards.py:477`).

Why the screenshot looks "rough" despite reasonable theme values: the intended design (`FG 242,246,252` on `BG 20,25,33` ≈ 16:1 contrast) is fine, but **the 7 %-white glass details are painted as 100 % white and the 8 px labels are invisible at 143 px card width**. It reads as a mock-up with placeholder chips, not like the frosted reference.

---

## 3. Root-cause audit of the "rough rendering"

| # | Symptom in screenshot | Evidence | Root cause | Fix direction (no code written here) |
|---|---|---|---|---|
| R1 | Icon wells are solid white; 1 px outline is pure white; top highlight is a white scratch | 6–9 % of card pixels are exactly `#FFFFFF`; crops of `.tmp/dark-layered2.png` | **Non-premultiplied alpha**: `present_layered()` hands straight BGRA to `UpdateLayeredWindow` with `AC_SRC_ALPHA` (`cards.py:190-228`). Layered windows expect premultiplied alpha, so any white at α<255 saturates to white (`255 + dst·(1-α)`, clipped). | Premultiply RGB by A before upload (`r*a/255 …`), or switch to the RGB/composited path and design with **opaque** tokens (see R2). Validate with one test card. |
| R2 | (Would occur in native/Progman mode) every translucent detail becomes solid | `set_paint_image()` does `image.convert("RGB")` (`cards.py:817-846`) | **Alpha discarded** on the GDI/DIB path; `255,255,255,18` → pure white, 59 % border → pure white, 31 % shadow → black block. | Either keep one alpha-capable paint path, or make the theme **alpha-optional**: all surfaces opaque, translucency simulated by precomputed gradients. |
| R3 | Titles, labels and values are the same size; tiny text unreadable | Type probe: 143 px card → title 13·0.55=7.2 → clamped 9; label 8·0.55=4.4 → clamped 9 | **Typography collapse** at low scale + a 9 px minimum (`widget.py:645`, `cards.py:2140-2166`). | Define a type ramp in *live pixels* with a compact tier and a floor of 10 px for CJK; do not scale one 260 px design down. |
| R4 | Huge white rounded squares dominate each card | Icon well 35 px wide (24.5 % of card) | Constant `ICON_SLOT=64` is scaled but not re-proportioned; the well is a filled container. | 16–18 px stroke icons with **no container**; accent reserved for data, not iconography. |
| R5 | Cards look pasted flat, no elevation | Shadow layer exists but is cropped off | `_card_shell` margin is cropped by `image.crop((left, top, left+w, top+h))` (`cards.py:749-751`). | Remove the shadow (B/C rely on a 1 px ring) or enlarge the window by 12 px and update `WM_NCHITTEST` alpha threshold. |
| R6 | Tiny "− / + / 静音 / 播放 / << / >>" pills | 28–52 px wide, 11 px tall hitboxes | Absolute `_small_button` rects inside a 143 px card; text labels at 9 px. | Icon buttons with a ≥24×24 px hit area (or remove volume ± entirely, open mixer on click). |
| R7 | Bottom-right diagonal "scratches" | `_with_grip` draws 3 diagonal white lines on every spannable card (`cards.py:796-808`) | Resize affordance rendered permanently at 72 alpha. | Show a 2-dot grip only on hover, or rely on drag-anywhere + drag-to-span; remove the permanent strokes. |
| R8 | Green means five different things; system card uses green/orange/blue | Accent appears in 5 of 7 cards with different semantics | No semantic token layer; data palette hard-coded (`cards.py:53-62, 477`). | One accent per theme; use colour only for state (normal / warn / error). Data series stay monochrome. |
| R9 | Duplicate or truncated labels ("音乐" + "已暂停", "耳机 (HUAWEI Fre…", "主音量") | 8 px ellipsis in `_ellipsis` and `_tile_shell` | Title/subtitle pattern reused everywhere even where the data already implies it. | One kicker + one supporting line per card; short device alias; no 8 px ellipsis. |
| R10 | Tall cards have large empty bottoms; content is top-heavy | Fixed `* scale` y positions in renderers | No layout container/flex; tall branch just adds rows. | Anchor a footer row at the card bottom; distribute blocks on a 4 px baseline grid. |
| R11 | Volume card is crowded; weather card has five stacked rows | Rows step 34·0.55 ≈ 19 px; card is 227 px tall | Renderers were designed for the old 420 px canvas, then squeezed. | Compact tier: 2×2 metric grid for weather, max 3 session rows for volume, footer for state. |
| R12 | Window corners, drag shadow and gallery can disagree with the card radius | Card paint and `SetWindowRgn` agree only via a temporary override; shadow uses `W.RADIUS + 4`, gallery hard-codes 20/12/9 | Multiple radius sources: `W.RADIUS`, `CARD_THEME["RADIUS"]`, gallery literals (`cards.py:1968-1987, 1136-1205`) | One radius token feeds paint, `SetWindowRgn`, drag shadow and gallery. |

> **R1/R2 are P0.** They are the reason the current cards read as "white blocks on black" instead of "dark glass". Fixing only R1 (premultiply) will immediately restore the intended 7 % wells and 59 % outline — *then* the aesthetic decisions below matter.

---

## 4. Five visual systems compared

The five candidate languages, evaluated for a **143 px card on a busy dark-blue anime wallpaper**, with click-through/hit-region constraints of a desktop-layer widget:

| System | Surface & material | Radius / type | Accent & colour | Strength for Lumen | Risk for Lumen |
|---|---|---|---|---|---|
| **Windows 11 Fluent (Acrylic / Mica)** | Frosted glass tint, mode-aware; Acrylic is for *transient* surfaces, Mica for long-lived windows. Real blur needs DWM composition ([Microsoft Learn — Materials](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/materials), [Fluent 2 Material](https://fluent2.microsoft.design/material)) | 8 px corner radius at 1×; Segoe UI Variable; 12/14/20/28 ramp | Single system accent; neutral greys dominate | Users already understand it; matches the "frosted" reference intent; the reference mock `.tmp/codex-ref.jpg` is essentially this material in dark mode | True acrylic cannot be reproduced by a per-pixel layered window; must be *simulated* (tint + highlight + grain). On the current anime wallpaper, too much transparency hurts legibility. |
| **Apple WidgetKit (small / medium)** | Full-color or **clear** appearance: desaturated, translucent, highlight edges, Liquid Glass ([Apple HIG — Widgets](https://developer.apple.com/design/human-interface-guidelines/widgets)) | Continuous rounded corners; 16 pt standard margin; system font; avoid < 11 pt | Brand tint only for one element; content drives colour | Best reference for *glanceable hierarchy*: one hero number, a short supporting line, one footer meta. Small widget = 158–170 pt — close to our 143 px card | Margins of 16 pt on a 143 px card are 11 % per side; our current 7.7 px padding is too tight. Typography guidance (≥11 pt) forces a compact tier at 0.55 scale. |
| **Linear / Raycast near-black** | Flat near-black canvas (`#08090A` marketing / `#0D0E10` app), 1 px light rings and ring shadows; *darkness as space*; Inter with a distinctive 510 weight; Raycast uses `1px solid rgba(255,255,255,.08)` borders and 8 px fields ([Linear design-system notes](https://github.com/nexu-io/open-design/blob/de6d2c072a18dfef80ecad4a455b31f0d5aca090/design-systems/linear-app/DESIGN.md), [Raycast design-system notes](https://github.com/VoltAgent/awesome-design-md/blob/f6f44a9159d09e13fa0b5d3d9f15c20a9fbb3be1/design-md/raycast/DESIGN.md)) | 8–13 px radius; Inter/SF Mono; 11–13 px UI text; mono caps for labels | One saturated accent (usually per-product), everything else neutral | The most reliable over any wallpaper, and **alpha-free** — immune to R1/R2; reads as a precision instrument; dense but calm | Persona is "tool", not "desktop decoration"; needs a strong accent choice (indigo default) to avoid a dead black rectangle. |
| **Vectra-style desktop tile** | Real desktop layer (Z-order below all windows), click-through outside card outline, **mica / glass / solid** material with the base derived from the live wallpaper; snapping, guides and grid computed locally ([Vectra project](https://github.com/MacroSTAR-Org/Vectra), [product page](https://macrostar.top/products/vectra/), internal study `.tmp/ui-architectures.png`) | Tile-first; icon/one-number emphasis; small radii | Material follows wallpaper; one accent per tile | Exactly the product category Lumen is in — validates "cards belong to the wallpaper, not to a window"; click-through + Z-order are design constraints, not just code | Wallpaper-derived material is expensive and requires real backdrop sampling; if implemented badly it becomes mud. Vectra-like "one tile = one idea" is a useful cap on density. |
| **Codex terminal (warm graphite)** | Charcoal / graphite surface, cream text, amber accent, monospace metadata, calm and low-blue-light ([OpenAI Codex CLI](https://github.com/openai/codex)) | 8–10 px radius, hairline warm border; mono labels + humanist numbers | Amber + cream; semantic colours muted | Calm for long sessions; distinct from the sea of blue-grey dark UIs; highly legible cream-on-graphite (13–15:1) | Warm palette clashes with cool wallpapers unless area is controlled; "terminal" styling can look dated if used with the wrong typeface. |

### 4.1 Fit verdict

| | A — Dark glass | B — Near-black Linear | C — Warm graphite |
|---|---|---|---|
| Screenshot-legibility on this wallpaper | medium (needs ≥80 % tint) | **high** | high |
| Fidelity to the desired reference (`.tmp/codex-ref.jpg`) | **high** | medium | low-medium |
| Implementation risk (alpha path) | high (depends on R1/R2) | **low** (no alpha) | low |
| Personality / "desktop object" feel | **high** | medium | medium-high |
| Density capacity at 143 px | medium | **high** | medium |
| Recommended role | **target theme, phase 3** | **default/ship theme, phase 1** | optional theme, phase 4 |

---

## 5. Recommendation

**Do B first, aim for A, ship C as an alternate.**

1. **One card system, three skins.** Layout, type and spacing are shared (sections 6–8). A/B/C only swap surface tokens (background gradient, border, radius, accent, glass parameters). This prevents the current situation where the gallery, the cards and the old widget canvas each look different.
2. **B is the default** because the live wallpaper is high-frequency (anime scene with a bright window, sunset and dark furniture) and because the current paint path cannot be trusted with alpha. B needs no blur, no shadow and no translucency: a near-black panel with a 1 px ring is always legible and looks intentional.
3. **A is the north star** and should be implemented as *static* glass: semi-transparent dark tint (≥ 80 % opacity), a 1 px top inner highlight, a soft top-left sheen and optional fine grain — **not** a real backdrop blur. True acrylic/Mica is DWM composition and does not survive `UpdateLayeredWindow`; the Vectra approach (sample the wallpaper region, tint/blur it yourself) is the only honest way to get "real" glass in this architecture.
4. **C is a theme**, valuable because it proves the token layer is complete and because it is the most readable at night; it should ship only after A/B so it does not become a third bespoke renderer.

Why not "just fix the white chips and keep the rest"? Because the next-most-visible problems are structural: 9 px type, 35 px icon wells, text buttons, duplicate titles, empty bottoms. The board shows the same data under the three directions with the proposed hierarchy.

---

## 6. Design tokens

### 6.1 Colour — shared semantics

Every card uses only these semantic roles. No renderer should reference literal colours directly.

| Token | Purpose | Usage cap |
|---|---|---|
| `surface.base` | card background (opaque for B/C, tinted for A) | full card |
| `surface.raised` | inner block / metric cell | ≤ 3 per card |
| `text.primary` | hero numbers, values | — |
| `text.secondary` | titles, list rows | — |
| `text.tertiary` | labels, meta, timestamps | ≤ 40 % of text |
| `stroke.subtle` | 1 px card ring, dividers | 1 ring + ≤ 3 dividers |
| `stroke.highlight` | inner top highlight (glass only) | 1 per card |
| `accent` | **one** action/data highlight per card | ≤ 2 elements/card |
| `state.warn` | threshold breach (≥ 90 % CPU, low battery) | value text only |
| `state.good` / `state.bad` | availability / offline | status dot only |
| `track` | empty bar / progress track | all bars |

**Rule:** data series are monochrome (accent). Colour is only semantic. This removes the current green/orange/blue triple in the system card (`cards.py:477`) and the five semantic uses of the same mint.

### 6.2 Colour — variant token sets

| Token | A — Dark glass | B — Near-black | C — Warm graphite |
|---|---|---|---|
| `surface.top` | `#2E3A4A` @ 80 % over wallpaper | `#141518` | `#252320` |
| `surface.bottom` | `#111721` @ 80 % | `#0B0C0E` | `#171614` |
| `stroke.subtle` | `rgba(255,255,255,.18)` | `rgba(255,255,255,.09)` | `rgba(255,255,255,.07)` |
| `stroke.highlight` | `rgba(255,255,255,.20)` top edge | `rgba(255,255,255,.10)` | `rgba(232,213,181,.08)` |
| `text.primary` | `#F4F8FC` | `#F7F8FA` | `#F2EBDD` |
| `text.secondary` | `#B2C0D0` | `#AAAFB9` | `#BEB4A2` |
| `text.tertiary` | `#96A6B8` | `#80858F` | `#968C7C` |
| `accent` | `#5EE0B0` (mint) | `#7C8CFF` (indigo) | `#D9A35C` (amber) |
| `state.warn` | `#E9B26A` | `#F0B45E` | `#E08A68` |
| `state.bad` | `#F07070` | `#F07070` | `#D9785E` |
| `track` | `rgba(255,255,255,.09)` | `rgba(255,255,255,.08)` | `rgba(255,255,255,.07)` |
| radius (live px) | 17 | 12 | 10 |
| shadow | soft, only if window margin added | none (1 px ring) | none |

**Contrast check** (WCAG 2.2 requires 4.5:1 for normal text and 3:1 for large text/icons — [WCAG 2.2 SC 1.4.3](https://www.w3.org/TR/WCAG22/#contrast-minimum)). The rows below use the **worst-case surface** of each theme (the lighter top edge / the brightest glass region), so the values are the guaranteed floor, not the average:

| Surface | text.primary | text.secondary | text.tertiary | accent |
|---|---|---|---|---|
| A on `#2E3A4A` (glass upper bound) | 10.8:1 | 6.2:1 | **4.6:1** | 7.0:1 |
| A on `#111721` (bottom) | 16.8:1 | 9.7:1 | **7.2:1** | 10.9:1 |
| B on `#141518` (top) | 17.2:1 | 8.3:1 | **4.9:1** | 6.1:1 |
| B on `#0B0C0E` (bottom) | 18.4:1 | 8.9:1 | **5.3:1** | 6.6:1 |
| C on `#252320` (top) | 13.2:1 | 7.6:1 | **4.7:1** | 7.0:1 |
| C on `#171614` (bottom) | 15.2:1 | 8.8:1 | **5.5:1** | 8.0:1 |

All text tiers pass 4.5:1 even on the lightest surface; tertiary is intentionally the weakest and must not be used for the only copy of an essential value.

### 6.3 Radii

| Element | Token | Notes |
|---|---|---|
| Card | A 17 / B 12 / C 10 px live | Must be read by both `_card_shell` and `apply_region`; one source of truth |
| Inner blocks / metric cells | 8–10 px | one radius, not one per renderer |
| Icon buttons | 8 px (square) or pill | 24×24 minimum hit area |
| Pills / status chips | height/2 (full) | — |
| Bars / tracks | 2 px | 3–4 px for hero meters |
| Focus ring | 2 px outside | accent at 80 % |

### 6.4 Spacing

A 4 px base grid in live pixels:

| Token | Live px | Use |
|---|---|---|
| `space.1` | 4 | icon↔text optical gap |
| `space.2` | 6 | label ↔ value, row inner |
| `space.3` | 8 | outer card gap (currently ≈ 7) |
| `space.4` | 10 | card padding (currently ≈ 7.7) |
| `space.5` | 12 | section gap, hero breathing room |

Layout rules: one **hero block** per card, one **supporting block**, one **footer row** anchored to the bottom; all text is set on a 4 px baseline grid; maximum three vertical blocks per card. The 40 px snap grid and the existing 1×1/1×2/2×1 spans remain unchanged. Note: Apple's 16 pt standard widget margin is ≈ 10 % of the widget width; on a 143 px card that would be 14 px. We propose 10 px for the compact tier and 12 px from the Comfort 0.70 scale upward, which is why the scale option in §7.3 matters.

### 6.5 Borders & elevation

- **1 px only** — no 2 px outlines, no pure white.
- A: outer `rgba(255,255,255,.18)` ring + 1 px inner top highlight fading toward the middle; optional 1 px dark outer ring to separate from bright wallpaper.
- B: `rgba(255,255,255,.09)` ring; elevation comes from the surface contrast, not shadow.
- C: `rgba(255,255,255,.07)` ring + warm inner top line.
- **Elevation:** the current drop shadow is cropped by the 10 px crop (`cards.py:749-751`), so it is never visible. Either (a) remove shadows and rely on the ring, or (b) grow the layered window by 12 px on each side and paint a soft `0 8 24 rgba(0,0,0,.45)` shadow; option (b) must also relax `_alpha_at()` hit-testing so the shadow is click-through. Do not add a shadow that only appears on one of the two paint paths.
- Dividers: 1 px at `rgba(255,255,255,.06-.08)`, inset by the card padding.

### 6.6 Icon treatment

- **16–18 px stroke icons**, 1.4 px stroke, round caps, colour `text.secondary` — **no filled container** and no white well.
- One icon per card, top-left, optically aligned to the kicker cap height; status glyphs (playing, muted, connected) may use `accent`/`state`.
- Album art is the only filled image: 40×44 px, 10 px radius, gradient placeholder if artwork is missing.
- Transport controls use the same stroke family at 14–16 px, with a filled accent play button (28 px circle) as the single strong element in the music card.
- Never use emoji or 8 px glyphs as icons; never use the app icon as card decoration.

---

## 7. Typography

### 7.1 Principles

1. **Set type in live pixels, not design pixels.** The current pipeline multiplies a 260 px design by 0.55 and clamps at 9 px — that is why everything becomes 9 px. Define a compact ramp and keep the minimum at **10 px for Chinese**, 8 px for uppercase Latin/mono micro-labels only.
2. **Three sizes maximum per card** (hero, value/body, meta) plus one micro caps style. Weight: one semibold + one regular.
3. **Fonts:** `Microsoft YaHei UI` for Chinese; `Segoe UI Semibold` for Latin and numerals in heroes (the OS already ships it, matching the Windows-native feel of the current app); `Consolas` for mono caps and timestamps. Avoid mixing a third family per card.
4. **Numerals:** tabular; hero tracking ≈ -0.02 em, micro caps +0.06–0.08 em, body 0.
5. **Line height:** heroes 1.0–1.1; values/body 1.3; labels 1.2.
6. At **scale < 0.65** automatically switch to the *compact tier* below (fewer rows, no tertiary labels, no sparklines in 1×1). At scale 0.55 the current design cannot show all the data it tries to show.

### 7.2 Type scale by card size (live px at the current 0.55 scale)

| Role | 1×1 (143×110) | 1×2 (143×227) | 2×1 (293×110) | Font / weight | Colour |
|---|---|---|---|---|---|
| **Hero XL** (weather temperature) | — | 34 | — | Segoe UI Semibold | primary |
| **Hero L** (balance, battery, volume %, calendar day) | 22 (calendar 28) | 24 (volume) | — | Segoe UI Semibold | primary |
| **Value** (metric values, row percentages) | 12 | 12.5–13.5 | 13.5 | Segoe UI Semibold | primary |
| **Kicker / title** (card name, song title) | 10.5 | 10.5 | 11 | YaHei UI Bold / Segoe UI Semibold | primary |
| **Body / list row** | 9.5–10 | 10 | 10–10.5 | YaHei UI | secondary |
| **Label / caption** | 8.5–9 | 9 | 9 | YaHei UI | tertiary |
| **Micro caps** (Latin only: CPU, AQI, timecode, updated-at) | 8 | 8 | 8 (7.5 for secondary timestamps) | Consolas, +0.06 em | tertiary |
| Line height | 1.2–1.3 | 1.2–1.3 | 1.2–1.3 | | |

These are the sizes drawn on [`design-board.png`](design-board.png) (the board mocks are 1.16× live so the PNG stays readable). At the darker end of the wallpaper the tertiary tier must not carry the only copy of a value.

### 7.3 Options for the scale problem

| Option | Effect | Cost | Recommendation |
|---|---|---|---|
| Keep 0.55 + compact tier | Cards stay small; 2×2 weather grid, 3 volume rows, no sparkline in 1×1 | Renderer work only | **Default plan** |
| Raise default `scale` to 0.70 | 1×1 182×140, type +27 % → body 12–13 px | User's layout gets bigger; grid positions re-snap | Offer as "Comfort" preset; document |
| 1.0 reference (260×200) | Full hierarchy exactly as designed | 7 cards take much more desktop; conflicts with current layout | Do not change by default |

### 7.4 Current → target mapping (examples)

| Element | Now | Target |
|---|---|---|
| Weather temp | 17 px (clamped from 28·0.55·1.12) | 34 px |
| Weather city / subtitle | 9 / 9 | 10.5 / 8.5 |
| Weather metrics | 5 stacked rows @ 19 px step | 2×2 grid, label 8.5 + value 12.5 |
| Balance amount | 14 | 22 |
| Balance status / updated | 9 / 9 | 8.5 / 8.5 (mono updated) |
| System row value | 9 | 13.5 |
| Volume hero / sessions | 17 / 9 | 24 / 10 |
| Music title / artist | 9 / 9 | 11 / 8.5 |
| Battery % / footer | 14 / 9 | 22 / 8–8.5 |
| Calendar day / events | 10 / 9 | 28 / 9 |
| Card kicker | 9 | 10–11 |

---

## 8. Card-by-card hierarchy & layout

All coordinates are live pixels for the card at the current 0.55 scale; padding 10; hero anchored top-left; footer anchored to the card bottom. The board shows the same anatomy in all three themes.

### 8.1 Weather — 1×2, 143×227
- **Purpose:** "what is it like outside now".
- **Hierarchy:** H1 temperature (34) → H2 condition + H/L (9) → H3 AQI and metrics (12.5) → meta (8).
- **Layout:** top row (y 10–28): sun icon 16 + city 10.5 + "晴 · 21:20 更新" 8.5. Hero `11°` at y 32–68. H/L row 9 at y 74. AQI row at y 92: 4 px status dot + `AQI 40 优` accent 8.5, right `微风` tertiary. Divider y 108. **2×2 metric grid** y 120–188 (cells 32 px): label 8.5 left, value 12.5 right (体感 / 湿度 / 风 / 降水). Footer y 204: 4 px dot + `西湖区` 8 tertiary, right `10 min` 8 mono.
- **Rules:** no five stacked full-width rows; no title duplication (`杭州` / `晴`); AQI carries the single accent; empty values use `—` right-aligned with the value, never under the label.
- **Empty state:** `读取中` in tertiary, keep the skeleton bars (currently it prints `—` everywhere).

### 8.2 Balance — 1×1, 143×110
- **Purpose:** "how much credit is left".
- **Hierarchy:** amount (22) → delta pill (8.5) → status (8.5 accent) → updated-at (8 mono).
- **Layout:** top row: wallet icon 16 + `DeepSeek` 10 + `可用` 8.5 accent right. Amount `¥14.51` 22 at y 32. Delta pill at y 58 (accent 10 % fill, `+1.40 · 24h`). Footer y 92: `09:24 更新` 8 tertiary left; 36×12 accent sparkline bottom-right.
- **Rules:** availability is a word, not another chip; no green dot + green text + green icon together; currency glyph same size as digits (no separate ¥ row).

### 8.3 System — 1×2, 143×227
- **Purpose:** "is the machine healthy".
- **Hierarchy:** three row values (13.5) → labels (8 mono caps) → bars (3) → sparklines (1 px accent line + dot, no area fill) → footer (8).
- **Layout:** top row: CPU icon 16 + `系统` 10 + `C: 456G` 8 mono right. Three blocks at y 34 / 92 / 150: label + value right-aligned, 3 px bar under, 22 px sparkline under that. Footer y 204: `2s 采样 · 60 点` 8 tertiary left, `内存 14.2G` 8 mono right.
- **Rules:** monochrome bars; the `state.warn` colour only on the value when the threshold is crossed (CPU 93 % in the mock); disk name belongs in the top row, not in the footer.
- **Compact:** hide sparklines below 0.65, keep 3 bars.

### 8.4 Volume — 1×2, 143×227
- **Purpose:** "how loud is it, and what is playing".
- **Hierarchy:** master % (24) → device (8.5) → master bar (4) → session list (10/8.5 + 2 px bars) → state footer (8).
- **Layout:** top row: speaker icon 16 + `音量` 10 + short device `FreeBuds` 8.5 right. Hero `60%` 24 at y 32; 24×24 mute icon-button right. Master bar y 70. Section row y 86: `应用音量` 8 + `4 个会话` 8 right; divider y 100. Rows at 112 / 138 / 164 (26 px): name 10 left, `100%` 8.5 mono right, 2 px bar under the name (belongs visually to its row). Footer y 204: `未静音` accent 8 right.
- **Rules:** max 3 rows visible (4th is a "+1" footer); **no ± buttons per app** — click the row opens the mixer; mute is one icon button; master slider is read-only feedback (or a 3 px scrubber).
- **Compact:** drop the session list entirely → master % + device + state.

### 8.5 Music — 2×1, 293×110
- **Purpose:** "what is playing, quick transport".
- **Hierarchy:** title (11) → artist/album (8.5) → progress (2 px + 7.5 mono times) → transport (icons) → status/codec (8.5/7.5).
- **Layout:** album art 40×44 at 10,10 (10 px radius). Title at 62,12; artist at 62,28. Right: status `已暂停` 8.5; codec `44.1 kHz` 7.5 mono under it. Progress line y 50 spanning from 62 to right padding, 28 % accent + dot; times 7.5 mono below. Transport pill 10 px radius at bottom-left: prev 16, play 28 accent circle, next 16. Right bottom: speaker icon + `38%`.
- **Rules:** the card is 2×1 — use the width for album + transport, not for a full-bleed lyric; no `<<`/`>>` text; no permanent resize grip; status is a word only when paused (playing is implied by the progress line).
- **Empty state:** album-art placeholder + `未在播放` 10 secondary + `打开任意播放器` 8.5 tertiary; transport disabled at 40 % opacity.

### 8.6 Battery — 1×1, 143×110
- **Purpose:** "is the headset about to die".
- **Hierarchy:** % (22) → device (8.5) → bar (4) → L/R split (8) → estimate (8).
- **Layout:** top row: battery icon 16 + `蓝牙电量` 9.5 + `已连接` 8.5 right. Hero `60%` 22 at y 30. Device `HUAWEI FreeBuds 6i` 8 at y 58. Bar y 74, 4 px, end-cap dot. Footer y 90: `左耳 62% · 右耳 58%` 8 secondary left, `约 5h` 8 mono right.
- **Rules:** state colour (`warn`/`bad`) replaces the accent on the fill and the % when below 20 %; no placeholder paragraphs when data is missing.
- **Empty state:** `暂无可读电量` 10 secondary + `设备未连接` 8.5 tertiary + bar at 0.

### 8.7 Calendar — 1×1, 143×110
- **Purpose:** "what is today / next up".
- **Hierarchy:** day number (28) → weekday (9) → next two events (9) → footer count (8).
- **Layout:** top row: calendar icon 16 + `日历` 9.5 + `11月` 8.5 right. Hero `22` 28 at y 26, `周六` 9 at 40, `2026` 7.5 mono at 50. Divider y 64. Two event rows at 68 and 82 (time 7.5 mono + title 9). Footer y 92: `今天还有 2 个日程` 8 tertiary (or omit when events are shown).
- **Rules:** no 8 px "未配置 calendars" truncation; if no ICS is configured, show `未连接日历` + a single action row; today's accent is a 3 px tick on the hero block, not an extra "今天" word.
- **Empty state:** hero date + `今天没有安排` 9 secondary.

### 8.8 What the board standardises

- Identical information architecture across A/B/C — a theme change must never move content.
- Kicker + icon always on one line; hero always second block; footer always flush to the bottom padding.
- One accent moment per card: AQI pill / delta pill / warn value / master bar / play button / battery fill / calendar tick.
- 2×2 metric grid (weather) and 3-row block layout (system/volume) replace the current absolute-position stacks.

---

## 9. What to remove from the current rough rendering

| # | Remove | Replace with |
|---|---|---|
| 1 | Solid white 35 px icon wells (the 6–9 % white blowout) | 16–18 px stroke icon, no container (R1 root cause first) |
| 2 | Pure-white 1 px card outline and white top "scratch" | 1 px `rgba(255,255,255,.08–.18)` ring + 1 px inner top highlight |
| 3 | Permanent diagonal resize grips (3 white strokes) | Hover-only 2-dot grip, or nothing (drag anywhere + drag corner already exists) |
| 4 | `− / + / 静音 / 播放 / << / >>` text pills | Icon buttons ≥ 24×24 hit area; music transport icons; remove per-app ± |
| 5 | Green / orange / blue data bars simultaneously | Monochrome data bars + `state.warn` on threshold values only |
| 6 | The same mint green for icons, status, buttons, bars, AQI and delta | One accent per card, ≤ 2 uses; neutral icons |
| 7 | Duplicate titles (`音乐` + `已暂停`, `音量` + `耳机…` + `主音量`) | One kicker + one supporting line |
| 8 | 8 px ellipsis on device names (`耳机 (HUAWEI Fre…`) | Short alias (`FreeBuds`) + full name only in tooltip |
| 9 | Placeholder paragraphs (`暂无活跃音频会话`, `未配置 calendars`, `经典蓝牙没有通用电量接口`) | 1-line muted empty state; details belong in the gallery/README |
| 10 | Five stacked full-width weather rows | 2×2 metric grid (or 2 rows in compact tier) |
| 11 | 1 px full-width dividers under every section + small rounded button fills | Dividers only between sections (`rgba(255,255,255,.06)`); remove button fills in favour of icon-only controls |
| 12 | Drop shadow layers that are cropped away | No shadow (B/C) or a proper 12 px window margin implementation (A) |
| 13 | 9 px titles/labels/values with no hierarchy | Type ramp in §7 (hero 22–34, value 12.5–13.5, label 9, micro 8) |
| 14 | Content glued to the top with empty bottoms on 1×2 cards | Hero → supporting block → bottom-anchored footer (4 px grid) |
| 15 | 4 different radii (2/5/10/26) inside one card | Radius scale: 2 (bars), 8–10 (blocks/buttons), card token |
| 16 | Gallery palette and card palette diverging | Gallery consumes the same token module |

---

## 10. Prioritized implementation order

| Phase | Work | Why first | Files (expected touch) | Acceptance check |
|---|---|---|---|---|
| **P0** | **Fix paint correctness**: premultiply alpha before `UpdateLayeredWindow` (or switch to a single opaque paint path). Add one debug card that renders 7 % / 59 % / 31 % white bands and verify pixel values in a screenshot. | Without it the board cannot be reproduced on the desktop and every later review is invalid. Biggest visual win per line of code. | `cards.py` `present_layered` (190–228), `set_paint_image` (817–846) | White chips become 7 % grey; ring becomes a hairline; no pixel at 255 except text/hero |
| **P1** | **Layout + typography system**: a `CARD_TOKENS` dict + shared helpers (kicker, value, label, bar, footer, section), rebuild all 7 renderers to the §8 anatomy at the existing 143 px geometry. No theme change — keep a temporary neutral dark skin. | Structural fixes (9 px type, 35 px icons, text buttons, empty bottoms) dominate perceived quality. | `cards.py` renderers 382–707, `_tile_shell`/`_card_shell` 231–379 | Type probe shows 34/24/22/13.5/10/9/8; no text < 8; every card has a bottom footer |
| **P2** | **B theme (near-black Linear/Raycast)**: tokens from §6.2; monochrome data; 1 px ring; remove shadow dependence; radius 12. | Safe default that works in both paint modes and on any wallpaper. | `CARD_THEME` + renderers | Side-by-side against current screenshot: no white blowout, all text ≥ 4.5:1, 3 data bars one colour |
| **P3** | **Compact tier at scale < 0.65** (and optionally a "Comfort 0.70" preset): weather 2×2, volume 3 rows, no 1×1 sparkline, labels trimmed. | The user runs 0.55; the full hierarchy only works at 0.70+. | renderer layout switches; config default suggestion | At 0.55 no clipped text, no 8 px essential copy; at 0.70 full §8 layout |
| **P4** | **A theme (dark glass)**: tint ≥ 80 %, top sheen, 1 px inner highlight, optional grain; radius 17; static-only glass (no live blur). | North-star look; only safe after P0. | theme tokens + `card_bg` shell; possibly a cached wallpaper sample per card for the tint | A/B/C switch without moving content; text contrast unchanged over bright wallpaper regions |
| **P5** | **C theme (warm graphite/Codex)** + theme switch in config/gallery, hover/pressed states, hover grip, empty states, gallery tokens. | Completes the system and removes the last bespoke styling. | `CARD_THEME`, gallery 1136–1205, config schema + gallery | All 7 cards × 3 themes render; gallery matches card tokens |

Total estimated effort: **P0 0.5–1 day, P1 1.5–2 days, P2 0.5–1 day, P3 0.5 day, P4 1 day, P5 0.5–1 day.** The selection can stop after P2 and still deliver the majority of the visual improvement; P4 is the "beautiful" phase.

**Do not** touch the snap/grid/drag engine in this pass — concurrent work is already validating drag/resize/snap (`tools/drag_test.md`); the visual layer can change independently because window sizes and positions stay the same.

---

## 11. Constraints & risks

1. **No real backdrop blur.** `UpdateLayeredWindow` composites per-pixel alpha but does not apply DWM blur to the desktop behind it, and a Progman/WorkerW child window cannot use Mica/Acrylic. Direction A must therefore be *simulated*: precomputed tint + highlights + optional cached wallpaper sample (the Vectra approach: material derived from the wallpaper). Do not promise a live frosted blur.
2. **Two paint paths today.** The layered path and the GDI/DIB path (`set_paint_image`) disagree on alpha. Choose one canonical path before theming; if both must exist, make the token set alpha-optional (opaque base + composited gradients).
3. **Radius must reach the window region — and the shadow/gallery.** The cards and their window regions currently agree only because of a temporary `CARD_THEME → W.RADIUS` override during rendering; the drag shadow (`W.RADIUS + 4`), gallery (`20/12/9`) and legacy canvas (`34`) are separate. A theme radius of 17 must clip the same shape that is painted in every path, or corners will show slivers or a mismatched drag shadow.
4. **Shadow vs window bounds.** A soft shadow requires a window margin; that changes hit-testing. If this is out of scope, remove the shadow entirely — B/C look intentional without it.
5. **CJK minimum type.** 9 px Chinese is not reliably readable at 143 px card width; the ramp floors Chinese at 10 px and pushes tertiary content into mono caps. The compact tier is mandatory if 0.55 stays.
6. **Wallpaper variability.** The current wallpaper has bright window areas and a warm sunset; A's tint must stay ≥ 80 % opaque, and every card must satisfy the contrast rule from §6.2 over the brightest wallpaper region behind it.
7. **Performance.** Seven cards re-render on data changes (2 s sampler). Keep icons, grain and sparkline geometry cached; do not sample the wallpaper every frame (cache per position, refresh on wallpaper change).
8. **Per-card windows.** Hit regions are compact (11 px tall today); enlarging icon buttons to 24×24 requires the hit-rect bookkeeping in `_small_button` to use the new geometry.

---

## 12. The visual board

[`design-board.png`](design-board.png) — 1800×1100, three bands (one per direction), each showing the **same seven cards** in their real spans:

- **A — Dark glass / Acrylic:** `#2E3A4A → #111721` tint at ≥ 80 % (board renders 76 % so the backdrop reads), mint accent, radius 17, top sheen + inner highlight, soft shadow.
- **B — Near-black Linear/Raycast:** `#141518 → #0B0C0E`, indigo accent, radius 12, 1 px ring, no shadow.
- **C — Warm graphite/Codex:** `#252320 → #171614`, amber accent, radius 10, warm hairline, mono labels.

Each band also contains the geometry map (weather 1×2, balance 1×1, battery 1×1, system 1×2, volume 1×2, music 2×1, calendar 1×1), a "add component" drop tile, token swatches, the type ramp (34 / 22 / 11 / 9), radius specimens, the contrast rule and the remove-list. Cards are drawn at **1.16× live** so that 10 px live type reads at ~11.6 px in the PNG; the live sizes are 143×110 / 143×227 / 293×110.

Regenerate with:

```
<bundled python> docs/design-board_gen.py
```

(the generator reads `.tmp/dark-layered2.png` only as a blurred, darkened backdrop for the glass band, and draws every card/icon/text procedurally with PIL).

---

## 13. References

External:

1. Microsoft Learn — *Materials in Windows* (Acrylic vs Mica vs Smoke, transient vs long-lived surfaces): <https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/materials>
2. Fluent 2 — Material: <https://fluent2.microsoft.design/material>
3. Apple Human Interface Guidelines — *Widgets* (margins, type minimums, clear appearance, Liquid Glass, widget sizes): <https://developer.apple.com/design/human-interface-guidelines/widgets>
4. Apple Human Interface Guidelines — *Materials*: <https://developer.apple.com/design/human-interface-guidelines/materials>
5. W3C — *Web Content Accessibility Guidelines (WCAG) 2.2*, contrast minimum 1.4.3 and target size 2.5.8: <https://www.w3.org/TR/WCAG22/#contrast-minimum>, <https://www.w3.org/TR/WCAG22/#target-size-minimum>
6. Linear design-system reference (community analysis: near-black canvas, Inter, 510 weight, negative display tracking): <https://github.com/nexu-io/open-design/blob/de6d2c072a18dfef80ecad4a455b31f0d5aca090/design-systems/linear-app/DESIGN.md>
7. Raycast design-system reference (community analysis: `#07080A` inputs, 1 px `rgba(255,255,255,.08)` borders, 8 px radius, ring shadows): <https://github.com/VoltAgent/awesome-design-md/blob/f6f44a9159d09e13fa0b5d3d9f15c20a9fbb3be1/design-md/raycast/DESIGN.md>
8. Vectra — Windows desktop tile engine (true desktop layer, click-through outside card outline, mica/glass/solid materials derived from the wallpaper): <https://github.com/MacroSTAR-Org/Vectra>, <https://macrostar.top/products/vectra/>
9. OpenAI Codex CLI (terminal aesthetic reference): <https://github.com/openai/codex>

Internal artefacts:

10. Live screenshot analysed: `.tmp/dark-layered2.png`
11. Desired-style references: `.tmp/codex-ref.jpg`, `Desktop/未命名.html` (PySide6 translucent rounded widget concept)
12. Earlier glass iteration (milky/white glass): `.tmp/glass-desktop4.png`
13. Layout research boards: `.tmp/ui-architectures.png`, `.tmp/vectra-grid-final.png`
14. Renderer: `_github/DIY-code/apps/desktop-widget/cards.py`; shared theme/font helpers: `_github/DIY-code/apps/desktop-widget/widget.py`

---

## Appendix A — Measured data

**White blowout (pure `#FFFFFF` pixels inside each card crop of `.tmp/dark-layered2.png`):**

| Card | Crop | White px | Share of card |
|---|---|---|---|
| system 1×2 | 155×235 | 2 238 | 6.1 % |
| balance 1×1 | 153×120 | 1 730 | 9.4 % |
| weather 1×2 | 153×237 | 1 970 | 5.4 % |
| music 2×1 | 300×117 | 2 320 | 6.6 % |

**Effective live type sizes (current code):** ~90 % of glyphs at 9 px; heroes 14 px (balance, battery), 17 px (weather, volume), 10 px (system wide values, calendar day). Derived from `W.font` floor `min 9`, render scale 0.55 and the tall/wide font factors 1.12/1.16 (`widget.py:645`, `cards.py:2140-2166`).

**Contrast (WCAG 2.2 relative luminance, sRGB):**

| Theme / surface | text | dim | faint | accent |
|---|---|---|---|---|
| A on `#111721` (bottom) | 16.8:1 | 9.7:1 | 7.2:1 | 10.9:1 |
| A on `#2E3A4A` (top, glass upper bound) | 10.8:1 | 6.2:1 | 4.6:1 | 7.0:1 |
| B on `#0B0C0E` (bottom) | 18.4:1 | 8.9:1 | 5.3:1 | 6.6:1 |
| B on `#141518` (top) | 17.2:1 | 8.3:1 | 4.9:1 | 6.1:1 |
| C on `#171614` (bottom) | 15.2:1 | 8.8:1 | 5.5:1 | 8.0:1 |
| C on `#252320` (top) | 13.2:1 | 7.6:1 | 4.7:1 | 7.0:1 |

## Appendix B — What the board does and does not show

- It shows **hierarchy, density, spacing, radius and colour direction**, not pixel-exact implementation. All cards are re-drawn procedurally at 1.16× live scale, with the same seven data sets and the same spans.
- It uses the live wallpaper only as a **blurred, darkened backdrop** for the glass band; the three bands share the same backdrop so surface differences are comparable.
- It deliberately does **not** model hover/pressed/focus states, the gallery, or the snap guides; those follow the token rules in §6 and are scheduled in P5.
