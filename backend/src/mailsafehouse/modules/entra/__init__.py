"""Entra ID module: directory objects, roles and policies.

Every run reads a full snapshot (directory data is small). Each object is
stored as normalised JSON, so an unchanged object is deduplicated and
costs nothing; changed objects get a new version, and objects that
disappeared are recorded as deleted.

Restore is not implemented yet; the restore app gets no Entra permissions
until it is.
"""

from mailsafehouse.modules.entra.module import EntraModule

__all__ = ["EntraModule"]
