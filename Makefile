PKG_CONFIG ?= pkg-config
PYTHON_CONFIG ?= python3-config
CFLAGS ?= -O2 -g
WINDOW_CAPTURE = desktop_control/_native_capture$(shell $(PYTHON_CONFIG) --extension-suffix)

.PHONY: all
all: build/desktop-control-eis-key window-capture

.PHONY: window-capture
window-capture: $(WINDOW_CAPTURE)

build/desktop-control-eis-key: native/eis-key.c
	mkdir -p $(@D)
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra -Werror \
		$$($(PKG_CONFIG) --cflags libei-1.0) $< $(LDFLAGS) \
		$$($(PKG_CONFIG) --libs libei-1.0) -o $@

$(WINDOW_CAPTURE): native/window-frame.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra -Werror -fPIC -shared \
		$$($(PYTHON_CONFIG) --includes) \
		$$($(PKG_CONFIG) --cflags pygobject-3.0 gstreamer-video-1.0) $< $(LDFLAGS) \
		$$($(PKG_CONFIG) --libs pygobject-3.0 gstreamer-video-1.0) -o $@

NATIVE_EIS = desktop_control/_native_eis$(shell $(PYTHON_CONFIG) --extension-suffix)
.PHONY: eis-input
all: eis-input
eis-input: $(NATIVE_EIS)

$(NATIVE_EIS): native/eis-input.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -Wall -Wextra -Werror -fPIC -shared \
		$$($(PYTHON_CONFIG) --includes) $$($(PKG_CONFIG) --cflags libei-1.0 xkbcommon) $< \
		$(LDFLAGS) $$($(PKG_CONFIG) --libs libei-1.0 xkbcommon) -o $@

.PHONY: install-window
install-window:
	/usr/bin/python3 integrations/install-window $(if $(AGENT_DESKTOP_ARCHIVE),--archive "$(AGENT_DESKTOP_ARCHIVE)") $(if $(WINDOW_BUNDLE),--bundle "$(WINDOW_BUNDLE)") $(if $(WINDOW_QT_PLUGIN),--qt-plugin "$(WINDOW_QT_PLUGIN)")

.PHONY: qt-window-bridge install-visual-window
qt-window-bridge:
	$(MAKE) -C native/qt-window-bridge

install-visual-window: qt-window-bridge
	$(MAKE) install-window WINDOW_QT_PLUGIN="$(CURDIR)/build/qt-window-bridge/generic/libnativewindowbridge.so"
