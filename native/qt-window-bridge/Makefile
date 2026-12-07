CXX ?= c++
PKG_CONFIG ?= pkg-config
QT_FLAGS ?= $(shell $(PKG_CONFIG) --cflags Qt6Widgets Qt6Network Qt6DBus)
QT_LIBS ?= $(shell $(PKG_CONFIG) --libs Qt6Widgets Qt6Network Qt6DBus)
MOC ?= $(shell $(PKG_CONFIG) --variable=libexecdir Qt6Core)/moc
BUILD ?= ../../build/qt-window-bridge
CXXFLAGS ?= -O2 -g
all: $(BUILD)/generic/libnativewindowbridge.so

$(BUILD)/bridge.moc: bridge.cpp metadata.json
	mkdir -p $(BUILD)
	$(MOC) $(QT_FLAGS) -I. $< -o $@

$(BUILD)/generic/libnativewindowbridge.so: bridge.cpp $(BUILD)/bridge.moc
	mkdir -p $(BUILD)/generic
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -std=c++17 -fPIC -shared -Wall -Wextra -Werror -I$(BUILD) $(QT_FLAGS) $< $(LDFLAGS) $(QT_LIBS) -o $@
