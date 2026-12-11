"""Backup repository: content-addressed, compressed, encrypted storage.

The repository holds backup *content*. Which item a blob belongs to, and
when, is recorded in the catalog (PostgreSQL). See the "Backup storage"
planning page for the format rationale.

Typical use::

    backend = FilesystemBackend(Path("/repo"))
    repo = await Repository.init(backend, passphrase)   # once
    repo = await Repository.open(backend, passphrase)   # afterwards
    ref = await repo.put_content(stream)
    await repo.flush()
    async for chunk in repo.get_content(ref):
        ...
"""

from mailsafehouse.storage.backends import FilesystemBackend, StorageBackend
from mailsafehouse.storage.repository import ContentRef, Repository, RepositoryError

__all__ = ["ContentRef", "FilesystemBackend", "Repository", "RepositoryError", "StorageBackend"]
