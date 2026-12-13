#
# Copyright (C) 2022 Intel Corporation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
import gzip
import io
import json
import sys
import types
from typing import Any, Dict, List, Optional

import pytest
import requests
from requests.adapters import BaseAdapter
from urllib3.response import HTTPResponse

from gprofiler import client as client_module
from gprofiler.client import BaseAPIClient, ProfilerAPIClient
from gprofiler.exceptions import APIError

CAP = 1024
ERROR_TEXT = 100


class CountingStream(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.bytes_read = 0

    def read(self, size: Optional[int] = -1) -> bytes:
        chunk = super().read(size)
        self.bytes_read += len(chunk)
        return chunk


class FakeAdapter(BaseAdapter):
    def __init__(self, status: int, body: bytes, headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__()
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.stream = CountingStream(body)
        self.responses: List[requests.Response] = []

    def send(self, request: requests.PreparedRequest, *args: Any, **kwargs: Any) -> requests.Response:
        resp = requests.Response()
        resp.status_code = self.status
        resp.request = request
        resp.url = request.url or ""
        resp.raw = HTTPResponse(
            body=self.stream,
            headers=self.headers,
            status=self.status,
            preload_content=False,
            decode_content=True,
        )
        resp.headers.update(self.headers)
        resp.encoding = requests.utils.get_encoding_from_headers(resp.headers)
        self.responses.append(resp)
        return resp

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def small_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_SIZE", CAP, raising=False)


@pytest.fixture(autouse=True)
def small_error_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ERROR_TEXT_LENGTH", ERROR_TEXT, raising=False)


def make_client(adapter: FakeAdapter) -> BaseAPIClient:
    client = BaseAPIClient(curlify_requests=False)
    client._session.mount("http://", adapter)
    return client


def request(adapter: FakeAdapter) -> Dict:
    return make_client(adapter)._request_url("GET", "http://srv/x", None)


def json_body(size: int) -> bytes:
    prefix, suffix = b'{"a": "', b'"}'
    return prefix + b"x" * (size - len(prefix) - len(suffix)) + suffix


def test_small_json_response() -> None:
    assert request(FakeAdapter(200, b'{"gpid": "abc"}')) == {"gpid": "abc"}


def test_body_exactly_at_cap_is_accepted() -> None:
    assert len(request(FakeAdapter(200, json_body(CAP)))["a"]) > 0


def test_body_one_byte_over_cap_is_rejected() -> None:
    with pytest.raises(APIError, match=str(CAP)):
        request(FakeAdapter(200, json_body(CAP + 1)))


def test_oversized_body_without_content_length_stops_reading() -> None:
    adapter = FakeAdapter(200, json_body(CAP * 100))
    with pytest.raises(APIError, match=str(CAP)):
        request(adapter)
    assert adapter.stream.bytes_read < CAP * 100


def test_oversized_content_length_rejected_without_reading_body() -> None:
    adapter = FakeAdapter(200, b'{"a": 1}', {"Content-Length": str(CAP + 1)})
    with pytest.raises(APIError, match=str(CAP)):
        request(adapter)
    assert adapter.stream.bytes_read == 0


def test_false_content_length_does_not_bypass_cap() -> None:
    adapter = FakeAdapter(200, json_body(CAP * 100), {"Content-Length": "10"})
    with pytest.raises(APIError, match=str(CAP)):
        request(adapter)
    assert adapter.stream.bytes_read < CAP * 100


def test_invalid_content_length_is_ignored() -> None:
    assert request(FakeAdapter(200, b'{"a": 1}', {"Content-Length": "not-a-number"})) == {"a": 1}


def test_gzip_bomb_is_rejected() -> None:
    compressed = gzip.compress(json_body(CAP * 10000))
    assert len(compressed) < CAP * 10
    adapter = FakeAdapter(200, compressed, {"Content-Encoding": "gzip"})
    with pytest.raises(APIError, match=str(CAP)):
        request(adapter)


def test_gzip_small_response_is_decoded() -> None:
    adapter = FakeAdapter(200, gzip.compress(b'{"a": 1}'), {"Content-Encoding": "gzip"})
    assert request(adapter) == {"a": 1}


def test_4xx_json_error() -> None:
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, b'{"message": "bad"}'))
    assert str(exc_info.value) == "bad"
    assert exc_info.value.full_data == {"message": "bad"}


def test_4xx_long_json_message_is_truncated() -> None:
    long_message = "m" * (CAP - 100)
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, json.dumps({"message": long_message}).encode()))
    assert len(str(exc_info.value)) <= ERROR_TEXT + 10
    assert exc_info.value.full_data == {"message": long_message}


def test_4xx_non_json_text_is_truncated() -> None:
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, b"e" * (CAP - 1)))
    assert 0 < len(str(exc_info.value)) <= ERROR_TEXT + 10


@pytest.mark.parametrize("charset", ["bogus", "base64"])
def test_4xx_non_json_text_with_unknown_charset(charset: str) -> None:
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, b"plain error", {"Content-Type": f"text/plain; charset={charset}"}))
    assert str(exc_info.value) == "plain error"


def test_4xx_json_without_message() -> None:
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, b'{"error": "x"}'))
    assert str(exc_info.value) == "(no message in response)"
    assert exc_info.value.full_data == {"error": "x"}


def test_4xx_json_non_object_falls_back_to_text() -> None:
    with pytest.raises(APIError) as exc_info:
        request(FakeAdapter(400, b"[1, 2]"))
    assert str(exc_info.value) == "[1, 2]"


def test_4xx_oversized_body_rejected_without_body_content() -> None:
    adapter = FakeAdapter(400, b"SECRETBODY" * CAP * 100)
    with pytest.raises(APIError, match=str(CAP)) as exc_info:
        request(adapter)
    assert "SECRETBODY" not in str(exc_info.value)
    assert adapter.stream.bytes_read < len(adapter.body)


def test_5xx_raises_http_error_even_if_oversized() -> None:
    adapter = FakeAdapter(500, b"x" * (CAP * 100))
    with pytest.raises(requests.HTTPError):
        request(adapter)
    assert adapter.stream.bytes_read < CAP * 100


@pytest.mark.parametrize("body", [b"", b"not json", b"\xff\xfe\xfa garbage"])
def test_invalid_json_raises_requests_json_error(body: bytes) -> None:
    with pytest.raises(requests.exceptions.JSONDecodeError) as exc_info:
        request(FakeAdapter(200, body))
    assert isinstance(exc_info.value, requests.RequestException)


def test_utf8_bom_json_is_parsed() -> None:
    assert request(FakeAdapter(200, b"\xef\xbb\xbf" + b'{"a": 1}')) == {"a": 1}


def test_response_closed_on_oversize() -> None:
    adapter = FakeAdapter(200, json_body(CAP * 10))
    with pytest.raises(APIError):
        request(adapter)
    assert adapter.responses[0].raw.closed


def test_response_closed_on_read_error(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = FakeAdapter(200, b'{"a": 1}')

    def boom(self: requests.Response, *args: Any, **kwargs: Any) -> Any:
        raise requests.exceptions.ChunkedEncodingError("boom")

    monkeypatch.setattr(requests.Response, "iter_content", boom)
    with pytest.raises(requests.exceptions.ChunkedEncodingError):
        request(adapter)
    assert adapter.responses[0].raw.closed


def test_response_closed_when_curlify_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_request: Any) -> str:
        raise RuntimeError("curlify failed")

    monkeypatch.setitem(sys.modules, "curlify", types.SimpleNamespace(to_curl=fail))
    adapter = FakeAdapter(200, b'{"a": 1}')
    client = BaseAPIClient(curlify_requests=True)
    client._session.mount("http://", adapter)
    with pytest.raises(RuntimeError):
        client._request_url("GET", "http://srv/x", None)
    assert adapter.responses[0].raw.closed


def test_profiler_client_redacts_token_from_errors() -> None:
    token = "super-secret-token"
    adapter = FakeAdapter(500, b"oops")
    profiler_client = ProfilerAPIClient.__new__(ProfilerAPIClient)
    profiler_client._server_address = "http://srv"
    profiler_client._version = "v1"
    profiler_client._key = token
    profiler_client._service = "svc"
    profiler_client._hostname = "host"
    profiler_client._curlify = False
    profiler_client._session = requests.Session()
    profiler_client._session.mount("http://", adapter)
    with pytest.raises(requests.HTTPError) as exc_info:
        profiler_client.get("health_check")
    assert token not in str(exc_info.value)
    assert "***" in str(exc_info.value)
