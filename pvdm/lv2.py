"""Minimal liblilv bindings (via ctypes) for LV2 plugin discovery.

EasyEffects uses liblilv the same way (see its lv2_wrapper.cpp): the
library parses every installed LV2 bundle and exposes plugins with their
ports, parameter ranges and UIs. We bind just enough of its C API for
the filter chain catalog and the native UI host.

The enumeration runs isolated in a subprocess (see filters.py): the
bundles are still untrusted files, and a parse must not be able to take
the application down.
"""

import ctypes

#: The library soname; the standard package name is "lilv".
LIB_NAME = "liblilv-0.so"

_LV2 = "http://lv2plug.in/ns/lv2core#"
_LV2_UI = "http://lv2plug.in/ns/extensions/ui#"

_lib = None


def lib():
    """The loaded liblilv, with prototypes set. Raises OSError if missing."""
    global _lib
    if _lib is None:
        l = ctypes.CDLL(LIB_NAME)
        l.lilv_world_new.restype = ctypes.c_void_p
        l.lilv_world_load_all.argtypes = [ctypes.c_void_p]
        l.lilv_world_free.argtypes = [ctypes.c_void_p]
        l.lilv_world_get_all_plugins.restype = ctypes.c_void_p
        l.lilv_world_get_all_plugins.argtypes = [ctypes.c_void_p]
        l.lilv_plugins_begin.restype = ctypes.c_void_p
        l.lilv_plugins_begin.argtypes = [ctypes.c_void_p]
        l.lilv_plugins_get.restype = ctypes.c_void_p
        l.lilv_plugins_get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_plugins_next.restype = ctypes.c_void_p
        l.lilv_plugins_next.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_plugins_size.restype = ctypes.c_size_t
        l.lilv_plugins_size.argtypes = [ctypes.c_void_p]
        l.lilv_new_uri.restype = ctypes.c_void_p
        l.lilv_new_uri.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        l.lilv_node_as_string.restype = ctypes.c_char_p
        l.lilv_node_as_string.argtypes = [ctypes.c_void_p]
        l.lilv_node_as_float.restype = ctypes.c_float
        l.lilv_node_as_float.argtypes = [ctypes.c_void_p]
        l.lilv_plugin_get_uri.restype = ctypes.c_void_p
        l.lilv_plugin_get_uri.argtypes = [ctypes.c_void_p]
        l.lilv_plugin_get_name.restype = ctypes.c_void_p
        l.lilv_plugin_get_name.argtypes = [ctypes.c_void_p]
        l.lilv_plugin_get_port_by_index.restype = ctypes.c_void_p
        l.lilv_plugin_get_port_by_index.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        l.lilv_port_get_symbol.restype = ctypes.c_void_p
        l.lilv_port_get_symbol.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_port_get_name.restype = ctypes.c_void_p
        l.lilv_port_get_name.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_port_is_a.restype = ctypes.c_int
        l.lilv_port_is_a.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        # The range nodes are not freed: the catalog is built once per
        # process and freeing ownership is ambiguous across lilv versions
        l.lilv_port_get_range.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        l.lilv_plugin_get_uis.restype = ctypes.c_void_p
        l.lilv_plugin_get_uis.argtypes = [ctypes.c_void_p]
        l.lilv_uis_size.restype = ctypes.c_size_t
        l.lilv_uis_size.argtypes = [ctypes.c_void_p]
        # Plugin instantiation and UI lookup (used by the native UI host)
        l.lilv_plugin_instantiate.restype = ctypes.c_void_p
        l.lilv_plugin_instantiate.argtypes = [ctypes.c_void_p, ctypes.c_double,
                                               ctypes.c_void_p]
        # All LilvInstance methods except lilv_instance_free are macros in
        # lilv.h; the instance_* helpers below dispatch through the
        # LV2_Descriptor like the macros do
        l.lilv_instance_free.argtypes = [ctypes.c_void_p]
        l.lilv_uis_begin.restype = ctypes.c_void_p
        l.lilv_uis_begin.argtypes = [ctypes.c_void_p]
        l.lilv_uis_get.restype = ctypes.c_void_p
        l.lilv_uis_get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_uis_next.restype = ctypes.c_void_p
        l.lilv_uis_next.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        l.lilv_ui_get_uri.restype = ctypes.c_void_p
        l.lilv_ui_get_uri.argtypes = [ctypes.c_void_p]
        l.lilv_ui_get_binary_uri.restype = ctypes.c_void_p
        l.lilv_ui_get_binary_uri.argtypes = [ctypes.c_void_p]
        l.lilv_ui_get_bundle_uri.restype = ctypes.c_void_p
        l.lilv_ui_get_bundle_uri.argtypes = [ctypes.c_void_p]
        l.lilv_file_uri_parse.restype = ctypes.c_void_p
        l.lilv_file_uri_parse.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_char_p)]
        l.lilv_free.argtypes = [ctypes.c_void_p]
        _lib = l
    return _lib


def plugin_by_uri(world, uri):
    """The LilvPlugin* with ``uri``, or None."""
    L = lib()
    plugins = L.lilv_world_get_all_plugins(world)
    it = L.lilv_plugins_begin(plugins)
    while it:
        plugin = L.lilv_plugins_get(plugins, it)
        it = L.lilv_plugins_next(plugins, it)
        if plugin and _string(L.lilv_plugin_get_uri(plugin)) == uri:
            return plugin
    return None


def instance_handle(instance):
    """The plugin instance's LV2_Handle (lilv_instance_get_handle is a
    macro; the handle is the second field of the public struct)."""
    if not instance:
        return None
    return ctypes.cast(instance, ctypes.POINTER(ctypes.c_void_p))[1]


def _descriptor_slot(instance, index):
    """A function pointer from the instance's LV2_Descriptor."""
    descriptor = ctypes.cast(instance, ctypes.POINTER(ctypes.c_void_p))[0]
    if not descriptor:
        return None
    return ctypes.cast(descriptor, ctypes.POINTER(ctypes.c_void_p))[index]


def instance_connect_port(instance, port, data):
    """lilv_instance_connect_port (a macro) via the descriptor."""
    fn = _descriptor_slot(instance, 2)
    if fn:
        ctypes.cast(fn, ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint,
                                         ctypes.c_void_p))(instance_handle(instance), port, data)


def instance_activate(instance):
    """lilv_instance_activate (a macro) via the descriptor."""
    fn = _descriptor_slot(instance, 3)
    if fn:
        ctypes.cast(fn, ctypes.CFUNCTYPE(None, ctypes.c_void_p))(instance_handle(instance))


def instance_deactivate(instance):
    """lilv_instance_deactivate (a macro) via the descriptor."""
    fn = _descriptor_slot(instance, 4)
    if fn:
        ctypes.cast(fn, ctypes.CFUNCTYPE(None, ctypes.c_void_p))(instance_handle(instance))


def instance_extension_data(instance, uri):
    """The plugin instance's extension data for ``uri``, or None.

    lilv exposes the instance's LV2_Descriptor as the first field of the
    public LilvInstance struct (its own macros rely on that layout); the
    descriptor's ``extension_data`` is its eighth field.
    """
    slots = ctypes.cast(instance, ctypes.POINTER(ctypes.c_void_p))
    if not slots[0]:
        return None
    fn = _descriptor_slot(instance, 7)
    if not fn:
        return None
    return ctypes.cast(fn, ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p))(uri.encode())


def _string(node):
    """A lilv node as a str, or None."""
    if not node:
        return None
    raw = lib().lilv_node_as_string(node)
    return raw.decode() if raw else None


def _float(node):
    """A lilv node as a float, or None."""
    if not node:
        return None
    return float(lib().lilv_node_as_float(node))


def _node_float(node):
    if not node:
        return None
    try:
        return float(_string(node))
    except (TypeError, ValueError):
        return None


def _port(L, world, plugin, port, classes, index=None):
    """One port's metadata dict."""
    symbol = _string(L.lilv_port_get_symbol(plugin, port))
    name_node = L.lilv_port_get_name(plugin, port)
    name = _string(name_node) or symbol
    entry = {"index": index}

    entry.update({
        "symbol": symbol,
        "name": name,
        "input": bool(L.lilv_port_is_a(plugin, port, classes["input"])),
        "control": bool(L.lilv_port_is_a(plugin, port, classes["control"])),
        "audio": bool(L.lilv_port_is_a(plugin, port, classes["audio"])),
    })
    if entry["control"]:
        default = ctypes.c_void_p()
        minimum = ctypes.c_void_p()
        maximum = ctypes.c_void_p()
        L.lilv_port_get_range(plugin, port,
                              ctypes.byref(default), ctypes.byref(minimum),
                              ctypes.byref(maximum))
        spec = {}
        value = _float(default) if default else _node_float(default)
        if value is not None:
            spec["default"] = value
        value = _float(minimum) if minimum else _node_float(minimum)
        if value is not None:
            spec["min"] = value
        value = _float(maximum) if maximum else _node_float(maximum)
        if value is not None:
            spec["max"] = value
        entry["range"] = spec
    return entry


def _plugin(L, world, plugin, classes):
    """One plugin's metadata dict."""
    uri = _string(L.lilv_plugin_get_uri(plugin))
    if not uri:
        return None
    name = _string(L.lilv_plugin_get_name(plugin)) or uri

    ports = []
    index = 0
    while index < 4096:
        port = L.lilv_plugin_get_port_by_index(plugin, index)
        if not port:
            break
        ports.append(_port(L, world, plugin, port, classes, index))
        index += 1

    uis = L.lilv_plugin_get_uis(plugin)
    has_ui = bool(uis and L.lilv_uis_size(uis) > 0)

    return {
        "uri": uri,
        "name": name,
        "has_ui": has_ui,
        "ports": ports,
    }


def catalog():
    """Every installed LV2 plugin with its port metadata and UI presence."""
    L = lib()
    world = L.lilv_world_new()
    if not world:
        return []
    classes = {kind: L.lilv_new_uri(world, f"{_LV2}{uri}".encode())
               for kind, uri in (("input", "InputPort"), ("control", "ControlPort"),
                                 ("audio", "AudioPort"))}
    try:
        L.lilv_world_load_all(world)
        plugins = L.lilv_world_get_all_plugins(world)
        it = L.lilv_plugins_begin(plugins)
        out = []
        while it:
            plugin = L.lilv_plugins_get(plugins, it)
            it = L.lilv_plugins_next(plugins, it)
            if not plugin:
                continue
            entry = _plugin(L, world, plugin, classes)
            if entry:
                out.append(entry)
        return out
    finally:
        L.lilv_world_free(world)
