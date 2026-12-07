"""A real HTTP server on localhost, serving responses that tests define."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass(frozen=True)
class Response:
    """What the server sends for one request.

    Attributes:
        body: The full body; its length is sent as Content-Length, unless
            the body is chunked.
        status: The HTTP status code.
        headers: Extra headers, such as Last-Modified.
        cut_after: Send only this many bytes of the body, then close the
            connection, as a server failing mid-download would.
        chunked: Send the body in chunked encoding, without its length, as a
            server streaming it would.
        head_status: The status a ``HEAD`` request gets instead of
            ``status``, as for a server that does not answer ``HEAD``.
    """

    body: bytes = b""
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)
    cut_after: int | None = None
    chunked: bool = False
    head_status: int | None = None


type Route = Response | Callable[[str], Response]
"""A fixed response, or a function of the request's path and query."""


class LocalWebServer:
    """Serves routes over real HTTP on 127.0.0.1, on a free port."""

    def __init__(self, port: int = 0) -> None:
        """Starts serving.

        Args:
            port: The port to listen on, or 0 for a free one.
        """
        self.routes: dict[str, Route] = {}
        self.requests: list[str] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        # A short poll interval lets close() return quickly.
        serve = partial(self._server.serve_forever, poll_interval=0.01)
        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()

    def url(self, path: str) -> str:
        """Returns the URL of a path on this server."""
        host, port = self._server.server_address[:2]
        return f"http://{host!s}:{port}{path}"

    def serve(self, path: str, route: Route) -> str:
        """Serves a route at a path, and returns its URL."""
        self.routes[path] = route
        return self.url(path)

    def close(self) -> None:
        """Stops the server."""
        self._server.shutdown()
        self._server.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        site = self

        class Handler(BaseHTTPRequestHandler):
            def _response(self) -> Response:
                route = site.routes.get(self.path.partition("?")[0])
                if route is None:
                    return Response(b"not found", status=404)
                return route if isinstance(route, Response) else route(self.path)

            def do_HEAD(self) -> None:
                site.requests.append(f"HEAD {self.path}")
                response = self._response()
                self.send_response(response.head_status or response.status)
                self.send_header("Content-Length", str(len(response.body)))
                for name, value in response.headers.items():
                    self.send_header(name, value)
                self.end_headers()

            def do_GET(self) -> None:
                site.requests.append(self.path)
                response = self._response()
                self.send_response(response.status)
                if response.chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Content-Length", str(len(response.body)))
                for name, value in response.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                body = response.body[: response.cut_after]
                if not response.chunked:
                    self.wfile.write(body)
                    return
                self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                if response.cut_after is None:
                    self.wfile.write(b"0\r\n\r\n")

            def log_message(self, format: str, *args: object) -> None:
                pass

        return Handler
