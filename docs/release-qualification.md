# Debian 13 window-control qualification

The experimental2 build runs a caller-bound window picker inside GNOME Shell 48.7 or KWin 6.3.6. In a login started with the matching compositor, the operator can select an already-open native Wayland window. Codex can capture it and send supported input while the operator types into a different application. The portable bundle includes the dedicated signed-in host and the window-scoped Sky transport. The user command is `codex-window --compositor`. [Install, check status and roll back](compositor-login.md)

| Question | Result on the tested builds |
| --- | --- |
| Can two agents work while the operator types? | Two separate controller processes edited independent clients. GNOME retained 19/19 foreground characters and KDE retained 66/66. Cross-grant tokens and same-client sibling grants were refused. Stopping or taking over one grant left the other active. The GNOME implementation supports two simultaneous grants. |
| Does one consent also identify the accessibility tree? | With the gtk-shell v7 GTK backport, the picker, AT-SPI provider and object path identified the same window on both desktops. The pinned Vercel adapter observed a named button, the compositor clicked it, the sibling's callback stayed untouched and handle replay failed. GNOME also verified client-decorated window coordinates. |
| What inputs reached real widgets? | GTK reported two-axis wheel motion, a native drag, the 15 supported editing/navigation chords and multilingual text with emoji. The test switched temporary per-client keymaps and verified an ordinary ASCII key afterward. Electron 37.2.3 reported trusted clicks, preserved the unsaved draft in its other field and read back the exact text `café Ελληνικά Nairobi ☃ X!` while the foreground apps retained 76/76 and 120/120 characters on GNOME and KDE. |
| Can the installed Codex SDK call the provider? | The bundled Sky 0.7.18 JavaScript client obtained a selected-window image, clicked, typed, used BackSpace and verified revocation and snapshot-file cleanup on GNOME and KDE. The dedicated host also uses Codex App Server dynamic tools. The stock desktop chat still lacks a verified provider registration for its Linux `@Computer` entry. |
| Can the packages be enabled and rolled back? | Both final packages passed dpkg installation and purge in a disposable root. A private systemd user manager loaded the actual per-user settings. Fresh compositor processes mapped the packaged libraries after enable and the stock libraries after rollback. Conflicting overrides and unrelated changes were preserved. Debian's `startplasma-wayland` also started a nested Plasma workspace with KWin, session management, one desktop, one panel and the pre-consent endpoint. |
| Is the routed host faster than Vercel? | On one GTK observe-and-activate workload the routed host had lower medians on both desktops. Both interfaces activated the intended button. The benchmark excludes model time and cannot establish a general product ranking. [Fixture, method and 40 timed samples](comparison.md) |

## Recordings

[Machine-readable application readbacks and foreground counts](../recordings/experimental2-acceptance.json) accompany these recordings.

The first two recordings show the installed host running a signed-in Codex model. It edited an already-open VS Code file on each desktop. VS Code autosaved the expected 39 bytes and the foreground editor kept focus throughout. The other recordings use local test controllers and a separate foreground input driver.

- [GNOME, signed-in Codex editing VS Code with 284/284 foreground characters](../recordings/gnome-experimental2-vscode.mp4)
- [KDE, signed-in Codex editing VS Code with 520/520 foreground characters](../recordings/kwin-experimental2-vscode.mp4)

- [GNOME, two controllers and foreground typing](../recordings/gnome-two-agents-and-foreground.mp4)
- [KDE, two controllers, scrolling, drag and foreground typing](../recordings/kwin-two-agents-and-foreground.mp4)
- [GNOME, Electron multilingual readback](../recordings/gnome-electron-multilingual.mp4)
- [KDE, Electron multilingual readback](../recordings/kwin-electron-multilingual.mp4)

## Release limits

- **Window identity.** A client must publish its accessible root on the approved Wayland surface to enable the combined tree. The Debian 4.18 GTK backport is supplied as source. Applications already using an older GTK or Electron binary can still use the supported pixel operations in the opted-in login. The toolkit identity cannot be retrofitted into an already-running binary by the host. [GTK protocol and private-library test](../native/gtk-window-identity/README.md)
- **Input and capture.** Modal or child surfaces, unsupported buffers and ambiguous geometry can cause refusal. This qualification covers normal root windows. XWayland, additional compositors, scaled configurations, unrestricted shortcuts, clipboard transfer, arbitrary drag-and-drop and IME composition have no general acceptance claim. Two windows that share one Wayland connection cannot receive independent simultaneous grants.
- **Unicode.** On the tested Electron version a supplementary-plane keysym was truncated. The host withholds the entire string before dispatch unless the grant carries a verified GTK accessibility root. Common BMP text was tested on Electron and GTK. Emoji input was tested on GTK.
- **Deployment.** Packages are pinned to specific Debian amd64 revisions. The nested sessions cover compositor startup, desktop startup and rollback. Physical GDM/SDDM login, upgrades and other distributions require their own acceptance runs. There has been no independent security review or upstream acceptance of these private compositor interfaces.
