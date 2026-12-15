"""A small CalDAV client: enough of RFC 4791 for one dedicated collection.

Only the operations this bridge needs are implemented: discover the
collection, create it, list resources with ETags, GET, conditional PUT and
DELETE. It speaks HTTP directly (``urllib``) so the dependency set stays small;
the server is a local Radicale, not a general-purpose CalDAV endpoint.
"""

from __future__ import annotations

import base64
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from defusedxml import ElementTree

DAV = "DAV:"
CALDAV = "urn:ietf:params:xml:ns:caldav"

PROPFIND_BODY = b"""<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:">
  <d:prop><d:getetag/><d:resourcetype/></d:prop>
</d:propfind>
"""


class CalDAVError(RuntimeError):
    """The collection cannot be used."""


class CalDAVAuthError(CalDAVError):
    """Credentials were rejected."""


class CalDAVNotFound(CalDAVError):
    """A resource is gone."""


class CalDAVConflict(CalDAVError):
    """A conditional write lost a race (HTTP 412)."""


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def etag(self) -> str:
        # HTTP sends an entity tag quoted; keep the bare value internally so a
        # caller never has to know which side added the quotes.
        return self.headers.get("etag", "").strip('"')


def _quoted(etag: str) -> str:
    """One pair of quotes around the bare value, whatever the caller holds."""
    return '"' + etag.strip('"') + '"'


class CalDAVClient:
    def __init__(self, base_url: str, collection: str, username: str, password: str, *, timeout: float = 20.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.collection = collection if collection.endswith("/") else collection + "/"
        self.username = username
        self.password = password
        self.timeout = timeout
        parsed = urllib.parse.urlsplit(self.base_url)
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self._auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()

    # ------------------------------------------------------------------ URLs

    @property
    def collection_url(self) -> str:
        return self.origin + self.collection

    def _url(self, href: str) -> str:
        href = href.strip()
        if href.startswith("http://") or href.startswith("https://"):
            return href
        if href.startswith("/"):
            return self.origin + href
        return self.collection_url + href

    def _href(self, href: str) -> str:
        parsed = urllib.parse.urlsplit(href)
        path = parsed.path or href
        return urllib.parse.unquote(path)

    # --------------------------------------------------------------- requests

    def _request(
        self,
        method: str,
        href: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        url = self._url(href)
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", self._auth)
        request.add_header("User-Agent", "winnie-calendar-sync/0.1")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return Response(
                    status=response.status,
                    headers={key.lower(): value for key, value in response.headers.items()},
                    body=response.read(),
                )
        except urllib.error.HTTPError as exc:
            status = exc.code
            payload = exc.read()
            if status in (401, 403):
                raise CalDAVAuthError(f"{method} {href}: HTTP {status}") from exc
            if status == 404:
                raise CalDAVNotFound(f"{method} {href}: not found") from exc
            if status == 412:
                raise CalDAVConflict(f"{method} {href}: precondition failed") from exc
            raise CalDAVError(f"{method} {href}: HTTP {status} {payload[:200]!r}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CalDAVError(f"{method} {href}: {exc}") from exc

    # --------------------------------------------------------------- calendar

    def ensure_collection(self, display_name: str = "WLB 计划") -> None:
        """Verify the collection exists; create it when it is missing."""
        body = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>'
        )
        try:
            self._request("PROPFIND", self.collection, body=body, headers={"Depth": "0", "Content-Type": "application/xml"})
            return
        except CalDAVNotFound:
            pass
        payload = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:set><d:prop>"
            f"<d:displayname>{_xml_escape(display_name)}</d:displayname>"
            '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
            "</d:prop></d:set></c:mkcalendar>"
        ).encode()
        response = self._request(
            "MKCALENDAR",
            self.collection,
            body=payload,
            headers={"Content-Type": "application/xml"},
        )
        if response.status not in (200, 201):
            raise CalDAVError(f"cannot create {self.collection}: HTTP {response.status}")

    def list_resources(self) -> dict[str, str]:
        """Return ``{href: etag}`` for every calendar resource.

        A full listing is deliberate: the collection is small, and it makes a
        missed resource or a deleted one unambiguous, unlike an incremental
        token whose history may have expired.
        """
        response = self._request(
            "PROPFIND",
            self.collection,
            body=PROPFIND_BODY,
            headers={"Depth": "1", "Content-Type": "application/xml"},
        )
        if response.status != 207:
            raise CalDAVError(f"PROPFIND returned {response.status}")
        try:
            root = ElementTree.fromstring(response.body)
        except ElementTree.ParseError as exc:
            raise CalDAVError(f"cannot parse the PROPFIND response: {exc}") from exc
        resources: dict[str, str] = {}
        for node in root.findall(f"{{{DAV}}}response"):
            href_node = node.find(f"{{{DAV}}}href")
            if href_node is None or not href_node.text:
                continue
            href = self._href(href_node.text)
            prop = node.find(f"{{{DAV}}}propstat/{{{DAV}}}prop")
            if prop is None:
                continue
            resource_type = prop.find(f"{{{DAV}}}resourcetype")
            if resource_type is not None and resource_type.find(f"{{{DAV}}}collection") is not None:
                continue
            etag_node = prop.find(f"{{{DAV}}}getetag")
            resources[href] = (etag_node.text or "").strip('"') if etag_node is not None else ""
        return resources

    def get(self, href: str) -> tuple[bytes, str]:
        response = self._request("GET", href)
        if response.status != 200:
            raise CalDAVError(f"GET {href} returned {response.status}")
        return response.body, response.etag

    def put(
        self,
        href: str,
        data: bytes,
        *,
        etag: str | None = None,
        create: bool = False,
        content_type: str = "text/calendar; charset=utf-8",
    ) -> tuple[int, str]:
        headers = {"Content-Type": content_type}
        if etag is not None:
            headers["If-Match"] = _quoted(etag)
        elif create:
            headers["If-None-Match"] = "*"
        response = self._request("PUT", href, body=data, headers=headers)
        if response.status not in (200, 201, 204):
            raise CalDAVError(f"PUT {href} returned {response.status}")
        return response.status, response.etag

    def delete(self, href: str, *, etag: str | None = None) -> None:
        headers = {"If-Match": _quoted(etag)} if etag else {}
        try:
            response = self._request("DELETE", href, headers=headers)
        except CalDAVNotFound:
            return
        if response.status not in (200, 204):
            raise CalDAVError(f"DELETE {href} returned {response.status}")

    def health(self) -> bool:
        try:
            self._request(
                "PROPFIND",
                self.collection,
                body=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>',
                headers={"Depth": "0", "Content-Type": "application/xml"},
            )
            return True
        except CalDAVError:
            return False


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
