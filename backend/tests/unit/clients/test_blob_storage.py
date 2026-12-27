"""Vercel Blob object storage tests."""

import os
from types import SimpleNamespace
from typing import TYPE_CHECKING

from vercel.blob import BlobNotFoundError

from app.clients.blob_storage import VercelBlobClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from pytest_mock import MockerFixture


def _async_items(items: list[SimpleNamespace]) -> AsyncIterator[SimpleNamespace]:
    async def gen() -> AsyncIterator[SimpleNamespace]:
        for item in items:
            yield item

    return gen()


async def test_vercel_lists_all_pages_with_maximum_page_size(mocker: MockerFixture) -> None:
    query_blobs = mocker.patch(
        "app.clients.blob_storage.blob.query_blobs",
        return_value=_async_items(
            [
                SimpleNamespace(pathname="repo/one.pack"),
                SimpleNamespace(pathname="repo/one.idx"),
            ]
        ),
    )
    client = VercelBlobClient()
    assert await client.list_keys("repo/") == ["repo/one.pack", "repo/one.idx"]
    query_blobs.assert_called_once_with(prefix="repo/", page_size=1000)


async def test_vercel_pack_uploads_use_long_cache_lifetime_and_cached_reads(mocker: MockerFixture) -> None:
    put_blob = mocker.patch("app.clients.blob_storage.blob.put_blob", new=mocker.AsyncMock())
    get_blob = mocker.patch(
        "app.clients.blob_storage.blob.get_blob",
        new=mocker.AsyncMock(return_value=SimpleNamespace(body=b"pack")),
    )
    client = VercelBlobClient(access="private")
    await client.put("repo/packs/hash.pack", b"pack")
    assert put_blob.await_args.kwargs["cache_control_max_age"] == 31536000
    assert put_blob.await_args.kwargs["access"] == "private"
    assert put_blob.await_args.kwargs["add_random_suffix"] is False
    assert await client.get("repo/packs/hash.pack") == b"pack"
    get_blob.assert_awaited_once_with("repo/packs/hash.pack", access="private")


async def test_vercel_get_returns_none_for_missing_blob(mocker: MockerFixture) -> None:
    mocker.patch(
        "app.clients.blob_storage.blob.get_blob",
        new=mocker.AsyncMock(side_effect=BlobNotFoundError()),
    )
    client = VercelBlobClient()
    assert await client.get("repo/missing.pack") is None


def test_vercel_client_exports_store_id_for_oidc(mocker: MockerFixture) -> None:
    mocker.patch.dict(os.environ, {}, clear=True)
    VercelBlobClient(store_id="store_123")
    assert os.environ["BLOB_STORE_ID"] == "store_123"
