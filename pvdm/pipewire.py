"""Management of the PipeWire integration for virtual devices.

Two mechanisms are supported, selected per device with ``load_method``:

``service`` (default)
    The modules are hosted by a long-lived systemd user service
    (``pvdm-device@*.service``) that loads them with pw-cli as a client of
    the PipeWire graph. Loading and unloading only start/stop that service,
    so the PipeWire core never restarts and clients (players etc.) are
    unaffected. Enabled instances bring the sinks back at boot.

``config``
    The modules are declared in a drop-in file under
    ``~/.config/pipewire/pipewire.conf.d/``. Loading and unloading write or
    remove the file and restart the PipeWire services. The modules are owned
    by the PipeWire core itself; this requires elevated privileges when the
    config directory is root-owned.

"""

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import filters
from .logging_utils import print_formatted

#: Directory holding PipeWire configuration drop-ins (``config`` backend).
CONF_DIR = Path.home() / ".config" / "pipewire" / "pipewire.conf.d"

#: Directory holding the per-device module declarations (``service`` backend).
STATE_DIR = Path.home() / ".local" / "state" / "pvdm" / "devices"

#: Path of the systemd user template unit hosting the modules.
UNIT_PATH = Path.home() / ".config" / "systemd" / "user" / "pvdm-device@.service"

#: Path of the host script the template unit runs.
HOST_SCRIPT = Path.home() / ".local" / "state" / "pvdm" / "host.sh"

#: Prefix for drop-in files managed by this application.
FILE_PREFIX = "60-pvdm-"

#: Directory holding WirePlumber configuration drop-ins.
WP_CONF_DIR = Path.home() / ".config" / "wireplumber" / "wireplumber.conf.d"

#: Prefix for the generated WirePlumber sample-rate overrides. The number
#: sorts them after the user's own rules, so an ``audio.rate`` set here
#: overrides one set there.
WP_FILE_PREFIX = "60-pvdm-"

# Argument keys that this module builds itself; passing them again via
# extra_args would silently override or duplicate them.
RESERVED_KEYS = (
    "combine.mode",
    "node.name",
    "node.description",
    "combine.latency-compensate",
    "stream.rules",
    "stream.props",
    "combine.props",
    "filter.graph",
    "capture.props",
    "playback.props",
)

UNIT_TEMPLATE = """\
[Unit]
Description=PipeWire Virtual Device: %i
After=pipewire.service pipewire-pulse.service wireplumber.service
Wants=pipewire.service

[Service]
Type=simple
ExecStart=/bin/sh "%h/.local/state/pvdm/host.sh" "%h/.local/state/pvdm/devices/%i"
Restart=always
RestartSec=2

[Install]
WantedBy=default.target
"""

HOST_SCRIPT_TEMPLATE = """\
#!/bin/sh
# PipeWire Virtual Device Manager device host.
# Watches the device's state files and the active output every second:
#
#   .sink    the combine sink's name (the routing reference)
#   .wpconf  the WirePlumber rule pinning the slaves to their common
#            sample rate while the combine is the active output
#   .modules the module declarations to host (the service load method)
#
# Toggling the rule restarts WirePlumber so its nodes are re-created
# with the new audio.rate. Runs until stopped; systemd restarts it if
# it dies.
BASE="$1"
HOST=""
CONF_DIR="$HOME/.config/wireplumber/wireplumber.conf.d"
RULE="$CONF_DIR/60-pvdm-$(basename "$BASE").conf"

# Release any sample rate forced by an older host version
pw-metadata -n settings 0 clock.force-rate 0 >/dev/null 2>&1

while :; do
    # --- sample rate rule ---
    # Enabled only while the combine sink is the active output.
    ACTIVE="$(pactl get-default-sink 2>/dev/null)"
    [ "$ACTIVE" = "@DEFAULT_SINK@" ] && ACTIVE=""  # unset during a restart
    WANT=0
    if [ -s "$BASE.sink" ] && [ -s "$BASE.wpconf" ] && [ "$ACTIVE" = "$(cat "$BASE.sink")" ]; then
        WANT=1
    fi

    CHANGED=0
    if [ "$WANT" = 1 ]; then
        if [ ! -f "$RULE" ] || ! cmp -s "$BASE.wpconf" "$RULE"; then
            mkdir -p "$CONF_DIR"
            cp "$BASE.wpconf" "$RULE"
            CHANGED=1
        fi
    elif [ -f "$RULE" ]; then
        rm -f "$RULE"
        CHANGED=1
    fi
    if [ "$CHANGED" = 1 ]; then
        systemctl --user restart wireplumber
        sleep 1
        # WirePlumber's own default-sink restore runs during startup and
        # can pick an older choice; the user's routing wins
        if [ -n "$ACTIVE" ]; then
            i=0
            while [ "$i" -lt 5 ]; do
                pactl set-default-sink "$ACTIVE" >/dev/null 2>&1
                [ "$(pactl get-default-sink 2>/dev/null)" = "$ACTIVE" ] && break
                sleep 1
                i=$((i+1))
            done
        fi
    fi

    # --- module hosting ---
    if [ -s "$BASE.modules" ]; then
        if [ -z "$HOST" ] || ! kill -0 "$HOST" 2>/dev/null; then
            { cat "$BASE.modules"; while sleep 5; do echo; done; } | pw-cli 2>/dev/null &
            HOST="$!"
        fi
    elif [ -n "$HOST" ] && kill -0 "$HOST" 2>/dev/null; then
        kill "$HOST" 2>/dev/null
        HOST=""
    fi

    sleep 1
done
"""


def load_method(info):
    """The mechanism used to load/unload ``info``: ``service`` or ``config``."""
    return info.get("load_method") or "service"


def _json_string(value):
    """Render ``value`` as a quoted spa JSON string."""
    return json.dumps(str(value))


def _spa_obj(*pairs):
    """A one-line spa JSON object from ``(key, raw value)`` pairs."""
    return "{ " + " ".join(f"{k} = {v}" for k, v in pairs) + " }"


def _extra_arg_pairs(info):
    """Validated extra module arguments from ``info`` as ``(key, value)`` pairs."""
    pairs = []
    for line in (info.get("extra_args") or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            print_formatted(f"Ignoring extra argument without '=': {line}", "warning")
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key in RESERVED_KEYS:
            print_formatted(f"Ignoring reserved extra argument: {line}", "warning")
            continue
        pairs.append((key, value.strip()))
    return pairs


def device_id(sink_name):
    """A stable, filesystem-safe id for the device with ``sink_name``."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", sink_name).strip("-") or "device"
    digest = hashlib.sha256(sink_name.encode()).hexdigest()[:8]
    return f"{stem}-{digest}"


def modules_path(sink_name):
    """The module declaration file for the device (``service`` backend)."""
    return STATE_DIR / f"{device_id(sink_name)}.modules"


def conf_path(sink_name):
    """The drop-in file path for the device with ``sink_name`` (config backend)."""
    return CONF_DIR / f"{FILE_PREFIX}{device_id(sink_name)}.conf"


def conf_exists(sink_name):
    """Whether a PipeWire drop-in exists for ``sink_name``."""
    return conf_path(sink_name).exists()


def _spa_scalar(value):
    """A spa JSON scalar: booleans, numbers and strings."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return _json_string(value)


def _chain_for(info, slave):
    """The configured filter chain nodes for ``slave``, or an empty list."""
    for entry in info.get("filters") or []:
        if entry.get("slave") == slave:
            return [n for n in (entry.get("nodes") or []) if n]
    return []


def _fx_sink_name(sink_name, slave):
    """The wrapper sink name that filters ``slave`` for the device."""
    digest = hashlib.sha256(slave.encode()).hexdigest()[:8]
    return f"{sink_name}-fx-{digest}"


def _control_key_map(node):
    """Parameter name → spa control key for a chain node.

    Builtin filters are controlled by their label-style names and LADSPA
    by port names, but spa addresses LV2 controls by port *symbol* — the
    display names the rest of the app shows would be rejected and the
    module would fail to load.
    """
    if node.get("kind") != "lv2":
        return {}
    spec = filters.spec_for(node) or {}
    return {p.get("name"): p.get("symbol") for p in spec.get("params", [])
            if p.get("name") and p.get("symbol")}


def _node_audio_ports(node, direction):
    """The node's audio ports to link, in channel order.

    LV2 ports are addressed by symbol; for everything else the port
    name (or the builtin default) is used. Nodes saved before the channel
    lists existed fall back through the catalog.
    """
    spec = filters.spec_for(node) or {}
    ports = spec.get(f"audio_{direction}") or node.get(f"audio_{direction}") or []
    if ports:
        return ports
    fallback = node.get(f"{direction}_port") or ("Out" if direction == "out" else "In")
    return [fallback]


def _chain_nodes_spa(nodes):
    """The ``nodes`` array of a filter.graph, serial-chained."""
    parts = []
    for i, node in enumerate(nodes):
        node_type = node.get("type") or {
            "builtin": "builtin", "ladspa": "ladspa", "lv2": "lv2",
        }.get(node.get("kind"), "builtin")
        pairs = [
            ("type", _json_string(node_type)),
            ("name", _json_string(f"f{i + 1}")),
        ]
        if node.get("plugin"):
            pairs.append(("plugin", _json_string(node["plugin"])))
        if node.get("label"):
            pairs.append(("label", _json_string(node["label"])))
        control = node.get("params") or {}
        if control:
            key_map = _control_key_map(node)
            rendered = ", ".join(
                f"{_json_string(key_map.get(k, k))} = {_spa_scalar(v)}"
                for k, v in control.items()
            )
            pairs.append(("control", f"{{ {rendered} }}"))
        parts.append(_spa_obj(*pairs))
    return ", ".join(parts)


def _chain_links_spa(nodes):
    """The ``links`` array serially connecting the filter.graph nodes.

    Every channel is linked: a stereo chain needs outL→inL and outR→inR,
    or the right channel stays silent.
    """
    links = []
    for i in range(len(nodes) - 1):
        for out_port, in_port in zip(_node_audio_ports(nodes[i], "out"),
                                     _node_audio_ports(nodes[i + 1], "in")):
            links.append(
                _spa_obj(("output", _json_string(f"f{i + 1}:{out_port}")),
                         ("input", _json_string(f"f{i + 2}:{in_port}")))
            )
    return ", ".join(links)


def _fx_module(name, info, slave, nodes):
    """The ``(module name, args)`` pair declaring a slave's filter chain.

    The chain is wrapped in a virtual sink (``<device>-fx-<hash>``) that
    plays back into ``slave``; the combine targets the wrapper instead of
    the physical device, so the filtered and unfiltered paths stay
    exclusive.
    """
    fx_name = _fx_sink_name(info["sink_name"], slave)
    graph_pairs = [("nodes", f"[ {_chain_nodes_spa(nodes)} ]")]
    links = _chain_links_spa(nodes)
    if links:
        graph_pairs.append(("links", f"[ {links} ]"))

    pairs = [
        # The wrapper is plumbing, not a listening target: the name tells
        # users not to play into it directly
        ("node.description", _json_string(f"PVDM Filter (not for playback) - {name}")),
        ("media.name", _json_string("Filter chain")),
        ("filter.graph", _spa_obj(*graph_pairs)),
        ("capture.props", _spa_obj(
            ("node.name", _json_string(fx_name)),
            ("node.description", _json_string(f"PVDM Filter (not for playback) - {name}")),
            ("media.class", _json_string("Audio/Sink")),
            # Without an explicit position the chain negotiates a single
            # channel; the builtin filters instantiate per channel
            ("audio.position", "[ FL FR ]"),
        )),
        ("playback.props", _spa_obj(
            ("target.object", _json_string(slave)),
            ("audio.position", "[ FL FR ]"),
        )),
    ]
    return "libpipewire-module-filter-chain", _spa_obj(*pairs)


def _modules(name, info):
    """The ``(module name, args)`` pairs declaring a device.

    Slaves with a configured filter chain get a module-filter-chain
    wrapper sink (declared before the combine so the combine's stream
    rules match the wrappers from the start), and the combine targets
    the wrappers instead of the raw devices.
    """
    modules = []
    routed = []  # the sink names the combine streams into

    for slave in info["slaves"]:
        nodes = _chain_for(info, slave)
        if not nodes:
            routed.append(slave)
            continue
        modules.append(_fx_module(name, info, slave, nodes))
        routed.append(_fx_sink_name(info["sink_name"], slave))

    rules = ", ".join(
        '{ matches = [ { media.class = "Audio/Sink" node.name = %s } ] '
        "actions = { create-stream = { } } }" % _json_string(s)
        for s in routed
    )
    pairs = [
        ("combine.mode", "sink"),
        ("node.name", _json_string(info["sink_name"])),
        ("node.description", _json_string(name)),
    ]
    latency = info.get("latency_compensate")
    if latency is not None:
        pairs.append(("combine.latency-compensate", "true" if latency else "false"))
    pairs.extend(_extra_arg_pairs(info))
    # The combine sink is the device the user plays into, not plumbing:
    # virtual sinks are hidden by Plasma's applet unless "Show virtual
    # devices" is on, and PipeWire's pulse server drops the HARDWARE flag
    # for them. Declaring it not-virtual makes it a normal, selectable
    # output device everywhere
    pairs.append(("combine.props", _spa_obj(("node.virtual", "false"))))
    pairs.append(("stream.props", "{ }"))
    pairs.append(("stream.rules", f"[ {rules} ]"))
    modules.append(("libpipewire-module-combine-stream", _spa_obj(*pairs)))
    return modules


def generate_conf(name, info):
    """Generate the drop-in file content declaring the device (config backend).

    Every module is declared ``nofail``: a device this app generates must
    never take the PipeWire core down with it — a broken filter then just
    leaves its sink missing instead of killing the whole audio stack.
    """
    entries = ",\n".join(
        f"  {{   name = {module}\n      flags = [ ifexists nofail ]\n      args = {args}\n  }}"
        for module, args in _modules(name, info)
    )
    return (
        "# Managed by PipeWire Virtual Device Manager -- do not edit by hand.\n"
        f"# Device: {name}\n"
        "context.modules = [\n"
        f"{entries}\n"
        "]\n"
    )


def generate_modules_script(name, info):
    """Generate the pw-cli commands hosting the device (service backend)."""
    return "".join(f"load-module {module} {args}\n" for module, args in _modules(name, info))


def write_device_modules(name, info):
    """Write the module declaration file for a device. Returns True on success."""
    path = modules_path(info["sink_name"])
    legacy = STATE_DIR / f"{device_id(info['sink_name'])}.args"
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(generate_modules_script(name, info))
        if legacy.exists():
            legacy.unlink()
    except OSError as e:
        print_formatted(f"Failed to write {path}: {e}", "error")
        return False
    print_formatted(f"Wrote module declarations: {path}", "success")
    return True


def write_device_conf(name, info):
    """Write the drop-in for a device. Returns True on success.

    The drop-in directory is normally user-owned and written directly; if it
    is root-owned the write falls back to elevated privileges, keeping the
    files root-owned.
    """
    path = conf_path(info["sink_name"])
    content = generate_conf(name, info)
    try:
        CONF_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    except OSError as e:
        print_formatted(f"Direct write failed ({e}); retrying with elevated privileges...", "info")
        return _elevated_write(path, content)
    print_formatted(f"Wrote PipeWire configuration: {path}", "success")
    return True


def remove_device_conf(sink_name):
    """Remove the drop-in for ``sink_name``. Returns True on success."""
    path = conf_path(sink_name)
    if not path.exists():
        print_formatted(f"No PipeWire configuration found for {sink_name}.", "debug")
        return True
    try:
        path.unlink()
    except OSError as e:
        print_formatted(f"Direct removal failed ({e}); retrying with elevated privileges...", "info")
        if not _escalate(["rm", "-f", str(path)]):
            print_formatted(f"Failed to remove {path}", "error")
            return False
    print_formatted(f"Removed PipeWire configuration: {path}", "success")
    return True


def install_unit_template():
    """Install the systemd user template unit and the device host script.

    Returns ``(ok, changed)``.
    """
    UNIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    HOST_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
    try:
        changed = False

        unit_current = UNIT_PATH.read_text() if UNIT_PATH.exists() else None
        if unit_current != UNIT_TEMPLATE:
            UNIT_PATH.write_text(UNIT_TEMPLATE)
            changed = True

        script_current = HOST_SCRIPT.read_text() if HOST_SCRIPT.exists() else None
        if script_current != HOST_SCRIPT_TEMPLATE:
            HOST_SCRIPT.write_text(HOST_SCRIPT_TEMPLATE)
            HOST_SCRIPT.chmod(0o755)
            changed = True
    except OSError as e:
        print_formatted(f"Failed to install the device host: {e}", "error")
        return False, changed
    if changed:
        if not _systemctl("daemon-reload"):
            return False, changed
    return True, changed


def restart_device_service(sink_name):
    """Restart the hosting service for a device (applying unit changes)."""
    return _systemctl("restart", service_instance(sink_name))


def write_device_rate(sink_name, rate):
    """Write or remove the forced-rate file for a device.

    The host script applies the rate at service startup when the file exists;
    a ``rate`` of None removes the file (no forcing).
    """
    path = STATE_DIR / f"{device_id(sink_name)}.rate"
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if rate is None:
            if path.exists():
                path.unlink()
                print_formatted(f"Removed the forced-rate file: {path}", "success")
            return True
        path.write_text(f"{int(rate)}\n")
        print_formatted(f"Wrote the forced rate ({int(rate)} Hz): {path}", "success")
        return True
    except OSError as e:
        print_formatted(f"Failed to update {path}: {e}", "error")
        return False


def service_instance(sink_name):
    """The systemd service name hosting the device with ``sink_name``."""
    return f"pvdm-device@{device_id(sink_name)}.service"


def service_active(sink_name):
    """Whether the hosting service for ``sink_name`` is running."""
    return _systemctl("is-active", service_instance(sink_name))


def service_start(sink_name, name, info):
    """Start hosting the device's modules. Returns True on success."""
    if not write_device_modules(name, info):
        return False
    ok, _ = install_unit_template()
    if not ok:
        return False
    instance = service_instance(sink_name)
    _systemctl("enable", instance)  # brings the sinks back at boot
    # restart (not start): an already-running host must reload the new
    # module declarations, and restart also works when it is stopped
    if not _systemctl("restart", instance):
        print_formatted(f"Failed to start {instance}", "error")
        return False
    return True


def service_stop(sink_name):
    """Stop hosting the device's modules. Returns True on success."""
    instance = service_instance(sink_name)
    _systemctl("stop", instance)
    _systemctl("disable", instance)
    return True


def _systemctl(*args, timeout=30):
    """Run ``systemctl --user`` and return whether it succeeded."""
    try:
        result = subprocess.run(
            ["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout
        )
    except Exception as e:
        print_formatted(f"systemctl failed: {e}", "error")
        return False
    if result.returncode != 0 and args[0] != "is-active":
        print_formatted(f"systemctl {' '.join(args)} failed: {result.stderr.strip()}", "warning")
    return result.returncode == 0


_escalation_backend = None


def _escalate(args, timeout=120):
    """Run ``args`` with elevated privileges.

    Tries non-interactive sudo first (works when NOPASSWD is configured for
    the user) and falls back to a pkexec polkit prompt. The backend that
    works is remembered for the rest of the session.

    The default timeout is long enough to type a password into the polkit
    prompt.
    """
    global _escalation_backend
    candidates = [_escalation_backend] if _escalation_backend else ["sudo", "pkexec"]
    last = None
    for backend in candidates:
        prefix = ["sudo", "-n"] if backend == "sudo" else ["pkexec"]
        try:
            result = subprocess.run(prefix + args, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            continue
        except Exception as e:
            print_formatted(f"Elevated command failed: {e}", "error")
            return False
        if result.returncode == 0:
            _escalation_backend = backend
            return True
        last = result
        if backend == "pkexec":
            break  # the prompt was cancelled; do not retry
    if last is not None and last.stderr.strip():
        print_formatted(last.stderr.strip(), "warning")
    return False


def _elevated_write(path, content):
    """Write ``content`` to ``path`` with elevated privileges.

    The content is staged in a temporary file and moved into place; the
    resulting drop-in stays root-owned, which is fine because PipeWire only
    reads it.
    """
    import tempfile

    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write(content)
            tmp = f.name
        if not CONF_DIR.exists() and not _escalate(["mkdir", "-p", str(CONF_DIR)]):
            return False
        if not _escalate(["install", "-m", "644", tmp, str(path)]):
            return False
        print_formatted(f"Wrote PipeWire configuration: {path}", "success")
        return True
    finally:
        if tmp:
            os.unlink(tmp)


def wp_conf_path(sink_name):
    """The generated WirePlumber override for the device, while enabled."""
    return WP_CONF_DIR / f"{WP_FILE_PREFIX}{device_id(sink_name)}.conf"


def wp_conf_state(sink_name):
    """State-dir copy of the device's generated WirePlumber override."""
    return STATE_DIR / f"{device_id(sink_name)}.wpconf"


def generate_wp_conf(name, info):
    """A WirePlumber rule pinning the device's slaves to a common rate.

    The rule sets ``audio.rate`` on every slave, overriding the rate rules
    in the user's own configuration (later files win). The app enables it
    only while the device's combine sink is the active output. Returns
    None when no common rate can be determined.
    """
    rate = highest_common_rate(info)
    if rate is None:
        return None
    matches = "\n      ".join(
        f"{{ node.name = {_json_string(slave)} }}" for slave in info["slaves"]
    )
    return f"""\
# Generated by PipeWire Virtual Device Manager: pins the slaves of
# "{name}" to their common sample rate while its combine sink is the
# active output. Enabled and disabled automatically; do not edit.
monitor.alsa.rules = [
  {{
    matches = [
      {matches}
    ]
    actions = {{
      update-props = {{
        audio.rate = {rate}
      }}
    }}
  }}
]
"""


def enable_wp_conf(sink_name):
    """Install the generated override from the state copy.

    Returns True when the WirePlumber configuration changed.
    """
    source = wp_conf_state(sink_name)
    conf = wp_conf_path(sink_name)
    if not source.exists():
        print_formatted(f"No generated rate rule for {sink_name} in the state directory.", "warning")
        return False
    content = source.read_text()
    if conf.exists() and conf.read_text() == content:
        return False
    WP_CONF_DIR.mkdir(parents=True, exist_ok=True)
    conf.write_text(content)
    print_formatted(f"Enabled the sample-rate override: {conf}", "success")
    return True


def disable_wp_conf(sink_name):
    """Remove the generated override. Returns True when it was enabled."""
    conf = wp_conf_path(sink_name)
    if not conf.exists():
        return False
    conf.unlink()
    print_formatted(f"Disabled the sample-rate override: {conf}", "success")
    return True


def reassert_default_sink(sink_name, timeout=4.0):
    """Re-select ``sink_name`` as the default after a WirePlumber restart.

    WirePlumber's own default-sink restore runs during startup and can
    pick an older choice, so this waits for the restore to land and then
    re-asserts the user's routing. Returns True when it stuck.
    """
    time.sleep(1)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        set_default_sink(sink_name)
        if get_default_sink() == sink_name:
            print_formatted(f"Default sink re-asserted to {sink_name}.", "success")
            return True
        time.sleep(1)
    print_formatted(f"Could not re-assert the default sink '{sink_name}'.", "warning")
    return False


def set_wp_conf_enabled(sink_name, enabled, reassert_sink=None):
    """Toggle the override and restart WirePlumber when it changed.

    WirePlumber applies ``audio.rate`` when it creates a node, so the
    restart re-creates the nodes with the new rate. ``reassert_sink`` is
    re-selected as the default afterwards, since the restart can revert
    the default sink to an older choice. Returns True when WirePlumber
    was restarted.
    """
    changed = enable_wp_conf(sink_name) if enabled else disable_wp_conf(sink_name)
    if not changed:
        return False
    if not _systemctl("restart", "wireplumber"):
        print_formatted("Failed to restart WirePlumber.", "error")
        return False
    if reassert_sink:
        reassert_default_sink(reassert_sink)
    print_formatted("Restarted WirePlumber to apply the sample rate.", "info")
    return True


def write_device_state(name, info, loaded):
    """Write the device's state files for the host service.

    The host service watches these files and the active output every second:

    - ``<id>.sink``    the combine sink's name (the routing reference)
    - ``<id>.wpconf``  the WirePlumber rule pinning the slaves to their
                       common sample rate (common-rate toggle on)
    - ``<id>.modules`` the module declarations (service load method only)

    Files that don't apply to the current state are removed. Returns True on
    success.
    """
    sink_name = info["sink_name"]
    base = STATE_DIR / device_id(sink_name)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)

        # The routing reference: always present while the device exists
        (Path(str(base) + ".sink")).write_text(sink_name + "\n")

        # The generated rate rule: only with the common-rate toggle on
        wp_path = Path(str(base) + ".wpconf")
        if loaded and info.get("common_rate"):
            content = generate_wp_conf(name, info)
            if content is None:
                print_formatted(f"Could not determine a common sample rate for {name}.", "warning")
                wp_path.unlink(missing_ok=True)
            else:
                wp_path.write_text(content)
                print_formatted(f"Wrote the rate rule: {wp_path}", "success")
        elif wp_path.exists():
            wp_path.unlink()

        # Leftover from the clock.force-rate based mechanism
        Path(str(base) + ".rate").unlink(missing_ok=True)

        # The module declarations: the service load method, while loaded
        modules_path = Path(str(base) + ".modules")
        if loaded and load_method(info) == "service":
            modules_path.write_text(generate_modules_script(name, info))
        elif modules_path.exists():
            modules_path.unlink()
            print_formatted(f"Removed module declarations: {modules_path}", "success")
    except OSError as e:
        print_formatted(f"Failed to write the device state: {e}", "error")
        return False
    return True


def remove_device_state(sink_name):
    """Remove every state file for a device (used when deleting it)."""
    base = STATE_DIR / device_id(sink_name)
    for path in (Path(str(base) + ".sink"), Path(str(base) + ".wpconf"),
                 Path(str(base) + ".rate"), Path(str(base) + ".modules")):
        try:
            if path.exists():
                path.unlink()
        except OSError as e:
            print_formatted(f"Failed to remove {path}: {e}", "error")
            return False
    return True


def apply_load(name, info):
    """Declare the device so its sinks appear in the graph.

    The state files are written for the host service; the config load method
    additionally declares the sink in the PipeWire core and restarts it.

    Returns True when the sink exists afterwards.
    """
    sink_name = info["sink_name"]
    previous_default = get_default_sink()

    if not write_device_state(name, info, loaded=True):
        return False

    if not install_unit_template():
        return False

    if load_method(info) == "config":
        if not write_device_conf(name, info):
            return False
        if not restart_pipewire():
            return False

    instance = service_instance(sink_name)
    _systemctl("enable", instance)  # brings the sinks back at boot
    if not _systemctl("start", instance):
        print_formatted(f"Failed to start {instance}", "error")
        return False

    appeared = wait_for_sink(sink_name)
    if appeared:
        restore_default_sink(previous_default)
    return appeared


def apply_unload(info):
    """Remove the device from the graph. Returns True on success.

    The host service is stopped and disabled so no idle instance lingers
    for an unloaded device (loading re-enables and restarts it); the config
    load method additionally removes the core declaration and restarts
    PipeWire.

    Removing the default sink itself intentionally lets PipeWire pick a
    fallback; the previous default cannot be restored in that case.
    """
    previous_default = get_default_sink()

    if not write_device_state("", info, loaded=False):
        return False

    # Stop the watchdog first so it cannot re-enable the rate override
    service_stop(info["sink_name"])

    # Disable the rate override; the restart re-creates the nodes without
    # it (the config load method's PipeWire restart restarts WirePlumber too)
    if disable_wp_conf(info["sink_name"]) and load_method(info) != "config":
        _systemctl("restart", "wireplumber")

    if load_method(info) == "config":
        if not remove_device_conf(info["sink_name"]):
            return False
        if not restart_pipewire():
            return False

    restore_default_sink(previous_default)
    return True


METADATA_ARGS = ["pw-metadata", "-n", "settings", "0"]


def force_graph_rate(rate):
    """Force the PipeWire graph sample rate (0 releases the force)."""
    try:
        result = subprocess.run(
            METADATA_ARGS + ["clock.force-rate", str(int(rate))],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        print_formatted(f"Failed to set the graph rate: {e}", "error")
        return False
    if result.returncode != 0:
        print_formatted(f"Failed to set the graph rate: {result.stderr.strip()}", "error")
        return False
    if int(rate):
        print_formatted(f"Graph sample rate forced to {int(rate)} Hz.", "success")
    else:
        print_formatted("Graph sample rate force released.", "success")
    return True


def clear_graph_rate():
    """Release the forced graph sample rate."""
    return force_graph_rate(0)


def _node_id(node_name):
    """The PipeWire node id for ``node_name``, or None."""
    try:
        result = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=15)
    except Exception as e:
        print_formatted(f"Error dumping the PipeWire state: {e}", "error")
        return None
    try:
        for obj in json.loads(result.stdout):
            props = obj.get("info", {}).get("props") or {}
            if props.get("node.name") == node_name and obj.get("type") == "PipeWire:Interface:Node":
                return obj["id"]
    except ValueError as e:
        print_formatted(f"Error parsing pw-dump output: {e}", "error")
    return None


def supported_rates(node_name):
    """The PCM sample rates ``node_name`` supports, sorted, or None.

    Parsed from the node's EnumFormat params; DSD format blocks are skipped
    (their rates are carrier speeds, not ordinary PCM rates). An empty list
    means the device's rate is unconstrained (it accepts whatever the graph
    runs at).
    """
    node_id = _node_id(node_name)
    if node_id is None:
        print_formatted(f"Node {node_name} not found.", "warning")
        return None
    try:
        result = subprocess.run(
            ["pw-cli", "enum-params", str(node_id), "EnumFormat"],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        print_formatted(f"Error enumerating formats: {e}", "error")
        return None

    rates = set()
    in_pcm_block = False
    in_rate = False
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if "MediaSubtype:dsd" in stripped:
            in_pcm_block = False
        elif "MediaSubtype:raw" in stripped:
            in_pcm_block = True
        if "Audio:rate" in stripped:
            in_rate = in_pcm_block
            continue
        if in_rate:
            m = re.match(r"Int (\d+)$", stripped)
            if m and int(m.group(1)) >= 8000:
                rates.add(int(m.group(1)))
            elif "Prop:" in stripped or not stripped:
                in_rate = False
    if not rates:
        return []  # the rate is unconstrained
    return sorted(rates)


def highest_common_rate(info):
    """The sample rate all of the device's slaves can run at, or None.

    The highest rate every slave advertises wins; slaves with an
    unconstrained rate don't limit the result. When no rate is shared
    (e.g. WirePlumber rules pin the slaves to different single rates),
    the lowest advertised rate wins: the most constrained slave decides,
    since that is the only choice that can work for every slave.
    """
    rates = None
    lowest = None
    for slave in info["slaves"]:
        supported = supported_rates(slave)
        if supported is None:
            print_formatted(f"Could not query the supported rates of {slave}.", "warning")
            return None
        if not supported:
            continue  # unconstrained: accepts anything
        lowest = supported[0] if lowest is None else min(lowest, supported[0])
        rates = set(supported) if rates is None else rates & set(supported)
    if lowest is None:
        return None
    if rates:
        return max(rates)
    print_formatted(
        "No common sample rate among the slaves; using the most "
        f"constrained slave's rate ({lowest} Hz).", "warning"
    )
    return lowest


def get_default_sink():
    """The name of the current default sink, or None."""
    try:
        result = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5)
    except Exception as e:
        print_formatted(f"Error getting the default sink: {e}", "error")
        return None
    name = result.stdout.strip()
    if not name or name == "@DEFAULT_SINK@":
        return None  # unset; pactl reports the literal alias
    return name


def set_default_sink(sink_name):
    """Make ``sink_name`` the default sink. Returns True on success."""
    try:
        result = subprocess.run(
            ["pactl", "set-default-sink", sink_name], capture_output=True, text=True, timeout=5
        )
    except Exception as e:
        print_formatted(f"Error setting the default sink: {e}", "error")
        return False
    return result.returncode == 0


def restore_default_sink(previous, timeout=3.0):
    """Re-assert ``previous`` as the default sink after a restart.

    WirePlumber can pick a different default while nodes are being
    re-created, so this re-asserts the user's choice for a few seconds;
    if the sink no longer exists (e.g. it was just unloaded) it gives up
    quietly and lets WirePlumber choose.
    """
    if not previous:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if set_default_sink(previous):
            print_formatted(f"Default sink restored to {previous}.", "success")
            return True
        time.sleep(0.25)
    print_formatted(f"Could not restore the default sink '{previous}'.", "debug")
    return False


def wait_for_sink(sink_name, timeout=8.0):
    """Poll until a sink called ``sink_name`` exists. Returns True when found."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = subprocess.run(
                ["pactl", "list", "short", "sinks"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except Exception as e:
            print_formatted(f"Error listing sinks: {e}", "error")
            return False
        for line in result.stdout.splitlines():
            fields = line.split("\t")
            if len(fields) > 1 and fields[1] == sink_name:
                return True
        time.sleep(0.25)
    return False


def restart_pipewire():
    """Restart the PipeWire services (config backend only).

    Only used by the ``config`` load method, where the modules live in the
    PipeWire core. The ``service`` backend never needs this.
    """
    try:
        result = subprocess.run(
            ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as e:
        print_formatted(f"Failed to restart the PipeWire services: {e}", "error")
        return False
    if result.returncode != 0:
        print_formatted(f"Service restart failed: {result.stderr.strip()}", "error")
        return False
    print_formatted("PipeWire services restarted.", "success")
    return True