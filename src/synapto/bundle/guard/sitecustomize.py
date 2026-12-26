"""Keep the learner's installed project out of ``synapto validate`` (ADR-0009).

``synapto validate`` puts this folder on ``PYTHONPATH``, so every Python process a
checkpoint or test starts runs this right after its site-packages are set up. An
editable install adds the learner's own source folder there. Without this, Python
falls back to it when the lesson's temp copy lacks a package or an ``__init__.py``,
and validation passes on code the lesson never had the learner write.

It runs in the project's interpreter: standard library only.
"""

import os
import sys


_PROJECT = os.path.realpath(os.environ.get("SYNAPTO_SHADOWED_PROJECT") or os.devnull)

_REQUIRED = [os.path.realpath(p) for p in os.environ.get("SYNAPTO_REQUIRED", "").split(os.pathsep) if p]


def _in_project(path: str) -> bool:
    path = os.path.realpath(path)
    # What the lesson requires is linked into the copy, so it may be imported from the project.
    if any(_under(path, required) for required in _REQUIRED):
        return False
    # The venv usually lives inside the project; its packages stay.
    return _under(path, _PROJECT) and not _under(path, os.path.realpath(sys.prefix))


def _under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def _redirects_into_project(finder: object) -> bool:
    """Whether an import hook of an editable install (setuptools, editables) serves the project."""
    module = sys.modules.get(getattr(finder, "__module__", None) or "")
    if module is None or not module.__name__.startswith(("__editable__", "editables")):
        return False
    paths = list(getattr(module, "MAPPING", {}).values()) + list(getattr(finder, "_redirections", {}).values())
    return any(_in_project(str(path)) for path in paths)


if os.environ.get("SYNAPTO_SHADOWED_PROJECT"):
    sys.path[:] = [p for p in sys.path if not p or not _in_project(p)]
    sys.meta_path[:] = [f for f in sys.meta_path if not _redirects_into_project(f)]
