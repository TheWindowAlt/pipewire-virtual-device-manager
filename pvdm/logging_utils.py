"""Terminal logging helpers shared by every module."""

# Set through configure() from the command-line arguments
debug_enabled = False
advanced_debug_enabled = False


class _Colors:
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'
    RESET = '\033[0m'


# Case sensitive, "debug" and "DEBUG" are different
_COLOR_MAP = {
    "info": _Colors.WHITE,
    "error": _Colors.RED,
    "debug": _Colors.BLUE,
    "DEBUG": _Colors.CYAN,
    "warning": _Colors.YELLOW,
    "success": _Colors.GREEN,
}


def configure(debug=False, advanced_debug=False):
    """Enable debug output. Advanced debug implies basic debug."""
    global debug_enabled, advanced_debug_enabled
    debug_enabled = bool(debug or advanced_debug)
    advanced_debug_enabled = bool(advanced_debug)


def print_formatted(text, level="info"):
    """Print ``text`` with a coloured level label, honouring the debug switches."""
    # Hides debug lines depending on command-line arguments
    if level == "debug" and not debug_enabled:
        return
    if level == "DEBUG" and not advanced_debug_enabled:
        return

    color = _COLOR_MAP.get(level, _Colors.MAGENTA)  # Uses magenta as a fallback
    label = f"[{level.upper()}]"

    # flush=True: when stdout is a pipe (KDevelop's output pane, a journal,
    # tee) Python block-buffers and the logs would only appear on exit
    print(f"{color}    {label:<12} {text}{_Colors.RESET}", flush=True)
