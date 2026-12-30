"""Package-wide helpers for the Qt UI modules."""

from pathlib import Path

#: Directory holding the Qt Designer ``.ui`` forms.
FORMS_DIR = Path(__file__).resolve().parent / "forms"


def form_path(name):
    """Absolute path to the ``.ui`` file called ``name`` inside :data:`FORMS_DIR`."""
    return str(FORMS_DIR / name)
