#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <gst/video/video.h>
#include <pygobject.h>

static PyObject *
read_rgba(PyObject *self, PyObject *sample_object)
{
    (void)self;
    if (!pyg_boxed_check(sample_object, GST_TYPE_SAMPLE)) {
        PyErr_SetString(PyExc_TypeError, "Expected a Gst.Sample");
        return NULL;
    }
    GstSample *sample = pyg_boxed_get(sample_object, GstSample);
    GstBuffer *buffer = gst_sample_get_buffer(sample);
    GstCaps *caps = gst_sample_get_caps(sample);
    GstVideoInfo info;
    if (!buffer || !caps || !gst_video_info_from_caps(&info, caps) ||
        !GST_VIDEO_INFO_IS_RGB(&info) || GST_VIDEO_INFO_N_PLANES(&info) != 1 ||
        GST_VIDEO_INFO_COMP_PSTRIDE(&info, 0) != 4) {
        PyErr_SetString(PyExc_ValueError, "Expected a negotiated packed 32-bit RGB frame");
        return NULL;
    }

    const guint frame_width = GST_VIDEO_INFO_WIDTH(&info);
    const guint frame_height = GST_VIDEO_INFO_HEIGHT(&info);
    const GstVideoCropMeta *crop = gst_buffer_get_video_crop_meta(buffer);
    if (crop && !(crop->x || crop->y || crop->width || crop->height))
        crop = NULL;
    const guint x = crop ? crop->x : 0;
    const guint y = crop ? crop->y : 0;
    const guint width = crop ? crop->width : frame_width;
    const guint height = crop ? crop->height : frame_height;
    if (!width || !height || x >= frame_width || y >= frame_height ||
        width > frame_width - x || height > frame_height - y ||
        width > PY_SSIZE_T_MAX / 4 / height) {
        PyErr_SetString(PyExc_ValueError, "PipeWire reported a crop outside the video buffer");
        return NULL;
    }

    GstVideoFrame frame;
    if (!gst_video_frame_map(&frame, &info, buffer, GST_MAP_READ)) {
        PyErr_SetString(PyExc_RuntimeError, "Unable to map the PipeWire video frame");
        return NULL;
    }
    const gint stride = GST_VIDEO_FRAME_PLANE_STRIDE(&frame, 0);
    if (stride < 0 || (gsize)stride < (gsize)(x + width) * 4) {
        gst_video_frame_unmap(&frame);
        PyErr_SetString(PyExc_ValueError, "RGB video stride does not contain the selected region");
        return NULL;
    }

    const gsize row_bytes = (gsize)width * 4;
    PyObject *rgba = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)(row_bytes * height));
    if (rgba) {
        guint8 *dest = (guint8 *)PyBytes_AS_STRING(rgba);
        const guint8 *source = GST_VIDEO_FRAME_PLANE_DATA(&frame, 0);
        source += (gsize)y * stride + (gsize)x * 4;
        const GstVideoFormatInfo *format = info.finfo;
        const guint red = GST_VIDEO_FORMAT_INFO_POFFSET(format, 0);
        const guint green = GST_VIDEO_FORMAT_INFO_POFFSET(format, 1);
        const guint blue = GST_VIDEO_FORMAT_INFO_POFFSET(format, 2);
        const gboolean has_alpha = GST_VIDEO_FORMAT_INFO_HAS_ALPHA(format);
        const guint alpha = GST_VIDEO_FORMAT_INFO_POFFSET(format, 3);
        for (guint row = 0; row < height; row++) {
            const guint8 *pixel = source + (gsize)row * stride;
            for (guint col = 0; col < width; col++, pixel += 4, dest += 4) {
                dest[0] = pixel[red];
                dest[1] = pixel[green];
                dest[2] = pixel[blue];
                dest[3] = has_alpha ? pixel[alpha] : 255;
            }
        }
    }
    gst_video_frame_unmap(&frame);
    if (!rgba)
        return NULL;
    return Py_BuildValue("NII", rgba, width, height);
}

static PyMethodDef methods[] = {
    {"read_rgba", read_rgba, METH_O, "Read the bounded video crop from a packed RGB sample as RGBA."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    .m_name = "_native_capture",
    .m_size = -1,
    .m_methods = methods,
};

PyMODINIT_FUNC
PyInit__native_capture(void)
{
    if (!pygobject_init(-1, -1, -1))
        return NULL;
    return PyModule_Create(&module);
}
