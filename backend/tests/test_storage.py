import asyncio
import os
from pathlib import Path

import pytest

from mailsafehouse.storage import ContentRef, FilesystemBackend, Repository, RepositoryError
from mailsafehouse.storage.backends import validate_key
from mailsafehouse.storage.crypto import KdfParams

FAST_KDF = KdfParams.new(time_cost=1, memory_kib=8, parallelism=1)
PASS = "correct horse battery staple"


async def new_repo(tmp_path: Path, **kw: int) -> Repository:
    return await Repository.init(FilesystemBackend(tmp_path), PASS, kdf=FAST_KDF, **kw)


async def test_roundtrip_and_reopen(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    ref = await repo.put_content(b"hello world")
    await repo.flush()

    again = await Repository.open(FilesystemBackend(tmp_path), PASS)
    data = b"".join([c async for c in again.get_content(ref)])
    assert data == b"hello world"
    assert ref.size == 11


async def test_wrong_passphrase(tmp_path: Path) -> None:
    await new_repo(tmp_path)
    with pytest.raises(RepositoryError, match="passphrase"):
        await Repository.open(FilesystemBackend(tmp_path), "wrong")


async def test_init_refuses_existing(tmp_path: Path) -> None:
    await new_repo(tmp_path)
    with pytest.raises(RepositoryError, match="already exists"):
        await new_repo(tmp_path)


async def test_open_missing(tmp_path: Path) -> None:
    with pytest.raises(RepositoryError, match="no repository"):
        await Repository.open(FilesystemBackend(tmp_path), PASS)


async def test_dedup_same_content_stored_once(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    a = await repo.put_content(b"attachment" * 1000)
    b = await repo.put_content(b"attachment" * 1000)
    await repo.flush()
    assert a == b
    assert repo.stats().blobs == 1


async def test_chunking_streams_and_dedups_chunks(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path, chunk_size=1024, pack_size=4096)
    payload = os.urandom(5000)

    async def stream():  # uneven piece sizes, like a network download
        for i in range(0, len(payload), 333):
            yield payload[i : i + 333]

    ref = await repo.put_content(stream())
    await repo.flush()
    assert len(ref.blobs) == 5  # 4 full chunks + 1 partial
    assert ref.size == 5000
    assert b"".join([c async for c in repo.get_content(ref)]) == payload
    assert repo.stats().packs >= 2  # pack_size forced a mid-stream flush

    # Changing only the last chunk re-stores only that chunk.
    before = repo.stats().blobs
    await repo.put_content(payload[:4096] + b"different tail")
    await repo.flush()
    assert repo.stats().blobs == before + 1


async def test_empty_content(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    ref = await repo.put_content(b"")
    assert ref.size == 0
    assert b"".join([c async for c in repo.get_content(ref)]) == b""


async def test_read_before_flush(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    ref = await repo.put_content(b"pending data")
    assert b"".join([c async for c in repo.get_content(ref)]) == b"pending data"


async def test_compression_and_encryption(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    secret = b"TOP-SECRET-MAILBOX-CONTENT " * 2000
    await repo.put_content(secret)
    await repo.flush()
    stats = repo.stats()
    assert stats.stored_bytes < stats.raw_bytes / 10  # compressed
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert b"TOP-SECRET" not in f.read_bytes()  # encrypted


async def test_incompressible_kept_raw(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    data = os.urandom(10_000)
    ref = await repo.put_content(data)
    await repo.flush()
    assert b"".join([c async for c in repo.get_content(ref)]) == data
    assert repo.stats().stored_bytes < len(data) + 64


async def test_tamper_detected(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    ref = await repo.put_content(b"important" * 100)
    await repo.flush()
    pack = next((tmp_path / "packs").rglob("*"))
    if pack.is_dir():
        pack = next(pack.iterdir())
    raw = bytearray(pack.read_bytes())
    raw[20] ^= 0xFF
    pack.write_bytes(bytes(raw))

    fresh = await Repository.open(FilesystemBackend(tmp_path), PASS)
    with pytest.raises(RepositoryError, match="tampered"):
        await fresh.get_blob(ref.blobs[0])
    assert await fresh.check(read_data=True)


async def test_check_healthy_and_missing_pack(tmp_path: Path) -> None:
    repo = await new_repo(tmp_path)
    await repo.put_content(b"x" * 100)
    await repo.flush()
    assert await repo.check(read_data=True) == []
    for p in (tmp_path / "packs").rglob("*"):
        if p.is_file():
            p.unlink()
    assert any("missing pack" in p for p in await repo.check())


async def test_other_process_writes_visible_after_reload(tmp_path: Path) -> None:
    a = await new_repo(tmp_path)
    b = await Repository.open(FilesystemBackend(tmp_path), PASS)
    ref = await b.put_content(b"from worker b")
    await b.flush()
    assert not a.has_blob(ref.blobs[0])
    await a.reload_index()
    assert a.has_blob(ref.blobs[0])


def test_content_ref_json() -> None:
    ref = ContentRef(("a", "b"), 10)
    assert ContentRef.from_json(ref.to_json()) == ref


@pytest.mark.parametrize("key", ["", "/abs", "../x", "a/../b", "a//b", "a/./b", "a b"])
def test_invalid_keys(key: str) -> None:
    with pytest.raises(ValueError):
        validate_key(key)


async def test_parallel_writes_from_many_threads(tmp_path: Path) -> None:
    """Sealing runs in worker threads; zstd contexts must not be shared."""
    import asyncio
    import os
    from concurrent.futures import ThreadPoolExecutor

    repo = await new_repo(tmp_path)
    # Large, compressible, distinct blobs sealed from many threads at once.
    datas = [(os.urandom(256) * 4000)[: 1 << 20] for _ in range(48)]
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(16) as pool:
        sealed = await asyncio.gather(
            *(loop.run_in_executor(pool, repo._seal, str(i), d) for i, d in enumerate(datas))
        )
        opened = await asyncio.gather(
            *(
                loop.run_in_executor(pool, repo._open_sealed, str(i), s)
                for i, s in enumerate(sealed)
            )
        )
    assert opened == datas


class FailingIndex(FilesystemBackend):
    """Fails the next index write once."""

    fail = True

    async def put(self, key: str, data: bytes, *, overwrite: bool = False) -> None:
        if key.startswith("index/") and self.fail:
            self.fail = False
            raise OSError("disk full")
        await super().put(key, data, overwrite=overwrite)


async def test_failed_flush_keeps_pending_data_for_retry(tmp_path: Path) -> None:
    await new_repo(tmp_path)
    backend = FailingIndex(tmp_path)
    repo = await Repository.open(backend, PASS)
    ref = await repo.put_content(b"precious")
    with pytest.raises(OSError):
        await repo.flush()
    assert list((tmp_path / "packs").rglob("*")) == [] or all(
        p.is_dir() for p in (tmp_path / "packs").rglob("*")
    )  # the pack without an index was removed
    await repo.flush()  # the retry writes it all
    again = await Repository.open(FilesystemBackend(tmp_path), PASS)
    assert b"".join([c async for c in again.get_content(ref)]) == b"precious"


class SlowIndex(FilesystemBackend):
    """Holds index writes until released, like a write still running in a thread."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def put(self, key: str, data: bytes, *, overwrite: bool = False) -> None:
        if key.startswith("index/"):
            self.started.set()
            await self.release.wait()
        await super().put(key, data, overwrite=overwrite)


async def test_cancelled_flush_leaves_pack_and_index_together(tmp_path: Path) -> None:
    await new_repo(tmp_path)
    backend = SlowIndex(tmp_path)
    repo = await Repository.open(backend, PASS)
    ref = await repo.put_content(b"precious")
    flush = asyncio.create_task(repo.flush())
    await backend.started.wait()
    flush.cancel()
    await asyncio.sleep(0)
    backend.release.set()  # the index write finishes after the cancel
    with pytest.raises(asyncio.CancelledError):
        await flush
    assert repo.has_blob(ref.blobs[0])
    await repo.flush()  # nothing left to write
    again = await Repository.open(FilesystemBackend(tmp_path), PASS)
    assert await again.check(read_data=True) == []
    assert b"".join([c async for c in again.get_content(ref)]) == b"precious"
    assert len(list((tmp_path / "index").iterdir())) == 1


async def test_catalog_generation(tmp_path: Path) -> None:
    from mailsafehouse.core.generation import mark_connected

    repo = await new_repo(tmp_path)
    assert await repo.read_generation() == 0
    await mark_connected(repo)  # empty: nothing unknown to protect
    assert await repo.read_generation() == 0
    await repo.put_content(b"x")
    await repo.flush()
    await mark_connected(repo)
    assert await repo.read_generation() == 1
    await repo.write_generation(7)
    assert await (await Repository.open(FilesystemBackend(tmp_path), PASS)).read_generation() == 7
    # Two writers finishing out of order: the highest number stays.
    await repo.write_generation(9)
    await repo.write_generation(8)
    assert await repo.read_generation() == 9
    await repo.write_generation(10)
    assert sorted(p.name for p in (tmp_path / "generation").iterdir()) == ["00000000000000000010"]
