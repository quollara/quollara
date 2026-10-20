"""A local S3 server (moto), for destinations that write to object storage."""

from __future__ import annotations

import uuid

import pyarrow.fs as pafs
from moto.server import ThreadedMotoServer


class LocalS3:
    """An S3-compatible server on localhost, with a new bucket per test."""

    def __init__(self) -> None:
        self._server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
        self._server.start()
        host, port = self._server.get_host_and_port()
        self.endpoint = f"{host}:{port}"
        self.filesystem = pafs.S3FileSystem(
            access_key="testing",
            secret_key="testing",
            region="us-east-1",
            scheme="http",
            endpoint_override=self.endpoint,
            allow_bucket_creation=True,
        )

    @property
    def environment(self) -> dict[str, str]:
        """The variables that point s3:// URIs at this server."""
        return {
            "AWS_ENDPOINT_URL": f"http://{self.endpoint}",
            "AWS_ACCESS_KEY_ID": "testing",
            "AWS_SECRET_ACCESS_KEY": "testing",
            "AWS_DEFAULT_REGION": "us-east-1",
        }

    def new_bucket(self) -> str:
        """Creates an empty bucket and returns its name."""
        name = f"bucket-{uuid.uuid4().hex[:12]}"
        self.filesystem.create_dir(name)
        return name

    def stop(self) -> None:
        """Stops the server."""
        self._server.stop()
