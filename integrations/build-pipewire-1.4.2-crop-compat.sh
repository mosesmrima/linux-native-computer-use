#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 /path/to/pipewire-1.4.2-source" >&2
    exit 2
fi
source_dir=$(realpath "$1")
cd "$(dirname "$0")/.."
source_file="$source_dir/src/gst/gstpipewiresrc.c"
if ! grep -Fq "version : '1.4.2'" "$source_dir/meson.build" ||
    [ "$(grep -Fc 'GstVideoCropMeta *meta = gst_buffer_get_video_crop_meta(buf);' "$source_file")" -ne 1 ]; then
    echo "Use an unmodified PipeWire 1.4.2 source tree" >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp "$source_dir"/src/gst/*.[ch] "$work/"
# Apply the upstream change that attaches a crop structure to each new GstBuffer.
sed -i 's/GstVideoCropMeta \*meta = gst_buffer_get_video_crop_meta(buf);/GstVideoCropMeta *meta = gst_buffer_add_video_crop_meta(buf);/' \
    "$work/gstpipewiresrc.c"
cat >"$work/config.h" <<'CONFIG'
#define PACKAGE "pipewire"
#define PACKAGE_VERSION "1.4.2"
#define HAVE_GSTREAMER_DEVICE_PROVIDER 1
#define HAVE_GSTREAMER_DMA_DRM 1
CONFIG

set -- libpipewire-0.3 gstreamer-1.0 gstreamer-base-1.0 gstreamer-video-1.0 \
    gstreamer-audio-1.0 gstreamer-allocators-1.0 gstreamer-net-1.0
cflags=$("${PKG_CONFIG:-pkg-config}" --cflags "$@")
libs=$("${PKG_CONFIG:-pkg-config}" --libs "$@")
mkdir -p "$work/gst"
for header in "$work"/*.h; do
    ln -s "$header" "$work/gst/$(basename "$header")"
done
# pkg-config supplies separate compiler arguments.
"${CC:-cc}" -O2 -fPIC -shared -Wl,-z,defs -D_GNU_SOURCE -I"$work" $cflags \
    "$work"/*.c $libs -lm -o "$work/libgstpipewire.so"
install -D -m 0755 "$work/libgstpipewire.so" build/gstreamer/libgstpipewire.so
