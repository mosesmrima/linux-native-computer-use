# Vercel accessibility and compositor window control on Wayland

Vercel’s `agent-desktop` 1.4.0 and this project's routed host both edited a GTK 4 window while a second application kept keyboard focus. The Vercel CLI found the controls by name and edited the field through an accessibility reference. The compositor host clicked coordinates in the approved window's image and typed into the field. Only the compositor host returned a selected-window image in these runs. [Vercel release](https://github.com/vercel-labs/agent-desktop/releases/tag/v1.4.0) · [Raw measurements](../recordings/vercel-routed-comparison.json)

## Measured task

An already-open, partially covered GTK window contained a button with a counter and a blank entry. A separate input driver typed continuously in the foreground notes app. Each backend observed and activated the button twelve times, then entered `venue confirmed for friday`. All four runs reached `Confirm 12`, saved the exact text in the target application's change callback, and preserved every foreground character. A screen recorder independent of the tested backend captured a final frame in each run. OCR verified both the counter and the complete text in the visible part of the target.

| Desktop and interface | Observe then activate, median | Observe, median | Activate to GTK callback, median | Field edit, one observation¹ | Foreground characters retained |
| --- | ---: | ---: | ---: | ---: | ---: |
| GNOME, Vercel CLI | 1,648 ms | 599 ms | 1,052 ms | 1,630 ms | 232 / 232 |
| GNOME, routed host | 482 ms | 241 ms | 228 ms | 499 ms | 80 / 80 |
| KDE, Vercel CLI | 2,522 ms | 798 ms | 1,743 ms | 1,587 ms | 480 / 480 |
| KDE, routed host | 200 ms | 143 ms | 47 ms | 181 ms | 140 / 140 |

¹ The field edit measures one action sequence through receipt by GTK, following a fresh observation outside the timer. Vercel used `set-value`; the routed host clicked the entry and typed. The notes driver kept running until the tested backend finished, so longer runs received more foreground characters.

The CLI ran `snapshot --window-id` followed by `click <ref>` for each button. The routed host called the same Python dispatch functions used by the Codex tool host, kept its D-Bus grant open, captured the selected window and clicked against that frame token. Both used a real GTK callback as acknowledgement. Two warm-ups preceded ten timed iterations in each arm. The serial run reversed backend order on KDE. Consent, initial window discovery, deliberate inter-click spacing and model time were outside the timings. CLI process startup, semantic traversal, image processing, compositor scheduling and load on this single machine contribute to the results. They measure the cost of running this task through these interfaces. [Benchmark fixture](../tests/compositor-seat/compare_backends.py)

## What each interface supplied

| Capability exercised | Vercel CLI 1.4.0 | Routed host |
| --- | --- | --- |
| Obtain a target | Enumerated windows on the private accessibility bus. The harness selected a unique PID and title. | The desktop's picker approved a window for one D-Bus owner. |
| Discover the button and entry | A semantic snapshot returned named control references. | Frame dimensions and fixed, known fixture positions supplied click coordinates. |
| Read target pixels | `screenshot --window-id` returned `PLATFORM_NOT_SUPPORTED` on GNOME and KDE. | Returned a 642 × 699 GNOME image and a 497 × 517 KDE image. Both contained the target button colour and excluded the covering notes application's background colour. |
| Operate while another user types | Foreground text and focus checks passed on both desktops. | Foreground text and focus checks passed on both desktops. |

Window screenshot support above refers to the specific upstream command tested. The fixture exposes usable accessibility information, so these measurements cover conventional GTK controls. Electron, custom-drawn content, application launch, shortcuts, model reasoning, multiple simultaneous agents and other operating systems need separate evidence. Signed-in Codex and released VS Code runs are documented separately. [Compositor verification](compositor-trial.md) · [Upstream CLI documentation](https://github.com/vercel-labs/agent-desktop/blob/v1.4.0/README.md)

## Reproduce

Use Debian 13 amd64 with GNOME Shell and Mutter 48.7, KWin 6.3.6, GTK 4.18.6, the matching routed compositor builds, FFmpeg and Tesseract with English data. The tested upstream Linux x86_64 release archive SHA-256 was `f602cc8c33374a99bdb03d9af3ebe1abc36b0216d18c6914cb780960139cf6f3`. Supply the executable extracted from that archive. Both arms use the same compositor build on each desktop.

```sh
MUTTER_BUILD="$PWD/build/routed-mutter" \
KWIN_TRIAL_LIBRARY_DIR="$PWD/build/routed-kwin/lib" \
KWIN_TRIAL_PLUGIN_DIR="$PWD/build/routed-kwin/plugins" \
/usr/bin/python3 tests/compare_desktops.py \
  --agent-desktop /absolute/path/to/agent-desktop \
  --output /tmp/vercel-routed-comparison.json
```

The runners create private compositor, accessibility and session buses and synthetic windows. Each prints its lab directory with the original camera recording. The combined JSON is written after all four recordings pass the OCR checks. Use `--kde-runner` when KWin and its distro libraries are in a separate sysroot, and `--tesseract` to select an alternate OCR executable. [Runner](../tests/compare_desktops.py)
