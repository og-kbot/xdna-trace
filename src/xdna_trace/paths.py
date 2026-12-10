"""Shared artifact-selection helpers.

F-06 (fresh-eyes report): recover picked the lexicographically last
state file while report picked newest-mtime — two commands, two
definitions of "newest", demonstrably divergent on the same prefix
set. Both now go through this one rule so they cannot drift apart.
"""
import os


def newest(candidates):
    """Newest candidate by mtime, name as tie-break; None if empty."""
    if not candidates:
        return None
    return max(candidates, key=lambda p: (os.path.getmtime(p), p))
