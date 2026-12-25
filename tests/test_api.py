"""
Unit tests for the API client: TLS settings and error messages.
"""

import json
import socket
import ssl
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests
from urllib3.exceptions import MaxRetryError
from urllib3.exceptions import SSLError as Urllib3SSLError

from virtualizor_forwarding.api import APIConnectionError, APIError, VirtualizorClient
from virtualizor_forwarding.models import HostProfile

API_KEY = "TESTKEY0123456789"
API_PASS = "TestPass42"
HTTPS_URL = "https://panel.example.test:4083/index.php"


def make_profile(url=HTTPS_URL, **kwargs):
    """Create a host profile with recognizable credentials."""
    return HostProfile.create(
        name="lab", api_url=url, api_key=API_KEY, api_pass=API_PASS, **kwargs
    )


def assert_no_credentials(exc_info):
    """Check the message and the full traceback, including chained errors."""
    text = str(exc_info.value) + "".join(
        traceback.format_exception(exc_info.type, exc_info.value, exc_info.tb)
    )
    assert API_KEY not in text
    assert API_PASS not in text


@pytest.fixture
def sent(monkeypatch):
    """Replace requests.get/post and record the keyword arguments."""
    calls = []

    def fake(url, **kwargs):
        calls.append(kwargs)
        response = requests.Response()
        response.status_code = 200
        response._content = b"{}"
        return response

    monkeypatch.setattr(requests, "get", fake)
    monkeypatch.setattr(requests, "post", fake)
    return calls


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    """Reach the local test server directly, even behind a proxy."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


@pytest.fixture
def panel():
    """Run a local panel that answers with a chosen status, headers and body."""
    reply = {"status": 200, "headers": {}, "body": {}, "requests": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            reply["requests"] += 1
            body = json.dumps(reply["body"]).encode()
            self.send_response(reply["status"])
            for name, value in reply["headers"].items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    reply["url"] = f"http://127.0.0.1:{server.server_port}/index.php"
    yield reply
    server.shutdown()
    server.server_close()


class TestTLSSettings:
    """Tests for certificate checking."""

    def test_verifies_by_default(self, sent):
        """Certificates are checked unless the host opts out."""
        client = VirtualizorClient(make_profile())
        client._request("listvs")
        client._request("managevdf", method="POST", data={})
        assert [call["verify"] for call in sent] == [True, True]

    def test_uses_ca_cert(self, sent, tmp_path):
        """A CA certificate file is passed to requests."""
        ca_cert = tmp_path / "panel.pem"
        ca_cert.write_text("certificate")
        VirtualizorClient(make_profile(ca_cert=str(ca_cert)))._request("listvs")
        assert sent[0]["verify"] == str(ca_cert)

    def test_opt_out(self, sent):
        """Checking is off only when the host profile says so."""
        VirtualizorClient(make_profile(verify_tls=False))._request("listvs")
        assert sent[0]["verify"] is False

    def test_verify_ssl_argument_overrides_profile(self, sent):
        """The constructor argument keeps working for library users."""
        VirtualizorClient(make_profile(), verify_ssl=False)._request("listvs")
        VirtualizorClient(make_profile(verify_tls=False), verify_ssl=True)._request(
            "listvs"
        )
        assert [call["verify"] for call in sent] == [False, True]

    def test_missing_ca_cert_file(self, tmp_path):
        """A missing CA certificate file gives a clear error."""
        with pytest.raises(APIError, match="not found"):
            VirtualizorClient(make_profile(ca_cert=str(tmp_path / "missing.pem")))

    @pytest.mark.parametrize(
        "url", ["http://panel.example.test/index.php", "panel.example.test/index.php"]
    )
    def test_rejects_unencrypted_url(self, url):
        """Only https:// is allowed while checking is on."""
        with pytest.raises(APIError, match="https://"):
            VirtualizorClient(make_profile(url))

    def test_allows_http_after_opt_out(self, sent):
        """Plain http:// needs the explicit opt-out."""
        url = "http://panel.example.test/index.php"
        VirtualizorClient(make_profile(url, verify_tls=False))._request("listvs")
        assert len(sent) == 1

    def test_does_not_follow_redirects(self, panel):
        """A redirect is reported and never followed."""
        panel["status"] = 302
        panel["headers"] = {"Location": panel["url"]}
        client = VirtualizorClient(make_profile(panel["url"], verify_tls=False))
        with pytest.raises(APIError, match="redirect"):
            client._request("listvs")
        assert panel["requests"] == 1


class TestErrorMessages:
    """Errors must never contain the API key or password."""

    @pytest.mark.parametrize("status", [401, 403, 404, 500])
    def test_http_error(self, panel, status):
        """HTTP errors."""
        panel["status"] = status
        client = VirtualizorClient(make_profile(panel["url"], verify_tls=False))
        with pytest.raises(APIError) as exc_info:
            client._request("listvs")
        assert_no_credentials(exc_info)

    def test_http_error_shows_status(self, panel):
        """The status code is still shown."""
        panel["status"] = 500
        client = VirtualizorClient(make_profile(panel["url"], verify_tls=False))
        with pytest.raises(APIError, match="500"):
            client._request("listvs")

    def test_connection_refused(self):
        """A refused connection keeps a useful reason."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        client = VirtualizorClient(make_profile(f"https://127.0.0.1:{port}/index.php"))
        with pytest.raises(APIConnectionError, match="refused") as exc_info:
            client._request("listvs")
        assert_no_credentials(exc_info)

    @staticmethod
    def _fail_with_ssl_error(monkeypatch, cause):
        """Make requests fail the way it does for a TLS error."""

        def fail(url, **kwargs):
            raise requests.exceptions.SSLError(
                MaxRetryError(None, url, Urllib3SSLError(cause))
            )

        monkeypatch.setattr(requests, "get", fail)

    def test_certificate_error(self, monkeypatch):
        """A failed certificate check gives the reason and the way out."""
        cause = ssl.SSLCertVerificationError(1, "certificate verify failed")
        cause.verify_message = "self-signed certificate"
        self._fail_with_ssl_error(monkeypatch, cause)
        with pytest.raises(APIConnectionError) as exc_info:
            VirtualizorClient(make_profile())._request("listvs")
        assert "Error: self-signed certificate" in str(exc_info.value)
        assert "vf config set-tls lab --ca-cert" in str(exc_info.value)
        assert_no_credentials(exc_info)

    def test_host_name_mismatch_with_ca_cert(self, monkeypatch, tmp_path):
        """urllib3 1.26 has its own mismatch error; --ca-cert is already in use."""

        class CertificateError(ValueError):
            """Same name and base class as in urllib3."""

        ca_cert = tmp_path / "panel.pem"
        ca_cert.write_text("certificate")
        cause = CertificateError("hostname 'a' doesn't match 'b'")
        self._fail_with_ssl_error(monkeypatch, cause)
        with pytest.raises(APIConnectionError, match="doesn't match") as exc_info:
            VirtualizorClient(make_profile(ca_cert=str(ca_cert)))._request("listvs")
        assert "set-tls" not in str(exc_info.value)

    def test_other_tls_error(self, monkeypatch):
        """Other TLS errors don't blame the certificate."""
        cause = ssl.SSLError(1, "wrong version number")
        self._fail_with_ssl_error(monkeypatch, cause)
        with pytest.raises(APIConnectionError, match="wrong version") as exc_info:
            VirtualizorClient(make_profile())._request("listvs")
        assert "certificate" not in str(exc_info.value)
        assert_no_credentials(exc_info)

    def test_wrong_ca_bundle_variable(self, monkeypatch):
        """A stale REQUESTS_CA_BUNDLE is named in the error."""
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/does/not/exist.pem")
        with pytest.raises(APIError, match="REQUESTS_CA_BUNDLE") as exc_info:
            VirtualizorClient(make_profile("https://127.0.0.1:1/"))._request("listvs")
        assert_no_credentials(exc_info)

    def test_timeout(self, monkeypatch):
        """Timeouts, including the chained library error."""

        def fail(url, **kwargs):
            raise requests.exceptions.ConnectTimeout(f"timed out: {url}")

        monkeypatch.setattr(requests, "get", fail)
        with pytest.raises(APIConnectionError) as exc_info:
            VirtualizorClient(make_profile())._request("listvs")
        assert_no_credentials(exc_info)

    def test_unexpected_error(self, monkeypatch):
        """Any other library error."""

        def fail(url, **kwargs):
            raise requests.exceptions.InvalidURL(f"bad url: {url}")

        monkeypatch.setattr(requests, "get", fail)
        with pytest.raises(APIError, match="InvalidURL") as exc_info:
            VirtualizorClient(make_profile())._request("listvs")
        assert_no_credentials(exc_info)
