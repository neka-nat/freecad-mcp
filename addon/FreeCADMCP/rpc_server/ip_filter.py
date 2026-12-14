"""IP-filtered, optionally token-authenticated XML-RPC server and helpers.

The server also refuses requests a web page could have sent. The IP allowlist
cannot stop those: the browser runs on an allowed machine, so a malicious page
could otherwise call execute_code (CSRF, or DNS rebinding to read the reply).

Replies are made XML-safe: xmlrpc.client writes strings unescaped, so one
control character in script output (an ANSI colour code, a NUL) would make the
whole response unparseable for the client.
"""

import base64
import hmac
import ipaddress
import re
from email.message import Message
from socketserver import ThreadingMixIn
from typing import Any
from xmlrpc.client import Fault
from xmlrpc.server import SimpleXMLRPCRequestHandler, SimpleXMLRPCServer

import FreeCAD


_XML_MEDIA_TYPES = frozenset({"text/xml", "application/xml"})

# Characters XML 1.0 cannot represent, even as character references.
_XML_INVALID_RE = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")


def _escape_xml_invalid(match: "re.Match[str]") -> str:
    code = ord(match.group())
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def xml_safe(value: Any) -> Any:
    """Replace characters XML cannot carry with visible Python-style escapes.

    Recurses into the containers xmlrpc marshals (dict keys included); other
    values pass through unchanged.
    """
    if isinstance(value, str):
        return _XML_INVALID_RE.sub(_escape_xml_invalid, value)
    if isinstance(value, dict):
        return {xml_safe(k): xml_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [xml_safe(v) for v in value]
    return value


def _valid_port(port: str) -> bool:
    # Bound the conversion even on Python builds with no integer digit limit.
    digits = port.lstrip("0")
    return 1 <= len(digits) <= 5 and digits.isascii() and digits.isdigit() and int(digits) <= 65535


def _host_name(host_header: str) -> str:
    """Return the validated host of a Host header value, or '' if malformed."""
    host = host_header.strip().lower()
    if not host:
        return ""
    if host.startswith("["):  # IPv6 literal, e.g. [::1]:9875
        addr, sep, rest = host[1:].partition("]")
        if not sep or "%" in addr:
            return ""
        if rest and (not rest.startswith(":") or not _valid_port(rest[1:])):
            return ""
        try:
            ipaddress.IPv6Address(addr)
        except ValueError:
            return ""
        return addr
    if ":" in host:
        name, _, port = host.partition(":")
        if not _valid_port(port):
            return ""
    else:
        name = host
    if name == "localhost.":
        return "localhost"
    return name


def _is_loopback_name(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def browser_request_rejection(
    headers: Message, loopback_only: bool, *, require_host: bool = False
) -> tuple[int, str] | None:
    """Return ``(status, reason)`` for a request to refuse, or None to accept it.

    Browsers attach Origin to every POST, and can send an XML body to another
    origin only after a CORS preflight, which this server never answers.
    xmlrpc.client sends text/xml without Origin, so MCP clients are unaffected.
    The Host check stops DNS rebinding where it is decidable: a server bound to
    loopback is only ever addressed as localhost.
    """
    hosts = headers.get_all("Host") or []
    # Keep support for HTTP/1.0 clients that omit Host. HTTP/1.1 requires
    # exactly one Host field, regardless of the listener's bind address.
    if require_host and (len(hosts) != 1 or not hosts[0].strip()):
        return 400, "HTTP/1.1 requires exactly one non-empty Host header"
    if len(hosts) > 1:
        return 403, "multiple Host headers are not accepted"
    if headers.get_all("Origin"):
        return 403, "requests from web pages are not accepted"
    content_types = headers.get_all("Content-Type") or []
    if len(content_types) != 1:
        return 415, "XML-RPC requests must use Content-Type text/xml"
    media_type = content_types[0].split(";", 1)[0].strip().lower()
    if media_type not in _XML_MEDIA_TYPES:
        return 415, "XML-RPC requests must use Content-Type text/xml"
    if loopback_only and hosts and not _is_loopback_name(_host_name(hosts[0])):
        return 403, "the local RPC server only accepts requests addressed to localhost"
    return None


class BrowserGuardRequestHandler(SimpleXMLRPCRequestHandler):
    """Refuse requests a web page could have sent before they are dispatched."""

    def do_POST(self) -> None:
        rejection = browser_request_rejection(
            self.headers, self.server.loopback_only, require_host=self.request_version == "HTTP/1.1"
        )
        if rejection is None:
            super().do_POST()
            return
        status, reason = rejection
        FreeCAD.Console.PrintWarning(
            f"MCP RPC: Rejected request from {self.client_address[0]}: {reason}\n"
        )
        body = reason.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")  # the unread body must not be parsed as a request
        self.end_headers()
        self.wfile.write(body)


def authorization_ok(header_value: str, token: str) -> bool:
    """Check an ``Authorization`` header against the configured token.

    Accepts ``Bearer <token>`` and HTTP Basic (token in the password field,
    username ignored) so stdlib clients can use ``http://:token@host:port``
    URIs. Comparisons are constant-time.
    """
    if header_value.startswith("Bearer "):
        supplied = header_value[len("Bearer "):].strip()
        return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))
    if header_value.startswith("Basic "):
        try:
            decoded = base64.b64decode(header_value[len("Basic "):], validate=True).decode("utf-8")
        except Exception:
            return False
        _, _, password = decoded.partition(":")
        return hmac.compare_digest(password.encode("utf-8"), token.encode("utf-8"))
    return False


class TokenAuthRequestHandler(BrowserGuardRequestHandler):
    """Request handler that enforces the server's auth token when one is set."""

    def parse_request(self):
        if not super().parse_request():
            return False
        token = getattr(self.server, "auth_token", "")
        if not token:
            return True  # authentication disabled
        if authorization_ok(self.headers.get("Authorization", ""), token):
            return True
        FreeCAD.Console.PrintWarning(
            f"MCP RPC: Rejected unauthenticated request from {self.client_address[0]}\n"
        )
        self.send_error(401, "Unauthorized: valid auth token required")
        return False


class FilteredXMLRPCServer(ThreadingMixIn, SimpleXMLRPCServer):
    """XML-RPC server that filters connections by allowed IP addresses/subnets
    and, when a token is configured, requires an Authorization header.

    Threaded so get_rpc_status stays answerable while a wedged GUI task blocks
    another request. Document queries and synchronous modelling handlers
    serialise onto the GUI thread through dispatch_to_gui. The opt-in
    execute_code_async worker retains its existing background execution.

    daemon_threads must stay true — ThreadingMixIn.server_close() joins
    non-daemon request threads, which would make Stop wait out the stuck
    operation.
    """

    daemon_threads = True

    def __init__(self, addr, allowed_ips_str="127.0.0.1", auth_token="", **kwargs):
        self._allowed_networks = _parse_allowed_ips(allowed_ips_str)
        self.auth_token = auth_token or ""
        # Remote clients address the server by its LAN name or IP, so only a
        # loopback-bound server can require a localhost Host header.
        self.loopback_only = _is_loopback_name(str(addr[0]).lower())
        kwargs.setdefault("requestHandler", TokenAuthRequestHandler)
        super().__init__(addr, **kwargs)

    def _dispatch(self, method: str, params: tuple[Any, ...]) -> Any:
        try:
            return xml_safe(super()._dispatch(method, params))
        except Fault as fault:
            raise Fault(fault.faultCode, xml_safe(fault.faultString)) from None
        except BaseException as exc:
            # Same fault text SimpleXMLRPCDispatcher would build, made safe.
            raise Fault(1, xml_safe(f"{type(exc)}:{exc}")) from None

    def verify_request(self, request, client_address):
        client_ip = client_address[0]
        try:
            addr = ipaddress.ip_address(client_ip)
            for network in self._allowed_networks:
                if addr in network:
                    return True
        except ValueError:
            pass
        FreeCAD.Console.PrintWarning(
            f"MCP RPC: Rejected connection from {client_ip}\n"
        )
        return False


_COMMA_SEP_RE = re.compile(r"^\s*[^,\s]+(\s*,\s*[^,\s]+)*\s*$")


def validate_allowed_ips(allowed_ips_str):
    """Validate a comma-separated string of IP addresses/subnets.

    Returns a ``(valid, errors)`` tuple.  ``valid`` is a list of normalised
    entry strings that passed validation; ``errors`` is a list of
    human-readable error messages (empty when the input is fully valid).

    Checks performed:
    1. The overall string is well-formed comma-separated (no leading/trailing
       commas, no empty entries between commas, not blank).
    2. Each individual entry is a valid IPv4 address or CIDR subnet
       (validated via the stdlib ``ipaddress`` module).
    """
    errors = []

    if not allowed_ips_str or not allowed_ips_str.strip():
        return [], ["Input must not be empty."]

    if not _COMMA_SEP_RE.match(allowed_ips_str):
        return [], [
            "Malformed list — check for leading/trailing commas, "
            "double commas, or missing separators."
        ]

    valid = []
    for entry in allowed_ips_str.split(","):
        entry = entry.strip()
        try:
            network = ipaddress.ip_network(entry, strict=False)
            if network.version != 4:
                errors.append(f"IPv6 is not supported by the addon listener: '{entry}'")
                continue
            valid.append(entry)
        except ValueError:
            errors.append(f"Invalid IP/subnet: '{entry}'")
    return valid, errors


def _parse_allowed_ips(allowed_ips_str):
    """Parse a comma-separated string of IPs/subnets into a list of ip_network objects."""
    valid, errors = validate_allowed_ips(allowed_ips_str)
    for msg in errors:
        FreeCAD.Console.PrintWarning(f"MCP RPC: {msg}, skipping\n")
    return [ipaddress.ip_network(entry, strict=False) for entry in valid]
