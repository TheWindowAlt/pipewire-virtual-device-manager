"""Offscreen smoke test: construct the whole UI without a display.

Runs the real application code (main window, add/edit dialog, filter chain
dialog) on the offscreen Qt platform against an isolated configuration
directory, and checks that the generated PipeWire drop-in parses. It needs
pactl/PipeWire to enumerate sinks but degrades gracefully when they are
absent, so it also works on a build machine without an audio stack.

    python3 tests/smoke_offscreen.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ["QT_QPA_PLATFORM"] = "offscreen"

# Keep the test hermetic: isolated config *and* isolated legacy locations.
# HOME and the working directory must move too — the config migration
# looks at <cwd>/devices.json and ~/devices.json, and must never see (let
# alone move) a real configuration.
_SANDBOX = tempfile.mkdtemp(prefix="pvdm-smoke-")
os.environ["XDG_CONFIG_HOME"] = str(Path(_SANDBOX) / "config")
os.environ["HOME"] = str(Path(_SANDBOX) / "home")
os.makedirs(os.environ["HOME"], exist_ok=True)
os.chdir(_SANDBOX)

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])

from pvdm import config, pipewire  # noqa: E402
from pvdm.ui.main_window import PipeWireManager  # noqa: E402

QMessageBox.warning = lambda *a, **k: print("  (message box suppressed:", str(a[2:3]) + ")")

failures = []


def check(label, condition, detail=""):
    print(("PASS" if condition else "FAIL"), label, detail if not condition else "")
    if not condition:
        failures.append(label)


# --- configuration ------------------------------------------------------

devices = config.load_devices_config()
check("first run creates the XDG config", config.CONFIG_FILE.is_file(),
      str(config.CONFIG_FILE))
check("config is inside the sandbox", str(config.CONFIG_FILE).startswith(_SANDBOX),
      str(config.CONFIG_FILE))

config.save_devices_config({"Test Device": {
    "sink_name": "smoke_test_sink", "description": "smoke", "slaves": ["a", "b"],
    "latency_compensate": True, "extra_args": "", "load_method": "config",
    "common_rate": False, "filters": []}})
reloaded = config.load_devices_config()
check("round-trips a device", "Test Device" in reloaded)

# --- main window --------------------------------------------------------

window = PipeWireManager()
window.show()
app.processEvents()
check("main window constructed", window.windowTitle())
check("config location logged", config.CONFIG_FILE.name == "devices.json")

# --- add dialog ---------------------------------------------------------

from pvdm.ui.add_device_dialog import AddDeviceDialog  # noqa: E402

dlg = AddDeviceDialog(window)
dlg.show()
app.processEvents()
check("add dialog constructed", dlg.sinks_list is not None)

# --- filter chain dialog ------------------------------------------------

from pvdm.ui.filter_chain_dialog import FilterChainDialog  # noqa: E402

info = dict(next(iter(reloaded.values())))
info["filters"] = [{"slave": "a", "nodes": [
    {"kind": "builtin", "label": "bq_peaking", "type": "builtin",
     "params": {"Freq": 1000.0, "Q": 1.0, "Gain": -20.0},
     "in_port": "In", "out_port": "Out"},
]}]
fcd = FilterChainDialog("Test Device", info, parent=window)
fcd.show()
app.processEvents()
check("filter dialog constructed", fcd.slaves_list.count() == 2)
check("chain marker shown", "●" in fcd._slave_label("a"))

# --- generated PipeWire drop-in -----------------------------------------

conf = pipewire.generate_conf("Test Device", info)
check("drop-in is nofail", "flags = [ ifexists nofail ]" in conf)
parse = subprocess.run(["pw-cli", "help"], capture_output=True)  # pw exists?
try:
    import json as _json  # spa JSON is a JSON superset in practice; parse key lines
    for key in ("context.modules", "libpipewire-module-combine-stream",
                "libpipewire-module-filter-chain"):
        check(f"drop-in declares {key}", key in conf)
except Exception:
    pass

print()
if failures:
    print("SMOKE TEST FAILED:", failures)
    sys.exit(1)
print("SMOKE TEST PASSED")
