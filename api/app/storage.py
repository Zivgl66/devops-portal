"""Where attachment bytes live: a local directory (a volume / PVC) or an S3-compatible bucket.

Uploads and downloads always go through the API, so access checks stay in one place and the
browser never needs to reach the bucket.
"""

import asyncio
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import BinaryIO, Protocol

from app.config import Settings

CHUNK = 64 * 1024


class Storage(Protocol):
    async def put(self, key: str, data: BinaryIO, content_type: str) -> None: ...
    def stream(self, key: str) -> AsyncIterator[bytes]: ...
    async def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("storage key escapes the storage root")
        return path

    async def put(self, key: str, data: BinaryIO, content_type: str) -> None:
        path = self._path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as out:
                shutil.copyfileobj(data, out, CHUNK)

        await asyncio.to_thread(write)

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        path = self._path(key)
        f = await asyncio.to_thread(path.open, "rb")
        try:
            while chunk := await asyncio.to_thread(f.read, CHUNK):
                yield chunk
        finally:
            f.close()

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, True)


class S3Storage:
    def __init__(self, bucket: str, prefix: str, region: str, endpoint_url: str = "") -> None:
        import boto3  # only needed when S3 is configured

        self.bucket = bucket
        self.prefix = prefix
        self.client = boto3.client("s3", region_name=region, endpoint_url=endpoint_url or None)

    async def put(self, key: str, data: BinaryIO, content_type: str) -> None:
        await asyncio.to_thread(
            self.client.upload_fileobj,
            data,
            self.bucket,
            self.prefix + key,
            ExtraArgs={"ContentType": content_type},
        )

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        obj = await asyncio.to_thread(
            self.client.get_object, Bucket=self.bucket, Key=self.prefix + key
        )
        body = obj["Body"]
        try:
            while chunk := await asyncio.to_thread(body.read, CHUNK):
                yield chunk
        finally:
            body.close()

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(
            self.client.delete_object, Bucket=self.bucket, Key=self.prefix + key
        )


def make_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "s3":
        if not settings.s3_bucket:
            raise ValueError("PORTAL_S3_BUCKET is required when PORTAL_STORAGE_BACKEND=s3")
        return S3Storage(
            settings.s3_bucket, settings.s3_prefix, settings.aws_region, settings.s3_endpoint_url
        )
    return LocalStorage(settings.storage_local_path)


# Which files people may attach, and the type we serve them back as (never trust the browser's).
ALLOWED_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".log": "text/plain",
    ".md": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".yaml": "text/plain",
    ".yml": "text/plain",
    ".xml": "text/plain",
    ".har": "application/json",
    ".zip": "application/zip",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
