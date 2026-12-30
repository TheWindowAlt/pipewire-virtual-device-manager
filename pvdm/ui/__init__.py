"""Package-wide helpers for the Qt UI modules."""

from pathlib import Path

from PySide6.QtCore import QMetaObject
from PySide6.QtUiTools import QUiLoader


class _UiLoader(QUiLoader):
    """A QUiLoader that builds a form *inside* an existing instance.

    PySide6 has no equivalent of PyQt's ``uic.loadUi(path, self)``: the
    plain QUiLoader can only build a fresh widget tree. Returning the
    base instance as the top-level widget and attaching every child by
    its object name reproduces it — the dialog class IS the form, and
    the form's widgets become attributes of it.
    """

    def __init__(self, baseinstance):
        super().__init__(baseinstance)
        self._base = baseinstance

    def createWidget(self, className, parent=None, name=""):
        if parent is None:
            return self._base
        widget = super().createWidget(className, parent, name)
        if name:
            setattr(self._base, name, widget)
        return widget


def load_ui(uifile, baseinstance):
    """Load ``uifile`` into ``baseinstance`` (like PyQt's ``uic.loadUi``)."""
    widget = _UiLoader(baseinstance).load(uifile)
    QMetaObject.connectSlotsByName(widget)
    return widget


#: Directory holding the Qt Designer ``.ui`` forms.
FORMS_DIR = Path(__file__).resolve().parent / "forms"


def form_path(name):
    """Absolute path to the ``.ui`` file called ``name`` inside :data:`FORMS_DIR`."""
    return str(FORMS_DIR / name)
