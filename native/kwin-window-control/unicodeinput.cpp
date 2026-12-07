// SPDX-License-Identifier: GPL-2.0-or-later
#include "unicodeinput.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <memory>
#include <linux/input-event-codes.h>
#include <xkbcommon/xkbcommon.h>

namespace {
struct Key {
    const char *name;
    quint32 evdev;
};
constexpr std::array<Key,26> keys{{
    {"AD01",KEY_Q}, {"AD02",KEY_W}, {"AD03",KEY_E}, {"AD04",KEY_R}, {"AD05",KEY_T},
    {"AD06",KEY_Y}, {"AD07",KEY_U}, {"AD08",KEY_I}, {"AD09",KEY_O}, {"AD10",KEY_P},
    {"AC01",KEY_A}, {"AC02",KEY_S}, {"AC03",KEY_D}, {"AC04",KEY_F}, {"AC05",KEY_G},
    {"AC06",KEY_H}, {"AC07",KEY_J}, {"AC08",KEY_K}, {"AC09",KEY_L},
    {"AB01",KEY_Z}, {"AB02",KEY_X}, {"AB03",KEY_C}, {"AB04",KEY_V}, {"AB05",KEY_B},
    {"AB06",KEY_N}, {"AB07",KEY_M}
}};

QByteArray compileMap(xkb_context *context, const QList<char32_t> &symbols)
{
    QByteArray source = R"XKB(xkb_keymap {
        xkb_keycodes { include "evdev+aliases(qwerty)" };
        xkb_types { include "complete" };
        xkb_compatibility { include "complete" };
        xkb_symbols {
    )XKB";
    for (qsizetype i = 0; i < symbols.size(); ++i) {
        source += "key <" + QByteArray(keys[i].name) + "> { type=\"ONE_LEVEL\", [ U" +
                  QByteArray::number(quint32(symbols[i]),16).rightJustified(4,'0') + " ] };\n";
    }
    source += "}; };";
    std::unique_ptr<xkb_keymap,decltype(&xkb_keymap_unref)> map(
        xkb_keymap_new_from_string(context,source.constData(),XKB_KEYMAP_FORMAT_TEXT_V1,XKB_KEYMAP_COMPILE_NO_FLAGS),
        &xkb_keymap_unref);
    if (!map) return {};
    std::unique_ptr<xkb_state,decltype(&xkb_state_unref)> state(xkb_state_new(map.get()),&xkb_state_unref);
    if (!state) return {};
    for (qsizetype i = 0; i < symbols.size(); ++i) {
        if (xkb_state_key_get_utf32(state.get(),keys[i].evdev + 8) != symbols[i]) return {};
    }
    std::unique_ptr<char,decltype(&std::free)> serialized(
        xkb_keymap_get_as_string(map.get(),XKB_KEYMAP_FORMAT_TEXT_V1), &std::free);
    return QByteArray(serialized.get());
}
}

std::optional<QList<UnicodeKeyChunk>> prepareUnicode(const QString &text)
{
    if (text.isEmpty() || text.size() > 512 || !text.isValidUtf16()) return std::nullopt;
    const auto characters = text.toUcs4();
    if (characters.size() > 256) return std::nullopt;
    std::unique_ptr<xkb_context,decltype(&xkb_context_unref)> context(
        xkb_context_new(XKB_CONTEXT_NO_FLAGS), &xkb_context_unref);
    if (!context) return std::nullopt;
    QList<UnicodeKeyChunk> chunks;
    QList<char32_t> symbols;
    UnicodeKeyChunk chunk;
    for (char32_t character : characters) {
        if (!QChar::isPrint(character) || (QChar::isSpace(character) && character != U' ')) return std::nullopt;
        auto index = symbols.indexOf(character);
        if (index < 0) {
            if (symbols.size() == keys.size()) {
                chunk.map = compileMap(context.get(),symbols);
                if (chunk.map.isEmpty()) return std::nullopt;
                chunks.append(std::move(chunk));
                chunk = {};
                symbols.clear();
            }
            index = symbols.size();
            symbols.append(character);
        }
        chunk.keys.append(keys[index].evdev);
    }
    chunk.map = compileMap(context.get(),symbols);
    if (chunk.map.isEmpty()) return std::nullopt;
    chunks.append(std::move(chunk));
    return chunks;
}
