"""Wrappers and parsers around the ``pactl`` command line tool."""

import subprocess
import traceback

from .logging_utils import print_formatted

LIST_TIMEOUT = 5


def _run_pactl(*args, timeout=None):
    """Run ``pactl`` with ``args`` and capture its output."""
    return subprocess.run(
        ["pactl", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


# This is used to get and parse data related to PipeWire devices
# Used when loading the device creation dialog to get available devices, And to poll data related to loaded modules.
# Sorry that this is way to complex, I suck at Python.
_list_failures = 0  # consecutive failed polls; the first is logged loudly


def get_available_sinks():
    """Return {sink_name: {name, description, state, volume, mute}} for every sink."""
    global _list_failures
    try:
        result = _run_pactl("list", "sinks", timeout=LIST_TIMEOUT)

        if result.returncode != 0:
            # The app polls continuously; while PipeWire is down a log
            # line per poll would flood the output, so only the first
            # failure of a streak is reported
            if _list_failures == 0:
                print_formatted(f"pactl list sinks error: {result.stderr}", "error")
                print_formatted("Cannot reach PipeWire; will retry silently.", "warning")
            _list_failures += 1
            return {}

        if not result.stdout.strip():
            if _list_failures == 0:
                print_formatted("pactl list sinks returned empty output.", "error")
            _list_failures += 1
            return {}

        _list_failures = 0

        sinks = {}
        current_sink = None

        for line in result.stdout.splitlines():  # Parses each line and saves the relevant data
            if not isinstance(line, str):
                print_formatted(f"Line is not a string: {type(line)}", "debug")
                continue

            if not line.strip():
                continue

            stripped = line.strip()

            if stripped.startswith("Sink #"):  # Starts a new device entry
                if current_sink and current_sink.get("name"):
                    sinks[current_sink["name"]] = current_sink  # Saves the previous one if it exists
                current_sink = {"name": None, "description": "Unknown", "state": "Unknown", "volume": "N/A", "mute": "N/A"}  # Creates a blank device entry
            elif current_sink is not None:  # Parses the line and adds relevant data to the current entry

                if stripped.startswith("Name:"):  # Name (internal name)
                    parts = stripped.split(":", 1)
                    if len(parts) > 1:
                        current_sink["name"] = parts[1].strip()

                elif stripped.startswith("device.description = "):  # Description (display name)
                    desc = stripped[len("device.description = "):].strip()
                    if desc.startswith('"') and desc.endswith('"'):
                        desc = desc[1:-1]
                    current_sink["description"] = desc

                elif stripped.startswith("State:"):  # State (whether it's playing, idle or suspended.)
                    parts = stripped.split(":", 1)
                    if len(parts) > 1:
                        current_sink["state"] = parts[1].strip()

                elif stripped.startswith("Volume:"):  # Volume
                    volume_str = stripped.split(":", 1)[1].strip()
                    if "%" in volume_str:
                        current_sink["volume"] = volume_str.split("%")[1].split()[-1] + "%"

                elif stripped.startswith("Mute:"):  # Mute
                    parts = stripped.split(":", 1)
                    if len(parts) > 1:
                        current_sink["mute"] = parts[1].strip()

        if current_sink and current_sink.get("name"):
            sinks[current_sink["name"]] = current_sink  # Saves the last entry

        print_formatted(f"Found {len(sinks)} available sinks with descriptions.", "debug")
        return sinks
    except Exception as e:
        print_formatted(f"Error getting sinks: {e}", "error")
        traceback.print_exc()
        return {}


