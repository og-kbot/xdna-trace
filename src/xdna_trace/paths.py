"""Shared artifact-selection helpers.

F-06 (fresh-eyes report): recover picked the lexicographically last
state file while report picked newest-mtime — two commands, two
definitions of "newest", demonstrably divergent on the same prefix
set. Both now go through this one rule so they cannot drift apart.
"""
import os


def seam_path(env_name, default, euid=None):
    """Resolve a test-seam env override, except when running as root.

    Root always uses the hardcoded default so an environment variable
    cannot redirect privileged sysfs/device/lock paths. Non-root calls
    may still use the seams for fixtures and diagnostics.
    """
    if euid is None:
        euid = os.geteuid()
    if euid == 0:
        return default
    return os.environ.get(env_name, default)


def import_seam_value(env_name, euid=None):
    """The env seam value resolved at import time (None if not used).

    Modules resolve seam paths at import for non-root fixtures, but the
    process can later gain euid 0 (or a library caller can invoke a
    privileged entry point). Privileged entry points call
    force_root_default() so an import-time seam value never survives
    privilege gain; remembering only the value the seam actually supplied
    leaves explicit test monkeypatching of module attributes intact.
    """
    if euid is None:
        euid = os.geteuid()
    if euid == 0:
        return None
    return os.environ.get(env_name)


def force_root_default(current, import_seam_value, default, euid=None,
                       env_name=None):
    """Return default when privileged and current is an env seam value.

    Explicit module-attribute monkeypatches (which differ from both the
    value supplied by the env seam at import and the current env value)
    are preserved, so fixture tests keep working while an env seam applied
    at non-root import (or set later) is revoked as soon as a privileged
    entry point runs with euid 0.
    """
    if euid is None:
        euid = os.geteuid()
    if euid == 0:
        current_env = os.environ.get(env_name) if env_name else None
        if (
            (import_seam_value is not None and current == import_seam_value)
            or (current_env is not None and current == current_env)
        ):
            return default
    return current


def newest(candidates):
    """Newest candidate by mtime, name as tie-break; None if empty.

    Broken symlinks, disappearing files, and getmtime OSError failures
    are skipped rather than aborting selection.
    """
    valid = []
    for p in candidates:
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            continue
        valid.append((mtime, p))
    if not valid:
        return None
    return max(valid, key=lambda item: (item[0], item[1]))[1]
