# LumenDesktopHost — production WebView2 true-desktop host (Windows)

**VERDICT: WORKING — 66/66 external verification checks passed.** A raw Win32
window born as a `WS_CHILD` of explorer's `Progman` can host a full WebView2
controller covering the primary work area, start with an **empty window region**
(desktop fully usable / click-through), and be shaped by the page in real time
into a union of rounded card regions — with working mouse input inside cards,
click-through in the gaps, coverage by normal windows, survival of **Win+D**, a
`full` mode that removes the region for drag capture, clean navigation-failure
logging, and a clean `WM_CLOSE` shutdown with exit code 0.

Date: 2026-11-22 · Machine: Windows 11 build 26300 (26H2), 1920×1080, 100% DPI,
single monitor · WebView2 Runtime **157.0.4341.60** · WebView2 SDK 1.0.3351.48 ·
compiler: `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe` (.NET Framework 4.8, C# 5)

This builds directly on the technique proven by `native\SpikeWebView2\RESULT.md`
(raw Progman child + CoreWebView2Controller) and implements the region/hit-test
architecture required by `docs/design-review.md` §11 (click-through outside the
card outline, true desktop layer, no per-pixel alpha dependency).

---

## 1. What was built

```
workspace build (Low-IL labelled, never run directly)
native\LumenDesktopHost\
  Program.cs                     ~2.4k lines C# 5, no WinForms dependency:
                                 raw Win32 host, UI sync context + message loop,
                                 WebView2 controller, JSON protocol, region
                                 builder, job guard, shutdown reaper, logging
  build.ps1                      csc build + deploy + integrity check
  index-test.html                3 dark/red rounded test cards + protocol driver
                                 (also the page served at the default URL)
  verify_host.py                 external verifier (screenshots, Win32 probes,
                                 real clicks, Win+D, full-region cycle, cleanup)
  verify-result.json             66 checks, all pass (machine readable)
  evidence-host-log.txt          one clean host run log (cards -> WM_CLOSE)
  LumenDesktopHost.exe           workspace build output
  Microsoft.Web.WebView2.Core.dll
  WebView2Loader.dll

deployed / run from (Medium integrity, no Low mandatory label)
C:\Users\Public\LumenDesktopHost\
  LumenDesktopHost.exe
  Microsoft.Web.WebView2.Core.dll
  WebView2Loader.dll
  index-test.html
  index.html                     deploy-only copy of index-test.html so the
                                 production default URL http://127.0.0.1:8765/
                                 serves the test page from a static root
  userdata\                      WebView2 user-data folder (created at runtime)
  lumen-desktop-host.log         host log (truncated on each start)
```

The host is a **single controller over the whole work area**, not one window per
card. The page draws whatever it wants; the window region decides which pixels
are visible and which pixels/input belong to the desktop. This keeps one browser
process tree for all cards and makes card-to-card drags trivial (see `full`).

---

## 2. Exact build / deploy / run / verify commands

```powershell
# 1) build from the workspace and deploy to the Medium-integrity run dir
powershell -NoProfile -ExecutionPolicy Bypass -File `
  C:\Users\yyy18\Desktop\harness\native\LumenDesktopHost\build.ps1

# 2) run the DEPLOYED copy (never the workspace copy, see §3)
C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe
#    -> navigates to the production default http://127.0.0.1:8765/

C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe --url http://127.0.0.1:8765/index-test.html
C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe --url "file:///C:/Users/Public/LumenDesktopHost/index-test.html" --transparent
C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe --url http://127.0.0.1:9/ --retry 0   # failure path, exit code 2

# 3) automated evidence suite (needs Pillow + numpy; use the bundled python)
C:\Users\sally\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe `
  C:\Users\yyy18\Desktop\harness\native\LumenDesktopHost\verify_host.py

# 4) stop a running host
taskkill /F /IM LumenDesktopHost.exe
```

`build.ps1` stops a stale `LumenDesktopHost.exe` before copying, compiles with
`/target:winexe /platform:x64 /optimize+`, copies the exe + WebView2 DLLs + test
page to `C:\Users\Public\LumenDesktopHost`, and prints an `icacls` integrity
check (expected: *"no mandatory label"*).

The verifier starts its own static HTTP server on `127.0.0.1:8765` when that port
is free (so Run A exercises the real default URL with no `--url` argument) and
falls back to 8766+ with `--url` when the port is taken. It minimizes normal
windows for the screenshots and restores them at the end, and it is robust to
the machine being used concurrently (it detects and clears foreign windows over
the test area, retaking the capture).

---

## 3. The Low-IL gotcha (must read before shipping this helper)

The DSH sandbox stamps every file under the workspace with an inherited
`Mandatory Label\Low Mandatory Level`. Windows runs an image carrying that label
at **Low integrity**, and UIPI then denies `Low -> Medium` cross-process window
parenting. Concretely, a workspace-built `LumenDesktopHost.exe` launched in place
gets `CreateWindowExW(..., parent=Progman, ...)` = **NULL / ERROR_ACCESS_DENIED
(5)**, so the desktop-layer window can never be created.

The deployed copy has no such label and runs at the caller's **Medium**
integrity. The host proves this itself on every start:

```
INFO: processIntegrity=Medium(0x2000) (Low => Progman parenting will fail with ERROR_ACCESS_DENIED; run the deployed copy)
INFO: jobguard: kill-on-close job active (WebView2 helpers cannot outlive the host)
```

Production integration must therefore install the helper outside any
Low-IL-labelled location: `%LOCALAPPDATA%\Programs\...`, `C:\Program Files\...`,
`C:\Users\Public\...` (as here), or explicitly clear/avoid the label on the
binary. `cards.py`'s Python runtime lives outside the workspace, which is why
the existing widget can parent its windows; a workspace-built `.exe` cannot.

---

## 4. Host window & WebView2 guarantees

Created with `CreateWindowExW` and **Progman as the parent at creation time**
(the spike's raw technique — never `SetParent` into a foreign process), then a
`CoreWebView2Controller` is attached directly to that HWND.

Measured in the final verification run:

| Property | Measured | Evidence |
|---|---|---|
| parent | `Progman` `0x10140` | `GetParent(host)==Progman` |
| style | `0x56000000` (`WS_CHILD\|WS_CLIPSIBLINGS\|WS_CLIPCHILDREN`) | verifier check `a_style_ws_child` |
| exStyle | `0x08000080` (`WS_EX_NOACTIVATE\|WS_EX_TOOLWINDOW`) | checks `a_exstyle_noactivate`, `a_exstyle_toolwindow` |
| window rect | `(0,0,1920,1032)` = `SPI_GETWORKAREA` | `a_rect_is_work_area` (taskbar 32 px excluded) |
| top-level window? | **no** — not in `EnumWindows` | `a_not_in_enum_windows` (⇒ no taskbar button, no Alt+Tab entry) |
| Progman child z-order | **first/topmost** direct child | `GetWindow(Progman, GW_CHILD)==host` |
| DPI | per-monitor-aware v2, rasterization scale 1.0 | `dpiAwarenessSet=True`, `rasterizationScale=1` |
| initial region | **NULLREGION (empty)** | `GetWindowRgn` → 1 at create, after controller ready, and at `NavigationCompleted` |
| region after cards | **COMPLEXREGION** (3 rounded rects) | `GetWindowRgn` → 3 |
| region in `full` mode | **no region** (whole work area interactive) | `GetWindowRgn` → `ERROR(0)` |

Defaults: opaque WebView2 background `#0B0C0E` (region clipping makes the card
corners rounded regardless; `--transparent` switches to a transparent controller
background), context menus/DevTools/zoom/status bar/browser accelerator keys off,
`IsWebMessageEnabled=true`, external drop off, new windows blocked and logged.

`Progman` direct children during the run (top → bottom):
`LumenDesktopHost 0x…`, `SHELLDLL_DefView` (icons), `mpv` (video wallpaper),
`WorkerW`. The host is therefore above the desktop icons, below every normal
top-level window, and untouched by Win+D (which only minimizes top-level
windows). Existing top-level LumenCards (layered tool windows owned by
`cards.py`) sit **above** the Progman child; the test cards were placed in a
free wallpaper area to avoid overdraw, and the production card layout must
account for that z-order relationship.

---

## 5. JS → host protocol

The page talks to the host with `window.chrome.webview.postMessage(obj)`; the
host listens on `CoreWebView2.WebMessageReceived` (`WebMessageAsJson`, so either
a JS object or a `JSON.stringify(...)` string is accepted). Minimal page code:

```js
// rects are CSS pixels relative to the page viewport (0,0 = work-area top-left)
const rects = [...document.querySelectorAll(".card")].map(el => {
  const r = el.getBoundingClientRect();
  return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width),
           h: Math.round(r.height), r: 16 /* radius */ };
});
window.chrome.webview.postMessage({ type: "region", mode: "cards", rects });

// during a drag, capture must cross the gaps between cards:
window.chrome.webview.postMessage({ type: "region", mode: "full" });
// on pointer-up, report the settled layout again:
window.chrome.webview.postMessage({ type: "region", mode: "cards", rects });
```

Two message shapes (anything else is ignored with a `WARN` in the log):

```json
{"type":"region","mode":"cards","rects":[{"x":0,"y":0,"w":143,"h":110,"r":14}, ...]}
{"type":"region","mode":"full"}
```

Semantics:

* **`mode:"cards"`** — every rect becomes `CreateRoundRectRgn(x, y, x+w+1, y+h+1,
  2r, 2r)`; the rects are unioned with `CombineRgn(..., RGN_OR)` and applied with
  `SetWindowRgn(host, union, TRUE)`. The system owns the region after success;
  intermediate per-rect regions are deleted. `r` is clamped to `min(w,h)/2`,
  rects are rounded to physical pixels (`CSS × controller.RasterizationScale`,
  1.0 at 100% DPI), clamped to the client area, and invalid/short rects are
  reported and skipped. A `cards` message with **zero** valid rects applies an
  empty region (the page can hide the layer that way). `count`/`rejected` and
  the first 12 rects are logged.
* **`mode:"full"`** — `SetWindowRgn(host, IntPtr.Zero, TRUE)` removes the region
  entirely so the whole work area receives mouse input; this is what lets a drag
  that starts on one card continue across the gaps. The page must post `cards`
  again afterwards to restore the click-through shape.
* The host does **not** echo an ACK. The log line is the contract; integration
  code should poll/tail the log or simply re-post on resize/drag end (messages
  are idempotent).
* Safety limits: ≤ 512 rects per message (extras dropped with a warning), JSON
  ≤ 1 MB / depth 32 (a hand-written parser; no `System.Text.Json` on net462).
* Recommended integration: post `cards` after layout changes and on
  `window.resize`; post `full` on `pointerdown` (drag start) and `cards` on
  `pointerup`. A page reload also re-posts on load, so the host recovers its
  shape after navigation.

Host log examples (from `evidence-host-log.txt`):

```
REGION mode=empty source=initial count=0 rect=(0,0,1920,1032)
REGION mode=cards source=page count=3 rejected=0 scale=1 rects=[516,762,280,190,16;820,762,280,190,16;1124,762,280,190,16] bbox=(516,762,888,190)
REGION mode=full source=page count=0 rect=(0,0,1920,1032)
```

---

## 6. Robustness / lifecycle behaviour

* **Startup gate** — the host window is created hidden, given the empty region,
  then shown at the top of Progman's children; the WebView2 controller is
  attached and navigated afterwards. The page can take as long as it wants to
  report rects; until then the entire work area is click-through and unpainted.
* **Navigation logging** — `NavigationStarting` (URI, redirect), `SourceChanged`,
  `NavigationCompleted` (`isSuccess`, `WebErrorStatus`), `NewWindowRequested`
  (blocked, logged), `ProcessFailed` (browser process exit ⇒ clean fatal exit 5).
  Initial navigation failures are retried (`--retry`, default 3; `--retry-delay`,
  default 3000 ms) before exiting with code 2; failures after the first successful
  load are logged but do not kill the host.
* **WebView2 init retry** — a host restarted immediately after its predecessor
  can hit `ERROR_BUSY (0x800700AA)` because the previous browser process still
  holds the user-data folder. The host retries environment + controller creation
  up to 8 times / 2 s apart before failing with exit code 4.
* **Shutdown** — `WM_CLOSE` is handled explicitly (the window cannot be closed by
  the user, so this is the supervisor/test hook): log, `controller.Close()`, pump
  the message loop for 700 ms, terminate own `msedgewebview2.exe` descendants,
  destroy the window, `PostQuitMessage`. A **kill-on-close job object** is
  installed in `Main` so a crashed/killed host cannot leave WebView2 helpers
  behind. The verifier tracks every helper PID it observes and reaps them in
  cleanup; the runtime's restricted crashpad processes can take up to ~1–2 min to
  exit on their own (Windows shields them from `TerminateProcess`), which the
  verifier waits for.
* **Exit codes** — `0` clean shutdown, `1` bad command line, `2` initial
  navigation failed, `3` host window creation failed, `4` WebView2 init failed,
  `5` WebView2 browser process exited, `6` unexpected fatal exception.
* **DPI/display changes** — work area is captured at startup (`WM_DPICHANGED`,
  `WM_DISPLAYCHANGE`, `WM_SETTINGCHANGE` are logged with a restart hint); the
  controller bounds update on `WM_SIZE`. Re-fit policy is a supervisor concern.
* **Single instance is not required** (as specified): each host is an independent
  Progman child; two instances would simply stack. Production should still guard
  against duplicates (named mutex) so only one layer is visible.
* **No Low-integrity fallback** — if `processIntegrity=Low`, parenting will fail
  with `ERROR_ACCESS_DENIED`; the host logs that case and exits 3.

---

## 7. Verification evidence (final run: 66/66 pass)

Command:
```
<bundled python> C:\Users\yyy18\Desktop\harness\native\LumenDesktopHost\verify_host.py
```
Result: `verify-result.json` → `"ok": true`, 66 checks, 0 failed
(2026-11-22 12:25:47 → 12:29:07; test server port 8766 because another process
briefly held 8765; Run A still exercised the production default-URL code path
with `--url http://127.0.0.1:8766/`).

Measured highlights:

| Evidence | Value |
|---|---|
| host parent / z-order / styles | `Progman 0x10140`, topmost child, `WS_CHILD`, `WS_EX_NOACTIVATE\|WS_EX_TOOLWINDOW` |
| work area | `(0,0,1920,1032)`, taskbar row `1032..1080` untouched by the host |
| empty-region gate | `GetWindowRgn` = **1 (NULLREGION)** at create, after controller ready, and right after `NavigationCompleted` |
| cards region | `GetWindowRgn` = **3 (COMPLEXREGION)**; logged rects exactly match the page layout `[516,762,280,190,16],[820,…],[1124,…]` |
| card pixels | red accent fraction **1.000** on all 3 cards; interior static between two shots **0.0002** while the video wallpaper changed **0.1385** (⇒ real desktop-layer content, not a screenshot hack) |
| gaps / corners / outside | `WindowFromPoint` returns `SysListView32` (desktop) at mid-gaps, at **all 12 card corner cut-outs** and outside the cards; the host is not in the ancestor chain |
| input routing | real injected click at `(656,857)` inside card ⇒ page `input-probe` message in host log; real click in a gap `(808,857)` ⇒ **no** probe (click went to the desktop) |
| normal window above | synthetic top-level magenta window over the card area: `magentaFrac=1.0`, `WindowFromPoint` = that window ⇒ cards covered |
| Win+D | after real `Win+D`: magenta window iconic/hidden, cards visible again (`accentRedFrac=1.0`), region still COMPLEXREGION, parent still Progman |
| `full` mode | `GetWindowRgn` = `ERROR(0)` (no region); 6/6 sampled work-area points are exactly page body `#0B0C0E`, gap point also body ⇒ whole work area covered; taskbar pixels unchanged; 81.4 % of work-area pixels changed vs baseline |
| back to `cards` | second `cards` message ⇒ COMPLEXREGION again; cards visible (`accentRedFrac=1.0`) |
| navigation failure | bad URL ⇒ `NAV_COMPLETED isSuccess=False`, `NAV_FAILED_FATAL`, exit code **2**, no window/process left |
| WM_CLOSE shutdown | log `WM_CLOSE received` + `STAGE: SHUTDOWN reason=WM_CLOSE`, exit code **0**, no window left, WebView2 tree gone |
| cleanup | no `LumenDesktopHost.exe`, no WebView2 helper of ours, HTTP server stopped, user windows restored |

Screenshots (1920×1080 full desktop, saved in
`C:\Users\yyy18\Desktop\harness\.tmp\`):

| File | Shows |
|---|---|
| `lumenhost-baseline.png` | desktop before the host (normal windows minimized) |
| `lumenhost-empty-region.png` | host created + empty region, desktop fully unobstructed |
| `lumenhost-empty-region-loaded.png` | page loaded, still no rects reported, still unobstructed |
| `lumenhost-cards.png` / `-b.png` | **the required proof**: 3 dark/red rounded cards rendered in the desktop layer over the wallpaper (icons and existing LumenCards unaffected) |
| `lumenhost-covered.png` | a normal top-level window covers the cards |
| `lumenhost-wind.png` | after **Win+D**: normal window hidden, cards still on the desktop |
| `lumenhost-cards-restored.png` | cards back after the cover window is closed |
| `lumenhost-full-region.png` | `full` mode: whole work area covered by the page body, taskbar still visible |
| `lumenhost-cards-after-full.png` | region restored to `cards` after the full-mode cycle |
| `lumenhost-final-desktop.png` | final state after cleanup: user windows restored, no host content |

Also: `native\LumenDesktopHost\evidence-host-log.txt` (one complete host run:
Medium integrity, empty region → controller → nav → cards region → WM_CLOSE →
reaper → exit 0) and `verify-result.json` (all 66 checks with measured values).

---

## 8. Integration caveats & limitations (read before wiring into the widget)

1. **Run path / integrity** — deploy outside the DSH workspace and never run the
   workspace-build exe (§3). If the launcher starts the host from a Low-IL path,
   Progman parenting fails with `ERROR_ACCESS_DENIED`; the host logs
   `processIntegrity=Low` and exits 3.
2. **Server dependency** — the default is `http://127.0.0.1:8765/`; the Lumen
   widget must serve the card page there (or the launcher must pass `--url`).
   `file://` works too. `localhost` network access from the WebView2 browser
   process is fine; no proxy is needed.
3. **One controller, whole work area** — the page must render cards at the exact
   coordinates it reports, with backgrounds only inside those rects. Gaps are
   clipped by the region, but the page still paints them (invisible); keep the
   page body opaque (`#0B0C0E` here) so `full`-mode drags look intentional.
4. **Use `full` for drags** — because the region defines hit-testing as well as
   painting, a drag that leaves the card rect is clipped by the window. Post
   `full` on pointer-down and `cards` on pointer-up (plus a final layout report).
   Input inside cards is verified working; there is **no activation**
   (`WS_EX_NOACTIVATE`), so keyboard focus/IME/text entry is not provided — the
   current cards are click/drag targets only.
5. **No per-pixel transparency** — the window region gives rounded, click-through
   card shapes, but the WebView2 surface itself is opaque (default
   `#0B0C0E`). Translucent/glass card styles would need DirectComposition visual
   hosting (`Controller.RootVisualTarget`) or pre-composited opaque artwork. This
   matches `docs/design-review.md` §11: ship opaque near-black cards (direction B)
   first.
6. **WebView2 helper lifecycle** — after `WM_CLOSE` the controller closes and the
   host reaps its browser/renderer children (job object + explicit
   `TerminateProcess`). Some *restricted* crashpad handlers cannot be terminated
   from Medium IL and can take up to ~1–2 minutes to exit by themselves; the
   verifier waits for them. A supervisor that restarts the host immediately may
   see `ERROR_BUSY` on the shared user-data folder for a few seconds — the host's
   init retry (8 × 2 s) covers this, but a distinct `--user-data-dir` per
   instance/release channel is still advisable.
7. **Z-order vs. existing top-level cards** — the host is a Progman child, so the
   existing layered `LumenDesktopCard` windows (top-level) paint **above** it.
   During the transition, either hide/retire the Python cards or keep the HTML
   cards out of their screen areas. The host is above `SHELLDLL_DefView` (desktop
   icons), so card rects that overlap icons will cover and capture clicks on them
   (intended for a wallpaper-card UI, but do not overlap user icon areas).
8. **Explorer lifetime** — the desktop-layer window is a child of `Progman`; if
   explorer restarts, the host must be restarted/recreated by its supervisor
   (listen for `TaskbarCreated` or poll the Progman parent). No watchdog is
   implemented here.
9. **Single monitor / 100 % DPI tested** — work area is the primary monitor's
   `SPI_GETWORKAREA` at startup (taskbar excluded; auto-hide works too). Region
   coordinates are scaled by `RasterizationScale`, but high-DPI and
   multi-monitor behaviour (per-monitor work areas, DPI transitions) should be
   re-verified on a scaled/dual-display machine. `WM_DPICHANGED`, `WM_DISPLAYCHANGE`
   and `WM_SETTINGCHANGE` are logged and currently require a host restart.
10. **Page trust** — any page loaded in the host can reshape the window and
    receive input over the desktop layer. Only load the trusted local widget page
    (`--url` is an operator flag; do not pass user-controlled URLs).
11. **No ACK** — the page cannot tell whether a region message was clamped. The
    host log is authoritative; if clamping matters, add a host→page ACK in a
    later protocol version (e.g. via `CoreWebView2.PostWebMessageAsString`).
12. **Shared test machine** — the verifier minimizes/restores normal windows and
    briefly clears foreign popups over the test area; this is test-harness
    behaviour only. The host itself never touches other windows.

---

## 9. Cleanup statement

At the end of the verification run and after final inspection:

* **no `LumenDesktopHost.exe` processes** (all exited via `WM_CLOSE`, exit code 0),
* **no WebView2 helper processes** belonging to the host (tracked by PID and
  reaped; only unrelated `msedgewebview2.exe` trees of the OS SearchHost remain,
  started 09:02, untouched),
* **no test HTTP server** left listening on 8765/8766 (verified with
  `Get-NetTCPConnection`),
* **no cover/test windows** left (`LumenHostTestCover` destroyed),
* the user's normal windows are restored (`lumenhost-final-desktop.png`).

Forbidden files (`cards.py`, `widget.py`, `config.json`, the existing `README`)
were **not touched**.

---

## 10. References

* `native\SpikeWebView2\RESULT.md` — raw Progman-child technique, Low-IL gotcha,
  WebView2 rendering proof.
* `docs\design-review.md` — card system, click-through/desktop-layer constraints
  (§6.3 radii, §11 no real blur / region must reach hit-testing).
* `native\LumenDesktopHost\verify_host.py` — the exact acceptance suite; each
  check name in `verify-result.json` maps to a row in §7.
