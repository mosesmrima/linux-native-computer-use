# License scope and third-party materials

Copyright 2026 Moses Mrima and contributors. Original project code is licensed under the GNU General Public License, version 3 or (at your option) any later version. See LICENSE. File-specific notices, upstream code and modifications to upstream files retain their applicable licenses.

| Material | License information and corresponding source |
| --- | --- |
| Mutter and KWin libraries and Debian packaging | The Debian packages include their copyright manifests under `/usr/share/doc/native-window-control-*/copyright`. The distribution kit contains the matching upstream source and Debian patch archives under `kit/source/`, plus the project changes under `kit/project/native/`. The manifests describe the licenses of individual upstream files. |
| KWin plugin and copied protocol definitions | Preserve the existing SPDX headers and upstream notices. KWin component files marked GPL-2.0-or-later may be used under GPL version 2 or any later version. The GPL version 2 text accompanies the project. The GTK Wayland protocol and GTK modifications retain the terms of their upstream files. |
| Vercel Labs agent-desktop 1.4.0 | Apache-2.0. The kit contains the pinned Linux release archive and the upstream license in `kit/project/integrations/licenses/agent-desktop-LICENSE`. [Upstream source](https://github.com/vercel-labs/agent-desktop/tree/v1.4.0) |
| Demonstration recordings | The project license applies to the contributors’ original material. Application interfaces, names and marks appearing in the recordings belong to their respective owners. |

The separately installed OpenAI desktop application and model service use their own terms. No OpenAI executable is bundled. The release bill of materials inventories the shipped archives and native packages. System-provided dependencies are documented in the installation guide and Debian package metadata.
