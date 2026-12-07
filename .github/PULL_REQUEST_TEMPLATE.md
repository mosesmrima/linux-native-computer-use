## What and why

<!-- What does this change and which problem does it solve? Link issues with "Fixes #123". -->

## How it was tested

- [ ] `uvx ruff check .` and `/usr/bin/python3 -m pytest` pass
- [ ] Desktop smoke test(s) run, if behaviour on a real desktop changed (name them and the desktop/compositor):
- [ ] `linux-native-computer-use doctor` output still makes sense, if prerequisites changed

## Checklist

- [ ] Access still requires the operator's explicit choice and stays revocable
- [ ] No window content, credentials or personal data in logs, tests or recordings
- [ ] Docs and `CHANGELOG.md` updated for user-visible changes
- [ ] No changes under `native/` unless the compositor packages were rebuilt and re-qualified (see docs/publishing.md)
