"""LV2 native UI host helper (run isolated; the app launches it as a process).

Opens a plugin's own LV2 UI window the way hosts like jalv and
EasyEffects do (see EasyEffects' lv2_ui.cpp): the plugin's UI binary is
loaded and instantiated directly, and every control change the user
makes is printed as a JSON line on stdout:

    {"symbol": "gain", "value": 0.5}

Two UI kinds are handled:

- ``ui:X11UI`` (LSP): the UI embeds into an X11 parent window, so the
  helper creates a Qt container under XWayland and passes its window id
  through the ``ui:parent`` feature.
- UIs with ``ui:showInterface`` (GtkUI etc.): the UI opens its own
  window; show() is called and no parent is passed.

The plugin instance is created but never fed audio: meters idle while
the controls, curves and graphs work. Everything happens in this
process on purpose: a misbehaving UI binary can only crash this helper,
never the application.
"""

import ctypes
import json
import os
import sys
import threading
import time

# Not setdefault: the helper embeds X11 windows no matter what platform
# the app itself runs on, so an inherited setting must never override this
os.environ["QT_QPA_PLATFORM"] = "xcb"  # the parent must be an X11 window

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

from . import lv2

_LV2 = "http://lv2plug.in/ns/lv2core#"
_URID_MAP_URI = "http://lv2plug.in/ns/ext/urid#map"
_URID_UNMAP_URI = "http://lv2plug.in/ns/ext/urid#unmap"
_OPTIONS_FEATURE = "http://lv2plug.in/ns/ext/options#options"
_LOG_FEATURE = "http://lv2plug.in/ns/ext/log#log"
_INSTANCE_ACCESS = "http://lv2plug.in/ns/ext/instance-access#instanceAccess"
_DATA_ACCESS = "http://lv2plug.in/ns/ext/data-access#dataAccess"
_UI_PARENT = "http://lv2plug.in/ns/extensions/ui#parent"
_UI_IDLE = "http://lv2plug.in/ns/extensions/ui#idleInterface"
_UI_SHOW = "http://lv2plug.in/ns/extensions/ui#showInterface"
_UI_RESIZE = "http://lv2plug.in/ns/extensions/ui#resize"
_UI_FIXED = "http://lv2plug.in/ns/extensions/ui#fixedSize"
_UI_NO_RESIZE = "http://lv2plug.in/ns/extensions/ui#noUserResize"
_UI_RESIDENT = "http://lv2plug.in/ns/extensions/ui#makeResident"
_UI_SORESIDENT = "http://lv2plug.in/ns/extensions/ui#makeSONameResident"
_ATOM_INT = "http://lv2plug.in/ns/ext/atom#Int"
_ATOM_SEQUENCE = "http://lv2plug.in/ns/ext/atom#Sequence"
_BUF_SIZE = "http://lv2plug.in/ns/ext/buf-size#"
_PARAMS = "http://lv2plug.in/ns/ext/parameters#"

RATE = 48000
BLOCK = 1024

# --- LV2 C structures -------------------------------------------------------

_URIDMapFn = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p, ctypes.c_char_p)
_URIDUnmapFn = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32)
_LogPrintfFn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
_LogVPrintfFn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
_DataAccessFn = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p)
_ResidentFn = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p)
_ResizeFn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
_WriteFn = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32,
                             ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)


class _URIDMap(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("map", _URIDMapFn)]


class _URIDUnmap(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("unmap", _URIDUnmapFn)]


class _Log(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("printf", _LogPrintfFn),
                ("vprintf", _LogVPrintfFn)]


class _UIResize(ctypes.Structure):
    _fields_ = [("host", ctypes.c_void_p), ("ui_resize", _ResizeFn)]


class _Option(ctypes.Structure):
    _fields_ = [("context", ctypes.c_uint32), ("subject", ctypes.c_uint32),
                ("size", ctypes.c_uint32), ("type", ctypes.c_uint32),
                ("value", ctypes.c_void_p)]


class _Feature(ctypes.Structure):
    _fields_ = [("URI", ctypes.c_char_p), ("data", ctypes.c_void_p)]


class _UIDescriptor(ctypes.Structure):
    _fields_ = [("URI", ctypes.c_char_p), ("instantiate", ctypes.c_void_p),
                ("cleanup", ctypes.c_void_p), ("port_event", ctypes.c_void_p),
                ("extension_data", ctypes.c_void_p)]


class _IdleInterface(ctypes.Structure):
    _fields_ = [("idle", ctypes.c_void_p)]


class _ShowInterface(ctypes.Structure):
    _fields_ = [("show", ctypes.c_void_p), ("hide", ctypes.c_void_p)]


# --- raw X11 helpers ---------------------------------------------------------
# The embedding path talks to the X server directly (below Qt), so window
# existence must be verified on the server, not assumed from the client.

class _XWindowAttributes(ctypes.Structure):
    """XWindowAttributes; only the shape matters, not the contents."""

    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32),
                ("width", ctypes.c_int32), ("height", ctypes.c_int32),
                ("border_width", ctypes.c_int32), ("depth", ctypes.c_int32),
                ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong),
                ("window_class", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int),
                ("backing_planes", ctypes.c_ulong), ("backing_pixel", ctypes.c_ulong),
                ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int),
                ("all_event_masks", ctypes.c_long), ("your_event_mask", ctypes.c_long),
                ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


_XErrorHandlerFn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _open_x11():
    """A libX11 handle, or None when it is not installed."""
    try:
        return ctypes.CDLL("libX11.so.6")
    except OSError:
        return None


def _x11_calls(x11):
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XSetErrorHandler.restype = ctypes.c_void_p
    x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    x11.XGetWindowAttributes.restype = ctypes.c_int
    x11.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                         ctypes.POINTER(_XWindowAttributes)]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XReparentWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                    ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
    x11.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XFlush.argtypes = [ctypes.c_void_p]


def _window_exists(x11, display, xid):
    """Whether the X server knows this window; round-trips our display."""
    failed = []

    def _ignore_error(_display, _event):
        failed.append(True)
        return 0

    handler = _XErrorHandlerFn(_ignore_error)
    previous = x11.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
    try:
        attrs = _XWindowAttributes()
        status = x11.XGetWindowAttributes(display, ctypes.c_ulong(xid),
                                          ctypes.byref(attrs))
        x11.XSync(display, 0)
    finally:
        x11.XSetErrorHandler(previous)
    return bool(status) and not failed


def _await_window(x11, display, xid, what, timeout=3.0):
    """Wait until the server has really created this window.

    A window id is only a client-side number until the server processes the
    create request. The UI creates its window over its own X connection, so
    handing out an id before the request lands kills it with a BadWindow
    abort — the classic "window instantly closes" failure.
    """
    deadline = time.monotonic() + timeout
    while not _window_exists(x11, display, xid):
        if time.monotonic() >= deadline:
            print(f"[native ui] {what} window {xid:#x} did not appear on the "
                  f"X server within {timeout:.0f}s", file=sys.stderr)
            return False
        time.sleep(0.01)
    return True


def _embed_window(x11, display, window, parent):
    """Reparent and map under an error guard; True when it worked.

    Without the guard a failed reparent reaches libX11's default error
    handler, which kills the whole helper process.
    """
    errors = []

    def _log_error(_display, _event):
        errors.append(True)
        return 0

    handler = _XErrorHandlerFn(_log_error)
    previous = x11.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
    try:
        x11.XReparentWindow(display, ctypes.c_ulong(window),
                            ctypes.c_ulong(parent), 0, 0)
        x11.XMapWindow(display, ctypes.c_ulong(window))
        x11.XSync(display, 0)
    finally:
        x11.XSetErrorHandler(previous)
    return not errors


class _Container(QWidget):
    """The window an X11UI's own X11 window gets reparented into."""

    def __init__(self, title):
        super().__init__()
        self.setWindowTitle(title)
        self.resize(900, 600)

    def closeEvent(self, event):
        QApplication.instance().quit()


class _Host:
    """The LV2 host bits the plugin and its UI talk to."""

    def __init__(self, instance):
        self.instance = instance
        self._urids = {}
        self._urids_rev = {}
        self._libs = []  # keep resident handles alive
        self._feature_storage = []
        # Feature callbacks (strong references, never collected)
        self._map_cb = _URIDMapFn(self._map)
        self._unmap_cb = _URIDUnmapFn(self._unmap)
        self._log = _Log(handle=None, printf=_LogPrintfFn(self._log_printf),
                         vprintf=_LogVPrintfFn(self._log_vprintf))
        self._map_struct = _URIDMap(handle=None, map=self._map_cb)
        self._unmap_struct = _URIDUnmap(handle=None, unmap=self._unmap_cb)
        self._data_access_cb = _DataAccessFn(self._data_access)
        self._resident_cb = _ResidentFn(self._make_resident)
        self._soresident_cb = _ResidentFn(self._make_soname_resident)
        int_urid = self._map(None, _ATOM_INT.encode())
        values = {
            _PARAMS + "sampleRate": RATE,
            _BUF_SIZE + "minBlockLength": 1,
            _BUF_SIZE + "maxBlockLength": BLOCK,
            _BUF_SIZE + "nominalBlockLength": BLOCK,
            _BUF_SIZE + "sequenceSize": 8192,
        }
        self._option_values = [ctypes.c_int32(v) for v in values.values()]
        self._options = [
            _Option(context=0, subject=0, size=4, type=int_urid,
                    value=ctypes.cast(ctypes.byref(v), ctypes.c_void_p))
            for v in self._option_values
        ] + [_Option()]

    # --- URID map -----------------------------------------------------

    def _map(self, _handle, uri):
        if not uri:
            return 0
        if uri not in self._urids:
            self._urids[uri] = len(self._urids) + 1
            self._urids_rev[self._urids[uri]] = uri
        return self._urids[uri]

    def _unmap(self, _handle, urid):
        return self._urids_rev.get(urid)

    # --- misc callbacks -------------------------------------------------

    def _log_printf(self, _handle, _type, fmt):
        print(f"plugin log: {fmt.decode(errors='replace')}", file=sys.stderr)
        return 0

    def _log_vprintf(self, _handle, _type, fmt, _args):
        print(f"plugin log: {fmt.decode(errors='replace')}", file=sys.stderr)
        return 0

    def _data_access(self, uri):
        return lv2.instance_extension_data(self.instance, uri.decode()) if self.instance else None

    def _make_resident(self, path):
        try:
            handle = ctypes.CDLL(path.decode())
            self._libs.append(handle)
            return handle._handle
        except OSError:
            return None

    def _make_soname_resident(self, soname):
        try:
            handle = ctypes.CDLL(soname.decode())
            self._libs.append(handle)
            return handle._handle
        except OSError:
            return None

    # --- feature arrays ------------------------------------------------

    def _feature_array(self, specs):
        """A NULL-terminated ``LV2_Feature* const*`` for the given specs.

        Every feature struct and the array itself is kept alive on self:
        the plugin and UI hold the raw pointers.
        """
        features = [
            _Feature(uri.encode(), ctypes.cast(data, ctypes.c_void_p)
                     if data is not None else None)
            for uri, data in specs
        ]
        array = (ctypes.POINTER(_Feature) * (len(features) + 1))()
        for i, feature in enumerate(features):
            array[i] = ctypes.pointer(feature)
        self._feature_storage.extend(features + [array])
        return array

    def plugin_features(self):
        return self._feature_array([
            (_URID_MAP_URI, ctypes.byref(self._map_struct)),
            (_URID_UNMAP_URI, ctypes.byref(self._unmap_struct)),
            (_LOG_FEATURE, ctypes.byref(self._log)),
            (_OPTIONS_FEATURE, ctypes.byref(self._options[0])),
        ])

    def ui_features(self, parent_xid=None, resize=None):
        specs = [
            (_URID_MAP_URI, ctypes.byref(self._map_struct)),
            (_URID_UNMAP_URI, ctypes.byref(self._unmap_struct)),
            (_LOG_FEATURE, ctypes.byref(self._log)),
            (_OPTIONS_FEATURE, ctypes.byref(self._options[0])),
            (_DATA_ACCESS, self._data_access_cb),
            (_INSTANCE_ACCESS, lv2.instance_handle(self.instance)),
            (_UI_IDLE, None),
            (_UI_FIXED, None),
            (_UI_NO_RESIZE, None),
            (_UI_RESIDENT, self._resident_cb),
            (_UI_SORESIDENT, self._soresident_cb),
        ]
        if parent_xid is not None:
            specs.append((_UI_PARENT, parent_xid))
        if resize is not None:
            specs.append((_UI_RESIZE, ctypes.byref(resize)))
        return self._feature_array(specs)


def _error(message):
    print(message, file=sys.stderr)
    return 1


def main(argv=None):
    """Run the native UI for one plugin; returns a process exit code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        return _error("usage: native_ui PLUGIN_URI PARAMS_JSON")
    plugin_uri, params_json = argv
    initial = json.loads(params_json)  # {symbol: value}

    # Never starve the desktop: this whole process runs at the lowest
    # scheduling priority
    try:
        os.nice(19)
    except OSError:
        pass

    # Watch the plugin's own stderr: a broken OpenGL framebuffer makes
    # some UIs (LSP) retry full GL renders every idle tick, which melts
    # the machine. The helper aborts on the first warning instead.
    broken = threading.Event()
    orig_stderr = os.dup(2)
    stderr_read, stderr_write = os.pipe()
    os.dup2(stderr_write, 2)
    os.close(stderr_write)

    def _watch_stderr():
        with os.fdopen(stderr_read, "rb") as reader:
            for raw in iter(reader.readline, b""):
                os.write(orig_stderr, raw)
                if b"Framebuffer status" in raw:
                    broken.set()
                    return

    threading.Thread(target=_watch_stderr, daemon=True).start()

    app = QApplication(["pvdm-native-ui"])

    L = lv2.lib()
    world = L.lilv_world_new()
    if not world:
        return _error("lilv_world_new failed")
    try:
        L.lilv_world_load_all(world)
        plugin = lv2.plugin_by_uri(world, plugin_uri)
        if not plugin:
            return _error(f"plugin not found: {plugin_uri}")
        name = lv2._string(L.lilv_plugin_get_name(plugin)) or plugin_uri

        classes = {kind: L.lilv_new_uri(world, f"{_LV2}{uri}".encode())
                   for kind, uri in (("input", "InputPort"), ("control", "ControlPort"),
                                     ("audio", "AudioPort"))}
        ports = []
        index = 0
        while index < 4096:
            port = L.lilv_plugin_get_port_by_index(plugin, index)
            if not port:
                break
            ports.append(lv2._port(L, world, plugin, port, classes, index))
            index += 1

        # Instantiate the plugin (never fed audio; the UI needs a live
        # instance for instance-access and data-access)
        host = _Host(None)
        instance = L.lilv_plugin_instantiate(plugin, float(RATE), host.plugin_features())
        if not instance:
            return _error(f"could not instantiate {plugin_uri}")
        host.instance = instance

        # Connect every port: control inputs to buffers seeded with the
        # current values, audio to silence, and atom ports to valid empty
        # sequences (LSP's UI pumps its atom state/meter channel in idle;
        # an unconnected buffer there segfaults inside the UI)
        buffers = {}
        port_storage = []
        silence = (ctypes.c_float * BLOCK)()
        sequence_urid = host._map(None, _ATOM_SEQUENCE.encode())
        seq_bytes = 64 * 1024
        for port in ports:
            if port["control"] and port["input"]:
                value = ctypes.c_float(initial.get(port["symbol"],
                                                   (port.get("range") or {}).get("default", 0.0)))
                buffers[port["index"]] = value
                port_storage.append(value)
                lv2.instance_connect_port(instance, port["index"],
                                          ctypes.byref(value))
            elif port["control"]:
                value = ctypes.c_float(0.0)
                port_storage.append(value)
                lv2.instance_connect_port(instance, port["index"],
                                          ctypes.byref(value))
            elif port["audio"]:
                lv2.instance_connect_port(instance, port["index"], silence)
            else:
                # An empty LV2_Atom_Sequence: type URID, size 0, capacity
                sequence = (ctypes.c_uint32 * (seq_bytes // 4))()
                sequence[0] = sequence_urid
                sequence[1] = 0
                sequence[2] = seq_bytes - 16
                sequence[3] = 0
                port_storage.append(sequence)
                lv2.instance_connect_port(instance, port["index"], sequence)
        lv2.instance_activate(instance)

        # Find a UI and read its interfaces
        uis = L.lilv_plugin_get_uis(plugin)
        if not uis or not L.lilv_uis_size(uis):
            return _error("this plugin has no UI")
        binary_path = bundle_path = ui_uri = None
        it = L.lilv_uis_begin(uis)
        while it:
            ui = L.lilv_uis_get(uis, it)
            it = L.lilv_uis_next(uis, it)
            uri = lv2._string(L.lilv_ui_get_uri(ui))
            binary = L.lilv_ui_get_binary_uri(ui)
            bundle = L.lilv_ui_get_bundle_uri(ui)
            if not (uri and binary and bundle):
                continue
            binary_path = lv2._string(binary)
            bundle_path = lv2._string(bundle)
            ui_uri = uri
            break
        if not (binary_path and bundle_path):
            return _error("could not resolve the UI binary")

        binary_local = ctypes.cast(L.lilv_file_uri_parse(binary_path.encode(), None),
                                   ctypes.c_char_p).value.decode()
        bundle_local = ctypes.cast(L.lilv_file_uri_parse(bundle_path.encode(), None),
                                   ctypes.c_char_p).value.decode()

        ui_lib = ctypes.CDLL(binary_local)
        ui_lib.lv2ui_descriptor.restype = ctypes.POINTER(_UIDescriptor)
        ui_lib.lv2ui_descriptor.argtypes = [ctypes.c_uint32]
        descriptor = None
        i = 0
        while True:
            desc = ui_lib.lv2ui_descriptor(i)
            if not desc:
                break
            if desc.contents.URI and desc.contents.URI.decode() == ui_uri:
                descriptor = desc.contents
                break
            i += 1
        if descriptor is None:
            return _error(f"no lv2ui_descriptor matched {ui_uri}")
        if not descriptor.extension_data:
            return _error("the UI has no extension_data")

        ext_data = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p)(descriptor.extension_data)
        idle_ptr = ext_data(_UI_IDLE.encode())
        show_ptr = ext_data(_UI_SHOW.encode())
        if not idle_ptr:
            return _error("the UI has no idle interface (cannot host it)")

        # Every control change the user makes is printed as a JSON line
        index_to_symbol = {p["index"]: p["symbol"] for p in ports
                           if p["control"] and p["input"]}

        def write(_controller, port_index, buffer_size, format_, buffer):
            if format_ == 0 and buffer_size >= 4 and port_index in index_to_symbol:
                value = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_float))[0]
                print(json.dumps({"symbol": index_to_symbol[port_index],
                                  "value": value}), flush=True)

        write_cb = _WriteFn(write)

        # X11UIs embed into a parent window; self-showing UIs open their own
        container = None
        resize = None
        parent_xid = None
        x11 = _open_x11()
        x11_display = None
        if show_ptr:
            features = host.ui_features()
        else:
            container = _Container(f"{name} - native UI")
            container.show()
            app.processEvents()
            parent_xid = int(container.winId())
            if not parent_xid:
                return _error("could not create the X11 parent window")
            if x11 is None:
                return _error("libX11 is not available; X11 UIs cannot be hosted")
            _x11_calls(x11)
            x11_display = x11.XOpenDisplay(None)
            if not x11_display:
                return _error("could not open the X display")
            # The UI builds its own X window with this one as parent over a
            # separate connection; make sure the container really exists on
            # the server first or the UI dies with a BadWindow abort
            print(f"[native ui] container window {parent_xid:#x}", file=sys.stderr)
            if not _await_window(x11, x11_display, parent_xid, "container"):
                return _error("the container window did not appear on the X server")

            def _ui_resize(_host_handle, width, height):
                if container and width > 0 and height > 0:
                    container.resize(width, height)
                return 0

            resize = _UIResize(host=None, ui_resize=_ResizeFn(_ui_resize))
            features = host.ui_features(parent_xid=parent_xid, resize=resize)

        instantiate = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.POINTER(_UIDescriptor), ctypes.c_char_p,
            ctypes.c_char_p, _WriteFn, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p)(descriptor.instantiate)
        widget = ctypes.c_void_p()
        # The controller is opaque to the UI (it hands it back to the write
        # callback); some UIs like LSP's refuse a NULL one
        controller = ctypes.create_string_buffer(b"pvdm-controller")
        ui_handle = instantiate(descriptor, plugin_uri.encode(), bundle_local.encode(),
                                write_cb, ctypes.cast(controller, ctypes.c_void_p),
                                ctypes.byref(widget), ctypes.cast(features, ctypes.c_void_p))
        if not ui_handle:
            return _error("UI instantiation failed")

        # An X11UI returns its own window id in the widget out-parameter.
        # Embed it with a raw X11 reparent (the suil approach); Qt's window
        # container disturbed LSP's GL pipeline in earlier tests
        if container is not None and widget.value:
            widget_xid = int(widget.value)
            print(f"[native ui] plugin window {widget_xid:#x}", file=sys.stderr)
            if not _await_window(x11, x11_display, widget_xid, "plugin"):
                return _error("the plugin's window never appeared on the X server")
            if _embed_window(x11, x11_display, widget_xid, parent_xid):
                print(f"[native ui] embedded the plugin window {widget_xid:#x} "
                      f"into the container", file=sys.stderr)
            else:
                print("[native ui] embedding the plugin window failed (X error)",
                      file=sys.stderr)

        port_event = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_uint32, ctypes.c_void_p)(descriptor.port_event)
        # Seed the UI with the current values
        for port in ports:
            if port["control"] and port["input"] and port["symbol"] in buffers:
                port_event(ui_handle, port["index"], 4, 0,
                           ctypes.cast(ctypes.byref(buffers[port["index"]]),
                                       ctypes.c_void_p))

        # The interface pointers are structs holding the function pointer
        idle = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(
            ctypes.cast(idle_ptr, ctypes.POINTER(_IdleInterface)).contents.idle)
        if show_ptr:
            show = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(
                ctypes.cast(show_ptr, ctypes.POINTER(_ShowInterface)).contents.show)
            if show(ui_handle) != 0:
                return _error("the UI window could not be shown")

        # Pump the idle interface; stop when it reports completion, the
        # container window closes, or the plugin's rendering breaks
        timer = QTimer()
        timer.setInterval(33)  # ~30 Hz, the minimum the idle spec suggests
        finished = []
        aborted = []

        def pump():
            if broken.is_set():
                os.write(orig_stderr,
                          b"[ABORT] The plugin's OpenGL rendering failed; "
                          b"the native UI was closed to protect the system.\n")
                aborted.append(True)
                app.quit()
                return
            if idle(ui_handle) != 0:
                finished.append(True)
                app.quit()

        timer.timeout.connect(pump)
        timer.start()
        app.exec()

        # Teardown
        timer.stop()
        cleanup = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(descriptor.cleanup)
        cleanup(ui_handle)
        lv2.instance_deactivate(instance)
        L.lilv_instance_free(instance)
        return 1 if aborted else 0
    finally:
        L.lilv_world_free(world)


if __name__ == "__main__":
    sys.exit(main())
