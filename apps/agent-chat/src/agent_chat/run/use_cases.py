"""The use cases: one package each in the folder USE_CASES_DIR (use_cases/README.md at the top of the repo).

They are imported when the server starts, and each registers its workflows as it is imported. One that can't be imported
stops the server, like a problem in an agent's file.
"""

import sys
from importlib import import_module

from ..core import settings


def load() -> list[str]:
    """Imports every use case, in the order of their names, and returns the names of their packages: the folder's name,
    then the use case's (`use_cases.partnerships_news`). A folder without `__init__.py` isn't a use case, and no folder
    means no use cases."""
    folder = settings.use_cases_dir().resolve()
    if not folder.is_dir():
        return []
    if (above := str(folder.parent)) not in sys.path:
        sys.path.append(above)  # last, so that a use case's name hides nothing that is installed
    names = sorted(f"{folder.name}.{package.parent.name}" for package in folder.glob("*/__init__.py"))
    for name in names:
        import_module(name)
    return names
