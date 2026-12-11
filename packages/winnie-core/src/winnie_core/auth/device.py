"""Turn a stored User-Agent into a label an operator can recognise.

A browser or app sends a long, version-heavy string; the session list needs
"Chrome on Windows", not the whole thing. This is display text only: unknown
clients fall back to a generic label rather than an empty cell, and the raw
string stays available for a closer look. Nothing here is trusted input for
authorization.
"""

from __future__ import annotations

# Order matters: Edge, Opera and Chrome all contain "Safari/", and every
# Chromium browser contains "Chrome/".
_BROWSERS = (
    ("Edg/", "Edge"),
    ("EdgiOS/", "Edge"),
    ("EdgA/", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser/", "Samsung Internet"),
    ("CriOS/", "Chrome"),
    ("FxiOS/", "Firefox"),
    ("Chrome/", "Chrome"),
    ("Firefox/", "Firefox"),
    ("Safari/", "Safari"),
)

# Non-browser clients that still open sessions: the Android apps, Python
# scripts and command-line tools. Their version number says nothing useful.
_CLIENTS = (
    ("okhttp", "Android app"),
    ("python-requests", "Python client"),
    ("python-httpx", "Python client"),
    ("httpx", "Python client"),
    ("curl/", "curl"),
    ("wget/", "wget"),
    ("Go-http-client", "Go client"),
)


def _operating_system(user_agent: str) -> str:
    if "iPhone" in user_agent or "iPad" in user_agent or "iPod" in user_agent:
        return "iOS"
    if "Android" in user_agent:
        return "Android"
    if "Windows" in user_agent:
        return "Windows"
    if "CrOS" in user_agent:
        return "ChromeOS"
    if "Mac OS X" in user_agent or "Macintosh" in user_agent:
        return "macOS"
    if "Linux" in user_agent:
        return "Linux"
    return ""


def describe_device(user_agent: str | None) -> str:
    """A short label such as ``Chrome on macOS``; never raises."""
    if not user_agent:
        return "Unknown device"
    lowered = user_agent.lower()

    for marker, client in _CLIENTS:
        if marker.lower() in lowered:
            if client == "Android app" and "android" not in lowered:
                return "Mobile app"
            return client

    client = ""
    for marker, name in _BROWSERS:
        if marker in user_agent:
            client = name
            break
    system = _operating_system(user_agent)

    if client and system:
        return f"{client} on {system}"
    if client:
        return client
    if system:
        return f"Unknown client on {system}"
    return "Unknown device"
