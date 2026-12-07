---
name: approved-window
description: Use the local Computer (Wayland) integration for a requested task in one already-open window on a supported Linux compositor. The operator selects the window in the desktop picker.
---

Run the installed `codex-window --compositor --prompt TASK` on the local desktop, passing the user's scoped task as one literal argument. Use proper argument quoting or an argument-vector subprocess. This starts a dedicated Codex turn for the selected window. Allow the operator to choose the window, then wait for the host's result and report what it verified. Revocation ends that grant. If the local host or compositor is unavailable, report the error. Do not switch to global input or choose a target on the operator's behalf.
