"""Microsoft Graph access shared by all modules.

Throttling, retries, paging, delta queries, batching and authentication are
handled here once, so modules only describe *what* to fetch.
"""

from s365b.graph.auth import CertificateCredential, TokenProvider
from s365b.graph.client import DeltaExpiredError, GraphClient, GraphError

__all__ = [
    "CertificateCredential",
    "DeltaExpiredError",
    "GraphClient",
    "GraphError",
    "TokenProvider",
]
