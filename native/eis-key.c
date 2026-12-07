#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libei.h>

static int64_t monotonic_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
        return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static bool parse_unsigned(const char *text, long max, long *output)
{
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno || end == text || *end || value < 0 || value > max)
        return false;
    *output = value;
    return true;
}

static int send_burst(struct ei *ei, struct ei_device *keyboard, const uint32_t *keys,
                      size_t count, bool timings)
{
    ei_device_start_emulating(keyboard, 1);
    for (size_t index = 0; index < count; index++) {
        uint64_t sent = ei_now(ei);
        ei_device_keyboard_key(keyboard, keys[index], true);
        ei_device_frame(keyboard, sent);
        ei_device_keyboard_key(keyboard, keys[index], false);
        ei_device_frame(keyboard, ei_now(ei));
        ei_dispatch(ei);
        if (timings)
            printf("%llu\n", (unsigned long long)sent);
        if (index + 1 == count)
            break;
        struct timespec gap = {.tv_nsec = 8000000};
        while (nanosleep(&gap, &gap) < 0 && errno == EINTR) {
        }
        ei_dispatch(ei);
        struct ei_event *event;
        while ((event = ei_get_event(ei)) != NULL) {
            enum ei_event_type type = ei_event_get_type(event);
            bool lost = type == EI_EVENT_DISCONNECT ||
                        ((type == EI_EVENT_DEVICE_PAUSED || type == EI_EVENT_DEVICE_REMOVED) &&
                         keyboard == ei_event_get_device(event));
            ei_event_unref(event);
            if (lost) {
                fputs("Keyboard stopped accepting input during the burst\n", stderr);
                return -1;
            }
        }
    }
    ei_device_stop_emulating(keyboard);
    ei_dispatch(ei);
    return 0;
}

static int send_keys(struct ei *ei, const uint32_t *keys, size_t count, bool timings)
{
    int64_t start = monotonic_ms();
    if (start < 0)
        return -1;
    int64_t deadline = start + 5000;
    struct pollfd input = {.fd = ei_get_fd(ei), .events = POLLIN};
    while (true) {
        int64_t now = monotonic_ms();
        if (now < 0 || now >= deadline)
            break;
        int ready = poll(&input, 1, (int)(deadline - now));
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready <= 0)
            break;

        ei_dispatch(ei);
        struct ei_device *keyboard = NULL;
        struct ei_event *event;
        bool disconnected = false;
        while ((event = ei_get_event(ei)) != NULL) {
            enum ei_event_type type = ei_event_get_type(event);
            if (type == EI_EVENT_SEAT_ADDED) {
                ei_seat_bind_capabilities(ei_event_get_seat(event), EI_DEVICE_CAP_KEYBOARD, NULL);
            } else if (type == EI_EVENT_DEVICE_RESUMED) {
                struct ei_device *candidate = ei_event_get_device(event);
                if (ei_device_has_capability(candidate, EI_DEVICE_CAP_KEYBOARD)) {
                    if (keyboard)
                        ei_device_unref(keyboard);
                    keyboard = ei_device_ref(candidate);
                }
            } else if ((type == EI_EVENT_DEVICE_PAUSED || type == EI_EVENT_DEVICE_REMOVED) &&
                       keyboard == ei_event_get_device(event)) {
                keyboard = ei_device_unref(keyboard);
            } else if (type == EI_EVENT_DISCONNECT) {
                disconnected = true;
            }
            ei_event_unref(event);
        }
        if (disconnected) {
            if (keyboard)
                ei_device_unref(keyboard);
            fputs("EIS disconnected before a keyboard became ready\n", stderr);
            return -1;
        }
        if (keyboard) {
            int result = send_burst(ei, keyboard, keys, count, timings);
            ei_device_unref(keyboard);
            return result;
        }
    }
    fputs("EIS did not offer a ready keyboard within five seconds\n", stderr);
    return -1;
}

int main(int argc, char **argv)
{
    bool timings = argc > 1 && strcmp(argv[1], "--timings") == 0;
    int first = timings ? 2 : 1;
    long fd;
    uint32_t keys[128];
    int count = argc - first - 1;
    if (count < 1 || count > 128 || !parse_unsigned(argv[first], INT_MAX, &fd) || fd < 3) {
        fputs("usage: desktop-control-eis-key [--timings] FD EVDEV_KEYCODE [EVDEV_KEYCODE ...]\n", stderr);
        return 2;
    }
    for (int index = 0; index < count; index++) {
        long key;
        if (!parse_unsigned(argv[first + 1 + index], 0x2ff, &key) || key == 0) {
            fputs("Invalid evdev keycode\n", stderr);
            return 2;
        }
        keys[index] = (uint32_t)key;
    }
    struct ei *ei = ei_new_sender(NULL);
    if (!ei) {
        fputs("Could not allocate libei sender\n", stderr);
        return 1;
    }
    ei_configure_name(ei, "Native Linux desktop control");
    if (ei_setup_backend_fd(ei, (int)fd) < 0) {
        fputs("Could not set up the authorized EIS connection\n", stderr);
        ei_unref(ei);
        return 1;
    }
    int result = send_keys(ei, keys, (size_t)count, timings);
    ei_unref(ei);
    return result == 0 ? 0 : 1;
}
