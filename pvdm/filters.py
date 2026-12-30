"""Catalog of module-filter-chain plugins for per-device filter chains.

Filter chain nodes come from three plugin sources, all covered here:

- ``builtin``: filters compiled into PipeWire itself (biquads, volume,
  delay, convolver), with prewritten parameter specifications.
- ``ladspa``: LADSPA plugins, discovered by scanning the plugin
  directories; every parameter editor is generated from the plugin's own
  control-port metadata (names, ranges, defaults, hints) via ctypes.
- ``lv2``: LV2 plugins, discovered through the ``lv2ls``/``lv2info``
  tools from lilv-utils when those are installed; parameters are fetched
  lazily when a plugin is selected.

Catalog entries are plain dicts safe to embed in devices.json:

    {"kind": "builtin" | "ladspa" | "lv2" | "custom",
     "label": ..., "plugin": ..., "name": ...,
     "params": [{"name": ..., "default": ..., "min": ..., "max": ...,
                 "toggle"|"integer"|"log"|"file": True, ...}],
     "in_port": ..., "out_port": ...}
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import lv2
from .logging_utils import print_formatted

# --- LADSPA header constants (ladspa.h) ---
_LADSPA_PORT_INPUT = 0x1
_LADSPA_PORT_CONTROL = 0x2

_HINT_BOUNDED_BELOW = 0x1
_HINT_BOUNDED_ABOVE = 0x2
_HINT_DEFAULT_MASK = 0x7C00
_HINT_DEFAULT_MINIMUM = 0x400
_HINT_DEFAULT_LOW = 0x800
_HINT_DEFAULT_MIDDLE = 0xC00
_HINT_DEFAULT_HIGH = 0x1000
_HINT_DEFAULT_MAXIMUM = 0x1400
_HINT_DEFAULT_0 = 0x2000
_HINT_DEFAULT_1 = 0x2400
_HINT_DEFAULT_100 = 0x2800
_HINT_DEFAULT_440 = 0x2C00
_HINT_TOGGLE = 0x40
_HINT_INTEGER = 0x80
_HINT_LOGARITHMIC = 0x100


class _RangeHint(ctypes.Structure):
    _fields_ = [
        ("HintDescriptor", ctypes.c_ulong),
        ("LowerBound", ctypes.c_float),
        ("UpperBound", ctypes.c_float),
    ]


class _LadspaDescriptor(ctypes.Structure):
    _fields_ = [
        ("UniqueID", ctypes.c_ulong),
        ("Label", ctypes.c_char_p),
        ("Name", ctypes.c_char_p),
        ("Maker", ctypes.c_char_p),
        ("Copyright", ctypes.c_char_p),
        ("PortCount", ctypes.c_ulong),
        ("PortDescriptors", ctypes.POINTER(ctypes.c_ulong)),
        ("PortNames", ctypes.POINTER(ctypes.c_char_p)),
        ("PortRangeHints", ctypes.POINTER(_RangeHint)),
        ("ImplementationData", ctypes.c_void_p),
        # the remaining fields are function pointers, unused here
        ("Instantiate", ctypes.c_void_p),
        ("Cleanup", ctypes.c_void_p),
        ("Activate", ctypes.c_void_p),
        ("Deactivate", ctypes.c_void_p),
        ("Run", ctypes.c_void_p),
        ("RunAdding", ctypes.c_void_p),
        ("SetRunAddingGain", ctypes.c_void_p),
    ]


#: Prewritten parameter specs for the builtin filters (prewritten UI).
_BUILTIN_PARAMS = {
    "Freq": {"default": 1000.0, "min": 10.0, "max": 192000.0, "step": 1.0, "log": True},
    "Q": {"default": 1.0, "min": 0.01, "max": 10.0, "step": 0.01},
    "Gain": {"default": 0.0, "min": -60.0, "max": 60.0, "step": 0.1},
}


def _builtin_catalog():
    """Catalog entries for the builtin filter-chain filters."""
    entries = []
    for label in ("bq_lowpass", "bq_highpass", "bq_bandpass", "bq_notch",
                  "bq_allpass", "bq_lowshelf", "bq_highshelf", "bq_peaking"):
        entries.append({
            "kind": "builtin",
            "label": label,
            "name": label.replace("_", " "),
            "params": [dict(_BUILTIN_PARAMS[p], name=p) for p in ("Freq", "Q", "Gain")],
            "in_port": "In",
            "out_port": "Out",
        })
    entries.append({
        "kind": "builtin", "label": "volume", "name": "volume",
        "params": [{"name": "Volume", "default": 1.0, "min": 0.0,
                    "max": 10.0, "step": 0.01}],
        "in_port": "In", "out_port": "Out",
    })
    entries.append({
        "kind": "builtin", "label": "delay", "name": "delay",
        "params": [{"name": "Delay", "default": 0.0, "min": 0.0,
                    "max": 5.0, "step": 0.001},
                   {"name": "Max Delay", "default": 1.0, "min": 0.1,
                    "max": 10.0, "step": 0.1}],
        "in_port": "In", "out_port": "Out",
    })
    entries.append({
        "kind": "builtin", "label": "convolver", "name": "convolver",
        "params": [{"name": "Filename", "default": "", "file": True},
                   {"name": "Channel", "default": 0, "min": 0,
                    "max": 64, "integer": True},
                   {"name": "Gain", "default": 0.0, "min": -60.0,
                    "max": 60.0, "step": 0.1}],
        "in_port": "In", "out_port": "Out",
    })
    return entries


def _ladspa_dirs():
    """The LADSPA plugin directories to scan."""
    path = os.environ.get("LADSPA_PATH",
                          "/usr/lib/ladspa:/usr/lib64/ladspa:/usr/local/lib/ladspa")
    dirs = [Path(d).expanduser() for d in path.split(":")]
    dirs.append(Path.home() / ".ladspa")
    seen = set()
    unique = []
    for d in dirs:
        # Resolve symlinks: e.g. /usr/lib64/ladspa -> /usr/lib/ladspa
        real = Path(d).resolve()
        if real not in seen:
            seen.add(real)
            unique.append(d)
    return unique


def _ladspa_default(hint, bounded_below, bounded_above, lower, upper):
    """A parameter's default value from the LADSPA hint descriptor."""
    default_hint = hint & _HINT_DEFAULT_MASK
    both = bounded_below and bounded_above
    span = (upper - lower) if both else 0.0
    if default_hint == _HINT_DEFAULT_MINIMUM:
        return lower if bounded_below else 0.0
    if default_hint == _HINT_DEFAULT_LOW:
        return lower + span * 0.25 if both else lower
    if default_hint == _HINT_DEFAULT_MIDDLE:
        return lower + span * 0.5 if both else lower
    if default_hint == _HINT_DEFAULT_HIGH:
        return lower + span * 0.75 if both else upper
    if default_hint == _HINT_DEFAULT_MAXIMUM:
        return upper if bounded_above else 1.0
    if default_hint == _HINT_DEFAULT_0:
        return 0.0
    if default_hint == _HINT_DEFAULT_1:
        return 1.0
    if default_hint == _HINT_DEFAULT_100:
        return 100.0
    if default_hint == _HINT_DEFAULT_440:
        return 440.0
    return 0.0  # no hint: LADSPA convention for input control ports


def _ladspa_param_spec(hint_struct):
    """A parameter spec dict from a LADSPA port range hint."""
    hint = hint_struct.HintDescriptor
    bounded_below = bool(hint & _HINT_BOUNDED_BELOW)
    bounded_above = bool(hint & _HINT_BOUNDED_ABOVE)
    spec = {"default": _ladspa_default(hint, bounded_below, bounded_above,
                                       hint_struct.LowerBound, hint_struct.UpperBound)}
    if bounded_below:
        spec["min"] = hint_struct.LowerBound
    if bounded_above:
        spec["max"] = hint_struct.UpperBound
    if hint & _HINT_TOGGLE:
        spec["toggle"] = True
    if hint & _HINT_INTEGER:
        spec["integer"] = True
    if hint & _HINT_LOGARITHMIC:
        spec["log"] = True
    return spec


def _plausible_pointer(value):
    """Whether ``value`` (a c_void_p read) looks like a live pointer."""
    return isinstance(value, int) and 0x1000 <= value <= 0x7FFFFFFFFFFF


def _scan_ladspa_file(path):
    """Catalog entries for every descriptor in a LADSPA plugin file.

    This runs isolated in a subprocess (see :func:`_scan_ladspa_isolated):
    plugin libraries are untrusted binaries, and some build against
    nonstandard variants of the LADSPA header (LSP, for one, puts a small
    integer where the spec has the ``Name`` pointer), so nothing here may
    be trusted to keep the caller alive.
    """
    path = Path(path)
    lib = ctypes.CDLL(str(path))
    lib.ladspa_descriptor.restype = ctypes.POINTER(_LadspaDescriptor)
    lib.ladspa_descriptor.argtypes = [ctypes.c_ulong]

    # A standard descriptor's third field (Name) is a string pointer;
    # nonstandard layouts put something else there. Reading it can only
    # take down this isolated scan.
    probe = lib.ladspa_descriptor(0)
    if not probe:
        return []
    if not _plausible_pointer(ctypes.cast(probe, ctypes.POINTER(ctypes.c_void_p))[2]):
        print_formatted(
            f"Skipping LADSPA plugin {path.name}: nonstandard descriptor layout.",
            "warning")
        return []

    entries = []
    index = 0
    while index < 256:
        desc = lib.ladspa_descriptor(index)
        if not desc:
            break
        descriptor = desc.contents
        if (descriptor.PortCount > 4096 or not descriptor.PortNames
                or not descriptor.PortDescriptors or not descriptor.PortRangeHints):
            break
        label = descriptor.Label.decode() if descriptor.Label else f"{path.stem}-{index}"
        name = descriptor.Name.decode() if descriptor.Name else label

        params = []
        audio_in = []
        audio_out = []
        for port in range(min(descriptor.PortCount, 512)):
            port_name = descriptor.PortNames[port]
            if not port_name:
                continue
            port_name = port_name.decode()
            port_desc = descriptor.PortDescriptors[port]
            is_input = bool(port_desc & _LADSPA_PORT_INPUT)
            is_control = bool(port_desc & _LADSPA_PORT_CONTROL)
            if is_input and is_control:
                spec = _ladspa_param_spec(descriptor.PortRangeHints[port])
                spec["name"] = port_name
                params.append(spec)
            elif not is_control:
                (audio_in if is_input else audio_out).append(port_name)

        entries.append({
            "kind": "ladspa",
            "plugin": path.name,
            "label": label,
            "name": f"{name} ({path.stem})",
            "params": params,
            "in_port": audio_in[0] if audio_in else None,
            "out_port": audio_out[0] if audio_out else None,
            "audio_in": audio_in,
            "audio_out": audio_out,
        })
        index += 1
    return entries


def _scan_ladspa_isolated(path):
    """Scan one LADSPA file in a subprocess, or skip it when it dies."""
    package_parent = str(Path(__file__).resolve().parent.parent)
    # The scan's own log output (and anything a plugin library prints on
    # load) is sunk, so the child's stdout stays pure JSON; diagnostics go
    # to stderr and are forwarded by the parent.
    code = (
        "import io, json, sys\n"
        f"sys.path.insert(0, {package_parent!r})\n"
        "_real, sys.stdout = sys.stdout, io.StringIO()\n"
        "from pvdm.filters import _scan_ladspa_file\n"
        "_entries = _scan_ladspa_file(sys.argv[1])\n"
        "sys.stderr.write(sys.stdout.getvalue())\n"
        "sys.stdout = _real\n"
        "print(json.dumps(_entries))\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", code, str(path)],
            capture_output=True, text=True, timeout=60,
        )
    except Exception as e:
        print_formatted(f"Could not scan LADSPA plugin {path.name}: {e}", "warning")
        return []
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode != 0:
        print_formatted(
            f"Skipping LADSPA plugin {path.name}: the scan died "
            "(return code %d)." % result.returncode, "warning")
        return []
    try:
        return json.loads(result.stdout)
    except ValueError:
        print_formatted(f"Skipping LADSPA plugin {path.name}: unreadable scan output.", "warning")
        return []
    return []


_ladspa_cache = None


def ladspa_catalog():
    """Catalog entries for every discoverable LADSPA plugin."""
    global _ladspa_cache
    if _ladspa_cache is not None:
        return _ladspa_cache
    entries = []
    for directory in _ladspa_dirs():
        if not directory.is_dir():
            continue
        for so in sorted(directory.glob("*.so")):
            entries.extend(_scan_ladspa_isolated(so))
    _ladspa_cache = entries
    return entries


def lv2_available():
    """Whether LV2 plugin discovery is possible (needs liblilv)."""
    try:
        lv2.lib()
        return True
    except OSError:
        return False


def _scan_lv2_isolated():
    """Enumerate every installed LV2 plugin in a subprocess, like the LADSPA
    scan: the bundles are untrusted files, so the enumeration must not be
    able to take the application down."""
    if not lv2_available():
        return []
    package_parent = str(Path(__file__).resolve().parent.parent)
    code = (
        "import io, json, sys\n"
        f"sys.path.insert(0, {package_parent!r})\n"
        "_real, sys.stdout = sys.stdout, io.StringIO()\n"
        "from pvdm.lv2 import catalog\n"
        "_plugins = catalog()\n"
        "sys.stderr.write(sys.stdout.getvalue())\n"
        "sys.stdout = _real\n"
        "print(json.dumps(_plugins))\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, timeout=120,
        )
    except Exception as e:
        print_formatted(f"Could not enumerate the LV2 plugins: {e}", "warning")
        return []
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode != 0:
        print_formatted(
            f"Skipping the LV2 plugins: the enumeration died "
            "(return code %d)." % result.returncode, "warning")
        return []
    try:
        plugins = json.loads(result.stdout)
    except ValueError:
        print_formatted("Skipping the LV2 plugins: unreadable enumeration output.", "warning")
        return []

    entries = []
    for plugin in plugins:
        params = []
        for port in plugin.get("ports", []):
            if not (port.get("control") and port.get("input")):
                continue
            spec = dict(port.get("range") or {})
            spec["name"] = port.get("name")
            spec["symbol"] = port.get("symbol")
            params.append(spec)
        # spa addresses LV2 ports by their *symbol*, not their display
        # name, so the channel lists the generator links with are symbols
        audio_in = [p.get("symbol") for p in plugin.get("ports", [])
                    if p.get("audio") and p.get("input")]
        audio_out = [p.get("symbol") for p in plugin.get("ports", [])
                     if p.get("audio") and not p.get("input")]
        entries.append({
            "kind": "lv2",
            "plugin": plugin["uri"],
            "label": "",
            "name": (plugin.get("name") or plugin["uri"])
                    + (" [UI]" if plugin.get("has_ui") else ""),
            "params": params,
            "in_port": audio_in[0] if audio_in else None,
            "out_port": audio_out[0] if audio_out else None,
            "audio_in": audio_in,
            "audio_out": audio_out,
            "has_ui": plugin.get("has_ui", False),
        })
    return entries


_lv2_cache = None


def lv2_catalog():
    """Catalog entries for every installed LV2 plugin."""
    global _lv2_cache
    if _lv2_cache is None:
        _lv2_cache = _scan_lv2_isolated()
    return _lv2_cache


_CUSTOM_ENTRY = {
    "kind": "custom",
    "name": "Custom node (raw JSON)",
}

_catalog_cache = None


def catalog():
    """Every catalog entry, grouped by kind."""
    global _catalog_cache
    if _catalog_cache is None:
        _catalog_cache = _builtin_catalog() + ladspa_catalog() + lv2_catalog() + [_CUSTOM_ENTRY]
    return _catalog_cache


def entry_group(entry):
    """The human-readable group heading for a catalog entry."""
    return {
        "builtin": "Builtin",
        "ladspa": "LADSPA",
        "lv2": "LV2",
        "custom": "Advanced",
    }.get(entry.get("kind"), "Other")


def spec_for(node):
    """The catalog entry for a saved chain ``node``, or None.

    LV2 parameter specs are fetched lazily; nodes carry their own resolved
    parameters, so a missing catalog entry only means defaults cannot be
    re-populated for editing.
    """
    kind = node.get("kind")
    if kind == "custom":
        return None
    for entry in catalog():
        if entry.get("kind") != kind:
            continue
        if kind == "builtin" and entry.get("label") == node.get("label"):
            return entry
        if kind in ("ladspa", "lv2") and entry.get("plugin") == node.get("plugin") \
                and (kind == "lv2" or entry.get("label") == node.get("label")):
            return entry
    return None


def node_from_entry(entry):
    """A fresh chain node (with default parameters) from a catalog entry."""
    params = {}
    for spec in entry.get("params", []):
        params[spec["name"]] = spec.get("default", 0.0)
    node = {
        "kind": entry["kind"],
        "label": entry.get("label", ""),
        "name": entry.get("name", ""),
        "plugin": entry.get("plugin", ""),
        "has_ui": entry.get("has_ui", False),
        "params": params,
        "in_port": entry.get("in_port"),
        "out_port": entry.get("out_port"),
        "audio_in": list(entry.get("audio_in") or []),
        "audio_out": list(entry.get("audio_out") or []),
    }
    if entry["kind"] == "custom":
        # A template the user edits as raw JSON
        node = {
            "kind": "custom",
            "type": "builtin",
            "label": "bq_peaking",
            "plugin": "",
            "params": {"Freq": 1000.0, "Q": 1.0, "Gain": 0.0},
            "in_port": "In",
            "out_port": "Out",
        }
    return node


def node_summary(node):
    """A short human-readable summary of a chain node, for list items."""
    label = (node.get("label") or node.get("name") or node.get("plugin")
             or node.get("type") or "node")
    parts = []
    for key, value in (node.get("params") or {}).items():
        text = f"{value:g}" if isinstance(value, (int, float)) else str(value)
        parts.append(f"{key}={text}")
    summary = ", ".join(parts)
    return f"{label} ({summary})" if summary else label


def node_valid(node):
    """Whether ``node`` renders to a usable filter-chain node."""
    if not isinstance(node, dict):
        return False
    if not node.get("type") and not node.get("kind"):
        return False
    try:
        json.dumps(node)
    except (TypeError, ValueError):
        return False
    return True
