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
