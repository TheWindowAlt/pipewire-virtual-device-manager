"""Loading and saving of the device configuration file.

The configuration lives in an XDG-conformant location so the app behaves
the same no matter where it is launched from:

    ~/.config/pipewire-virtual-device-manager/devices.json

Older versions stored ``devices.json`` next to wherever the app happened
to be started from; those copies are migrated automatically on first run.
"""

import json
import os
import shutil
from pathlib import Path

from .logging_utils import print_formatted

#: The user's configuration root (honours XDG_CONFIG_HOME when absolute)
CONFIG_ROOT = (Path(os.environ["XDG_CONFIG_HOME"])
               if os.environ.get("XDG_CONFIG_HOME", "").startswith("/")
               else Path.home() / ".config")
#: The configuration directory
CONFIG_DIR = CONFIG_ROOT / "pipewire-virtual-device-manager"
#: The configuration file
CONFIG_FILE = CONFIG_DIR / "devices.json"

# Locations pre-XDG releases wrote to, in preference order: the working
# directory the app was started from, then the home directory (what
# desktop launches used as their working directory)
_LEGACY_LOCATIONS = (Path.cwd() / "devices.json", Path.home() / "devices.json")


def _read_device_list(path):
    """A list of device entries from ``path``, or None when unusable."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def _migrate_legacy_config():
    """Move a pre-XDG config into the config directory, if one exists.

    When more than one legacy copy is around, the one holding the most
    devices wins; a tie prefers the working directory, the location the
    app was most recently run from.
    """
    best = None  # (device count, preference) -> path
    for preference, path in enumerate(_LEGACY_LOCATIONS):
        if not path.is_file():
            continue
        data = _read_device_list(path)
        if data is None:
            continue
        score = (len(data), -preference)
        if best is None or score > best[0]:
            best = (score, path)
    if best is None:
        return
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(best[1]), str(CONFIG_FILE))
    except OSError as e:
        print_formatted(f"Could not migrate {best[1]} to {CONFIG_FILE}: {e}", "warning")
        return
    print_formatted(
        f"Migrated the configuration from {best[1]} to {CONFIG_FILE}.", "success")


def load_devices_config():
    """Load the configured devices, keyed by display name."""
    if not CONFIG_FILE.exists():
        _migrate_legacy_config()

    if not CONFIG_FILE.exists():
        print_formatted(f"Config file {CONFIG_FILE} not found. Creating default...", "warning")
        if not create_default_config():
            return {}

    try:
        with open(CONFIG_FILE, 'r') as f:
            data = json.load(f)

        devices = {}
        for item in data:
            name = item["name"]

            devices[name] = {
                "sink_name": item["sink_name"],
                "description": item["description"],
                "slaves": item["slaves"],
                "latency_compensate": item.get("latency_compensate"),
                "extra_args": item.get("extra_args", ""),
                "load_method": item.get("load_method", "service"),
                "common_rate": item.get("common_rate", False),
                "filters": item.get("filters", [])
            }
        return devices
    except json.JSONDecodeError:
        print_formatted(f"Invalid JSON in {CONFIG_FILE}!", "error")
        return {}
    except Exception as e:
        print_formatted(f"Error loading config: {e}", "error")
        return {}


def save_devices_config(devices):
    """Write ``devices`` to :data:`CONFIG_FILE`. Returns True on success."""
    data = []
    for name, info in devices.items():
        entry = {
            "name": name,
            "sink_name": info["sink_name"],
            "description": info["description"],
            "slaves": info["slaves"]
        }
        # Optional keys are only stored when set, keeping old configs clean
        if info.get("latency_compensate") is not None:
            entry["latency_compensate"] = info["latency_compensate"]
        if info.get("extra_args"):
            entry["extra_args"] = info["extra_args"]
        if info.get("load_method") and info["load_method"] != "service":
            entry["load_method"] = info["load_method"]
        if info.get("common_rate"):
            entry["common_rate"] = True
        if info.get("filters"):
            entry["filters"] = info["filters"]
        data.append(entry)

    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(data, f, indent=2)
        print_formatted(f"Config saved to {CONFIG_FILE}", "success")
        return True
    except Exception as e:
        print_formatted(f"Error saving config: {e}", "error")
        return False


def create_default_config():
    """Create an empty config. Returns True on success."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, 'w') as f:
            f.write("[]")
        print_formatted(f"Created empty config: {CONFIG_FILE}", "success")
        return True
    except Exception as e:
        print_formatted(f"Error creating config: {e}", "error")
        return False
