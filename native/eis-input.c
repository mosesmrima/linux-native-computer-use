#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <libei.h>
#include <math.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include <xkbcommon/xkbcommon.h>

#define CAPSULE_NAME "desktop_control.eis"
#define MAX_DEVICES 32

/* A device's capabilities are valid for its lifetime. Retire this connection
 * on topology changes so a pending gesture cannot continue on a new target. */
struct sender {
    struct ei *ei;
    struct xkb_keymap *keymap;
    struct ei_device *keymap_device;
    struct ei_device *modifier_device;
    uint32_t depressed, latched, locked, group;
    struct ei_device *devices[MAX_DEVICES];
    size_t count;
    bool retired;
    uint32_t sequence;
};

static void destroy(PyObject *capsule)
{
    struct sender *s = PyCapsule_GetPointer(capsule, CAPSULE_NAME);
    for (size_t i = 0; i < s->count; i++)
        ei_device_unref(s->devices[i]);
    xkb_keymap_unref(s->keymap);
    ei_unref(s->ei);
    PyMem_Free(s);
}

static PyObject *open_sender(PyObject *self, PyObject *args)
{
    (void)self;
    int fd;
    if (!PyArg_ParseTuple(args, "i", &fd))
        return NULL;
    struct sender *s = PyMem_Calloc(1, sizeof(*s));
    if (!s)
        return PyErr_NoMemory();
    s->ei = ei_new_sender(NULL);
    if (!s->ei) {
        PyMem_Free(s);
        return PyErr_NoMemory();
    }
    ei_configure_name(s->ei, "Wayland desktop controller");
    int owned = dup(fd);
    if (owned < 0 || ei_setup_backend_fd(s->ei, owned) < 0) {
        ei_unref(s->ei);
        PyMem_Free(s);
        return PyErr_Format(PyExc_RuntimeError, "Could not open authorized EIS connection");
    }
    PyObject *capsule = PyCapsule_New(s, CAPSULE_NAME, destroy);
    if (!capsule) {
        ei_unref(s->ei);
        PyMem_Free(s);
    }
    return capsule;
}

static void dispatch(struct sender *s)
{
    ei_dispatch(s->ei);
    struct ei_event *e;
    while ((e = ei_get_event(s->ei))) {
        switch (ei_event_get_type(e)) {
        case EI_EVENT_SEAT_ADDED:
            ei_seat_bind_capabilities(ei_event_get_seat(e), EI_DEVICE_CAP_POINTER_ABSOLUTE,
                EI_DEVICE_CAP_BUTTON, EI_DEVICE_CAP_SCROLL, EI_DEVICE_CAP_KEYBOARD, NULL);
            break;
        case EI_EVENT_DEVICE_RESUMED: {
            struct ei_device *d = ei_event_get_device(e);
            if (s->count == MAX_DEVICES) {
                s->retired = true;
                break;
            }
            s->devices[s->count++] = ei_device_ref(d);
            ei_device_start_emulating(d, ++s->sequence);
            break;
        }
        case EI_EVENT_KEYBOARD_MODIFIERS:
            s->modifier_device = ei_event_get_device(e);
            s->depressed = ei_event_keyboard_get_xkb_mods_depressed(e);
            s->latched = ei_event_keyboard_get_xkb_mods_latched(e);
            s->locked = ei_event_keyboard_get_xkb_mods_locked(e);
            s->group = ei_event_keyboard_get_xkb_group(e);
            break;
        case EI_EVENT_DEVICE_REMOVED:
        case EI_EVENT_DEVICE_PAUSED:
            for (size_t i = 0; i < s->count; i++)
                if (s->devices[i] == ei_event_get_device(e))
                    s->retired = true;
            break;
        case EI_EVENT_DISCONNECT:
        case EI_EVENT_SEAT_REMOVED:
            s->retired = true;
            break;
        default:
            break;
        }
        ei_event_unref(e);
    }
}

static struct ei_device *device_for(struct sender *s, enum ei_device_capability cap)
{
    uint64_t deadline = ei_now(s->ei) + 3000000;
    struct pollfd input = {.fd = ei_get_fd(s->ei), .events = POLLIN};
    while (true) {
        dispatch(s);
        if (s->retired) {
            PyErr_SetString(PyExc_RuntimeError, "EIS devices changed or the session ended");
            return NULL;
        }
        for (size_t i = 0; i < s->count; i++)
            if (ei_device_has_capability(s->devices[i], cap))
                return s->devices[i];
        uint64_t now = ei_now(s->ei);
        if (now >= deadline)
            break;
        int ready = poll(&input, 1, (int)((deadline - now + 999) / 1000));
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready <= 0)
            break;
    }
    PyErr_SetString(PyExc_RuntimeError, "EIS did not supply the requested input device");
    return NULL;
}

static PyObject *emit(PyObject *self, PyObject *args)
{
    (void)self;
    PyObject *capsule;
    const char *action;
    double x, y;
    if (!PyArg_ParseTuple(args, "Osdd", &capsule, &action, &x, &y))
        return NULL;
    struct sender *s = PyCapsule_GetPointer(capsule, CAPSULE_NAME);
    if (!s)
        return NULL;
    if (!isfinite(x) || !isfinite(y))
        return PyErr_Format(PyExc_ValueError, "EIS coordinates must be finite");
    struct ei_device *d;
    if (strcmp(action, "scroll") == 0 || strcmp(action, "stop") == 0) {
        d = device_for(s, EI_DEVICE_CAP_SCROLL);
        if (!d)
            return NULL;
        if (strcmp(action, "scroll") == 0)
            ei_device_scroll_delta(d, x, y);
        else
            ei_device_scroll_stop(d, x != 0, y != 0);
    } else if (strcmp(action, "key") == 0 || strcmp(action, "button") == 0) {
        if (x < 1 || x > 0x2ff || x != (int)x || (y != 1 && y != 0))
            return PyErr_Format(PyExc_ValueError, "Invalid evdev code or state");
        bool key = strcmp(action, "key") == 0;
        d = device_for(s, key ? EI_DEVICE_CAP_KEYBOARD : EI_DEVICE_CAP_BUTTON);
        if (!d)
            return NULL;
        if (key)
            ei_device_keyboard_key(d, (uint32_t)x, y != 0);
        else
            ei_device_button_button(d, (uint32_t)x, y != 0);
    } else {
        return PyErr_Format(PyExc_ValueError, "Unknown EIS action");
    }
    ei_device_frame(d, ei_now(s->ei));
    dispatch(s);
    Py_RETURN_NONE;
}

static PyObject *move_to(PyObject *self, PyObject *args)
{
    (void)self;
    PyObject *capsule;
    const char *mapping;
    double x, y;
    if (!PyArg_ParseTuple(args, "Ozdd", &capsule, &mapping, &x, &y))
        return NULL;
    if (!(x >= 0 && x < 1 && y >= 0 && y < 1))
        return PyErr_Format(PyExc_ValueError, "Position is outside the captured frame");
    struct sender *s = PyCapsule_GetPointer(capsule, CAPSULE_NAME);
    if (!s || !device_for(s, EI_DEVICE_CAP_POINTER_ABSOLUTE))
        return NULL;
    struct ei_device *target = NULL;
    struct ei_region *selected = NULL;
    for (size_t i = 0; i < s->count; i++) {
        struct ei_device *d = s->devices[i];
        if (!ei_device_has_capability(d, EI_DEVICE_CAP_POINTER_ABSOLUTE))
            continue;
        struct ei_region *region;
        for (size_t j = 0; (region = ei_device_get_region(d, j)); j++) {
            const char *id = ei_region_get_mapping_id(region);
            if (mapping && (!id || strcmp(id, mapping) != 0))
                continue;
            if (selected)
                return PyErr_Format(PyExc_RuntimeError, "Ambiguous EIS monitor regions");
            target = d;
            selected = region;
        }
    }
    if (!selected)
        return PyErr_Format(PyExc_RuntimeError, "No EIS region corresponds to the selected monitor");
    double px = ei_region_get_x(selected) + x * ei_region_get_width(selected);
    double py = ei_region_get_y(selected) + y * ei_region_get_height(selected);
    ei_device_pointer_motion_absolute(target, px, py);
    ei_device_frame(target, ei_now(s->ei));
    dispatch(s);
    Py_RETURN_NONE;
}

static struct xkb_keymap *read_keymap(struct ei_device *d)
{
    struct ei_keymap *map = ei_device_keyboard_get_keymap(d);
    if (!map || ei_keymap_get_type(map) != EI_KEYMAP_TYPE_XKB) {
        PyErr_SetString(PyExc_RuntimeError, "EIS keyboard has no XKB keymap");
        return NULL;
    }
    size_t size = ei_keymap_get_size(map);
    if (!size || size > 16U * 1024U * 1024U) {
        PyErr_SetString(PyExc_RuntimeError, "Invalid EIS keymap size");
        return NULL;
    }
    char *data = mmap(NULL, size, PROT_READ, MAP_PRIVATE, ei_keymap_get_fd(map), 0);
    if (data == MAP_FAILED) {
        PyErr_SetFromErrno(PyExc_OSError);
        return NULL;
    }
    struct xkb_context *ctx = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    struct xkb_keymap *km = ctx ? xkb_keymap_new_from_buffer(ctx, data, size - (data[size - 1] == '\0'),
        XKB_KEYMAP_FORMAT_TEXT_V1, XKB_KEYMAP_COMPILE_NO_FLAGS) : NULL;
    munmap(data, size);
    xkb_context_unref(ctx);
    if (!km)
        PyErr_SetString(PyExc_RuntimeError, "Cannot parse the EIS keyboard map");
    return km;
}

static PyObject *resolve_key(PyObject *self, PyObject *args)
{
    (void)self;
    PyObject *capsule;
    unsigned int wanted;
    if (!PyArg_ParseTuple(args, "OI", &capsule, &wanted))
        return NULL;
    struct sender *s = PyCapsule_GetPointer(capsule, CAPSULE_NAME);
    if (!s)
        return NULL;
    struct ei_device *d = device_for(s, EI_DEVICE_CAP_KEYBOARD);
    if (!d)
        return NULL;
    if (s->keymap_device != d) {
        xkb_keymap_unref(s->keymap);
        s->keymap = read_keymap(d);
        if (!s->keymap)
            return NULL;
        s->keymap_device = d;
    }
    if (s->modifier_device && s->modifier_device != d)
        return PyErr_Format(PyExc_RuntimeError, "Modifier state belongs to another EIS keyboard");
    struct xkb_state *state = xkb_state_new(s->keymap);
    if (!state)
        return PyErr_NoMemory();
    xkb_mod_index_t shift = xkb_keymap_mod_get_index(s->keymap, XKB_MOD_NAME_SHIFT);
    PyObject *result = NULL;
    for (int shifted = 0; shifted <= 1 && !result; shifted++) {
        if (shifted && shift >= sizeof(xkb_mod_mask_t) * 8)
            break;
        uint32_t depressed = s->depressed | (shifted ? 1u << shift : 0);
        xkb_state_update_mask(state, depressed, s->latched, s->locked, 0, 0, s->group);
        for (xkb_keycode_t k = xkb_keymap_min_keycode(s->keymap); k <= xkb_keymap_max_keycode(s->keymap); k++) {
            if (k > 8 && k - 8 <= 0x2ff && xkb_state_key_get_one_sym(state, k) == wanted) {
                result = Py_BuildValue("(iO)", (int)k - 8, shifted ? Py_True : Py_False);
                break;
            }
        }
    }
    xkb_state_unref(state);
    if (!result && !PyErr_Occurred())
        PyErr_Format(PyExc_ValueError, "Keysym 0x%x needs an unavailable modifier in layout %u", wanted, s->group);
    return result;
}

static PyMethodDef methods[] = {
    {"resolve_key", resolve_key, METH_VARARGS, NULL},
    {"open", open_sender, METH_VARARGS, NULL},
    {"emit", emit, METH_VARARGS, NULL},
    {"move_to", move_to, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {
    .m_base = PyModuleDef_HEAD_INIT, .m_name = "_native_eis", .m_size = -1, .m_methods = methods
};
PyMODINIT_FUNC PyInit__native_eis(void) { return PyModule_Create(&module); }
