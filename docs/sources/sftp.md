# SFTP

<!-- service: sftp -->

`File` and `Folder` read `sftp://` locations from an SSH file server. Many
producers deliver files to an SFTP server, often one that is reached through
a jump host. A run copies the files it reads, checks the copy, and records the
SHA-256 of each file, so the record shows exactly which bytes the run
checked.

Install the extra for SFTP, with pip or uv:

```bash
pip install "quollara[sftp]"
uv add "quollara[sftp]"
```

## Connect to an SFTP server

Quollara connects with paramiko, as `ssh` does. The connection needs these
settings.

| Setting | What it is | From the SSH setup of the machine | As a parameter |
| --- | --- | --- | --- |
| Host and port | The address of the server. The port is 22 by default. | The location: `sftp://user@host:port/path` | `client.connect(host, port=)` |
| User | The account on the server. | The location | `username=` |
| Key | The private key that the server accepts for the user. | The SSH agent, or a key in `~/.ssh`, such as `~/.ssh/id_ed25519` | `pkey=` or `key_filename=` |
| Known hosts | The public key of the server. Verify it with the owner of the server before you add it. | `~/.ssh/known_hosts` | `client.load_host_keys(path)` |
| Jump host | A server that reaches the SFTP server for you. | Not used: Quollara does not read `~/.ssh/config` | `sock=`, a channel through the jump host |

A server whose key is not in the known hosts is refused. Quollara never
accepts an unknown key, because a changed key can mean that another machine
answers in place of the server.

You can provide these settings in two ways: use the SSH setup of the
machine, or pass them as parameters.

### Choose how to provide the settings

Use the SSH setup of the machine when it has a key and the known hosts for
the server. Pass the settings as parameters when the SSH setup does not
apply: for example, when your code reads the key from a secret store, or when
the server is reached through a jump host.

### Use the SSH setup of the machine

1. Put the key in `~/.ssh`, or add it to the SSH agent.
2. Add the server's key to `~/.ssh/known_hosts`, after you verify its
   fingerprint with the owner of the server.

    ```bash
    ssh-keyscan -p 2200 127.0.0.1 >> ~/.ssh/known_hosts
    ```

3. Run the suite. The location holds the user, the host and the port.

    ```python
    import quollara as qa
    from quollara.runtimes.polars import PolarsRuntime

    prices = qa.sources.File(
        "sftp://acme@127.0.0.1:2200/outbound/prices_20261112.csv"
    )
    suite = qa.Suite(
        "daily_prices",
        dataset=prices,
        checks=[qa.rules.NotNull("price")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    check = result.checks[0]
    print(f"Run status:  {result.status.value}")
    print(f"Check:       {check.check_id}, {check.status.value}")
    print(f"Message:     {check.message}")
    print(f"Location:    {result.source.files[0].location}")
    ```

    ```text
    Run status:  failed
    Check:       not_null:price, failed
    Message:     1 of 3 rows is missing price
    Location:    sftp://acme@127.0.0.1:2200/outbound/prices_20261112.csv
    ```

### Pass the settings as parameters

1. Write a function that connects to the server and returns an SFTP client.
   In this example, `read_secret` stands for your secret store's client.
   Replace it with your own client, such as Vault or AWS Secrets Manager.
2. Pass the function to `sftp_filesystem`, and pass the result to the source
   with `filesystem=`.

```python
import io
import os

import paramiko
from quollara.sources.stores import sftp_filesystem


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your secret store's client."""
    return os.environ[name]


def vendor_key() -> paramiko.PKey:
    """Returns the private key the vendor's server accepts."""
    text = read_secret("VENDOR_SFTP_KEY")
    return paramiko.Ed25519Key.from_private_key(io.StringIO(text))


def connect_to_vendor() -> paramiko.SFTPClient:
    """Connects to the vendor's server with the key from the secret store."""
    client = paramiko.SSHClient()
    client.load_host_keys(os.environ["VENDOR_KNOWN_HOSTS"])
    client.connect(
        "127.0.0.1",
        port=2200,
        username="acme",
        pkey=vendor_key(),
        allow_agent=False,
        look_for_keys=False,
    )
    return client.open_sftp()


prices = qa.sources.File(
    "sftp://127.0.0.1:2200/outbound/prices_20261112.csv",
    filesystem=sftp_filesystem(connect_to_vendor),
)
suite = qa.Suite(
    "daily_prices",
    dataset=prices,
    checks=[qa.rules.NotNull("price")],
)
result = qa.run(suite, runtime=PolarsRuntime())
record = qa.report.to_json(result)
print(f"Run status:     {result.status.value}")
print(f"Location:       {result.source.files[0].location}")
print(f"Key in record:  {read_secret('VENDOR_SFTP_KEY') in record}")
```

```text
Run status:     failed
Location:       sftp://127.0.0.1:2200/outbound/prices_20261112.csv
Key in record:  False
```

`allow_agent=False` and `look_for_keys=False` make the client use only the
key you pass. Use the class of your key's type, such as `paramiko.RSAKey` for
an RSA key. Quollara calls the function once, when the filesystem is first
used, and closes the connection when the filesystem is no longer used.

### Connect through a jump host

When the SFTP server is reachable only from a jump host, connect to the jump
host first. Then open a channel through it to the SFTP server, and connect to
the server over that channel with `sock=`. The jump host must allow
forwarding to the server.

```python
def connect_through_jump_host() -> paramiko.SFTPClient:
    """Connects to the vendor's server through the jump host."""
    jump = paramiko.SSHClient()
    jump.load_host_keys(os.environ["VENDOR_KNOWN_HOSTS"])
    jump.connect(
        "127.0.0.1",
        port=2201,
        username="acme",
        pkey=vendor_key(),
        allow_agent=False,
        look_for_keys=False,
    )
    channel = jump.get_transport().open_channel(
        "direct-tcpip",
        ("sftp.vendor.internal", 22),
        ("", 0),
    )
    client = paramiko.SSHClient()
    client.load_host_keys(os.environ["VENDOR_KNOWN_HOSTS"])
    client.connect(
        "sftp.vendor.internal",
        username="acme",
        pkey=vendor_key(),
        sock=channel,
        allow_agent=False,
        look_for_keys=False,
    )
    return client.open_sftp()


prices = qa.sources.File(
    "sftp://sftp.vendor.internal/outbound/prices_20261112.csv",
    filesystem=sftp_filesystem(connect_through_jump_host),
)
suite = qa.Suite(
    "daily_prices",
    dataset=prices,
    checks=[qa.rules.NotNull("price")],
)
result = qa.run(suite, runtime=PolarsRuntime())
check = result.checks[0]
print(f"Run status:  {result.status.value}")
print(f"Check:       {check.check_id}, {check.status.value}")
print(f"Location:    {result.source.files[0].location}")
```

```text
Run status:  failed
Check:       not_null:price, failed
Location:    sftp://sftp.vendor.internal/outbound/prices_20261112.csv
```

The jump host and the SFTP server each have their own key in the known
hosts. The SFTP server's key is under the name you connect to through the
channel, here `sftp.vendor.internal`.

### When the server's key is not known

If the client does not know the server's key, the connection is refused.
`qa.run` does not raise an exception: the run stops before the checks and
records the reason.

```python
def connect_without_known_hosts() -> paramiko.SFTPClient:
    """Connects with no known hosts, so the server's key is unknown."""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(
        "127.0.0.1",
        port=2200,
        username="acme",
        pkey=vendor_key(),
        allow_agent=False,
        look_for_keys=False,
    )
    return client.open_sftp()


prices = qa.sources.File(
    "sftp://127.0.0.1:2200/outbound/prices_20261112.csv",
    filesystem=sftp_filesystem(connect_without_known_hosts),
)
suite = qa.Suite(
    "daily_prices",
    dataset=prices,
    checks=[qa.rules.NotNull("price")],
)
result = qa.run(suite, runtime=PolarsRuntime())
print(f"Run status:    {result.status.value}")
print(f"Error:         {result.error.type.value}")
print(f"Message:       {result.error.message}")
print(f"Check status:  {result.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'prices_20261112.csv': sftp://127.0.0.1:2200/outbound/prices_20261112.csv: could not read: the server's host key is not in known_hosts. Add the server's key to ~/.ssh/known_hosts, after checking it, as ssh does on a first connection. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

Verify the server's key with its owner, add it to the known hosts, then run
the suite again.

## Check a dated delivery

When a producer writes one file for each day, read the folder with a layout
that takes the date from the file names, and check the delivery of one day.

```python
from datetime import date

outbound = qa.sources.Folder(
    "sftp://acme@127.0.0.1:2200/outbound/",
    format="csv",
    layout=qa.layouts.Names("prices_{file_date:%Y%m%d}.csv"),
)
runs = {}
for day in (date(2026, 11, 12), date(2026, 11, 13)):
    suite = qa.Suite(
        "daily_prices",
        dataset=outbound,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=day)
        ),
        checks=[qa.rules.NotNull("price")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    runs[day] = result
    step = result.delivery.availability
    print(day)
    print(f"  Availability:  {step.status.value}")
    print(f"  Reason:        {step.reason}")
    print(f"  Rows:          {result.row_count}")
```

```text
2026-11-12
  Availability:  passed
  Reason:        None
  Rows:          3
2026-11-13
  Availability:  failed
  Reason:        file_missing
  Rows:          None
```

A day with no file fails availability, and no check runs. See
[Deliveries](../deliveries/README.md) for the steps of a delivery, and
[Folders](folders.md) for layouts.

## What the record keeps

For each file it read, the result keeps the location, the size, the time the
server reports it was last written, and its SHA-256.

```python
for file in runs[date(2026, 11, 12)].source.files:
    print(f"File:           {file.location}")
    print(f"  Size:         {file.size} bytes")
    print(f"  Written at:   {file.modified_at.isoformat()}")
    print(f"  SHA-256:      {file.sha256}")
```

```text
File:           sftp://acme@127.0.0.1:2200/outbound/prices_20261112.csv
  Size:         33 bytes
  Written at:   2026-12-07T00:18:02+00:00
  SHA-256:      b5af0cb1b9557ea630eedce23f7ddc3456831bc8f9ba72e5236452caef8b2680
```

A location that holds a password, such as `sftp://acme:secret@host/...`, is
refused with a `ValueError`, because records keep locations. Use a key
instead.

To read from a storage service that is not S3, Google Cloud Storage or SFTP,
see [Add a storage service](storage-services.md).
