import ssl
import urllib.request
from typing import Any

_HTTPS_PREFIX = "https://"


def _not_https_url(url: str) -> ValueError:
    return ValueError(f"Only https URLs are opened: {url!r}")


def require_https(url: str) -> str:
    if url[: len(_HTTPS_PREFIX)].lower() != _HTTPS_PREFIX:
        raise _not_https_url(url)
    return url


def https_request(
    url: str,
    *,
    method: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> urllib.request.Request:
    address = require_https(url)[len(_HTTPS_PREFIX) :]
    return urllib.request.Request(
        f"https://{address}",
        data=data,
        headers=headers or {},
        method=method,
    )


def https_opener(context: ssl.SSLContext) -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    handlers: tuple[Any, ...] = (
        urllib.request.ProxyHandler(),
        urllib.request.UnknownHandler(),
        urllib.request.HTTPSHandler(context=context),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
    )
    for handler in handlers:
        opener.add_handler(handler)
    return opener
