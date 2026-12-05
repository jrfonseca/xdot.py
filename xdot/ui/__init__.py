__all__ = ['actions', 'animation', 'colors', 'elements', 'pen', 'window']

import sys

try:
    import gi  # noqa: F401 (checks that PyGObject is installed)
except ImportError:
    sys.stderr.write(
        'error: PyGObject bindings for GTK3 not found (https://git.io/JLjeE)\n'
    )
    sys.exit(1)

from .window import DotWidget as DotWidget
from .window import DotWindow as DotWindow
