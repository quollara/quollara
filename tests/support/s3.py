"""Local S3 servers (moto), for tests and pages that read or write S3."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import time
import uuid

import boto3  # type: ignore[import-untyped]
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


class KeyCheckingS3:
    """A local S3 server, in its own process, that refuses a wrong key.

    moto checks keys only when told to before it starts, for its whole
    process, so this server runs apart from ``LocalS3``. It holds one user,
    whose key may do anything in S3.

    Attributes:
        endpoint: The server's address, such as ``http://127.0.0.1:5000``.
        access_key: The ID of the user's key.
        secret_key: The secret of the user's key.
        filesystem: An Arrow filesystem on the server, with the user's key.
    """

    # The requests that make the user, its key and its policy are let in
    # without a key; every later request needs one.
    _SETUP_REQUESTS = 3

    def __init__(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.endpoint = f"http://127.0.0.1:{port}"
        environment = {
            **os.environ,
            "INITIAL_NO_AUTH_ACTION_COUNT": str(self._SETUP_REQUESTS),
        }
        self._process = subprocess.Popen(
            [sys.executable, "-m", "moto.server", "-H", "127.0.0.1", "-p", str(port)],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self._wait_until_listening(port)
            self.access_key, self.secret_key = self._create_user()
        except BaseException:
            self.stop()
            raise
        self.filesystem = pafs.S3FileSystem(
            access_key=self.access_key,
            secret_key=self.secret_key,
            region="us-east-1",
            endpoint_override=self.endpoint,
            allow_bucket_creation=True,
        )

    def _wait_until_listening(self, port: int) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise RuntimeError("the S3 server stopped while starting")
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return
            time.sleep(0.1)
        raise RuntimeError("the S3 server did not start within 30 seconds")

    def _create_user(self) -> tuple[str, str]:
        iam = boto3.client(
            "iam",
            endpoint_url=self.endpoint,
            region_name="us-east-1",
            aws_access_key_id="setup",
            aws_secret_access_key="setup",
        )
        iam.create_user(UserName="quality")
        key = iam.create_access_key(UserName="quality")["AccessKey"]
        iam.put_user_policy(
            UserName="quality",
            PolicyName="s3",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {"Effect": "Allow", "Action": "s3:*", "Resource": "*"}
                    ],
                }
            ),
        )
        return key["AccessKeyId"], key["SecretAccessKey"]

    def stop(self) -> None:
        """Stops the server."""
        self._process.terminate()
        self._process.wait(timeout=10)
