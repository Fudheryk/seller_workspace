from unittest.mock import Mock

import pytest

from projects.seller_workspace.iop import base


def test_sign_handles_api_paths_and_plain_methods():
    params = {"b": "2", "a": "1"}

    assert base.sign("secret", "method.name", params) == base.sign("secret", "method.name", {"a": "1", "b": "2"})
    assert base.sign("secret", "/rest/path", params) != base.sign("secret", "rest.path", params)


def test_mixstr_handles_strings_bytes_and_other_values():
    assert base.mixStr("abc") == "abc"
    assert base.mixStr(b"abc") == "abc"
    assert base.mixStr(None) == "None"


def test_iop_request_and_response_mutators():
    request = base.IopRequest("api.name", http_method="GET")
    request.add_api_param("sku", "123")
    request.add_file_param("file", b"data")
    request.set_simplify()
    request.set_format("xml")

    assert request._api_params == {"sku": "123"}
    assert request._file_params == {"file": b"data"}
    assert request._simplify == "true"
    assert request._format == "xml"

    response = base.IopResponse()
    response.type = "T"
    response.code = "0"
    response.message = "ok"
    response.request_id = "req"
    assert str(response) == "type=T code=0 message=ok requestId=req"


def test_iop_client_execute_post_success(monkeypatch):
    raw_response = Mock()
    raw_response.json.return_value = {
        "code": "0",
        "type": "OK",
        "message": "done",
        "request_id": "req-1",
        "payload": {"x": 1},
    }
    post = Mock(return_value=raw_response)
    monkeypatch.setattr(base.requests, "post", post)
    monkeypatch.setattr(base.time, "time", lambda: 123)

    request = base.IopRequest("api.name")
    request.add_api_param("sku", "123")
    client = base.IopClient("https://api.example/rest", "app", "secret", timeout=5)

    response = client.execute(request, access_token="token")

    assert response.code == "0"
    assert response.type == "OK"
    assert response.message == "done"
    assert response.request_id == "req-1"
    assert response.body["payload"] == {"x": 1}
    assert post.call_args.args[0] == "https://api.example/rest"
    sent_params = post.call_args.args[1]
    assert sent_params[base.P_ACCESS_TOKEN] == "token"
    assert sent_params[base.P_TIMESTAMP] == "123000"
    assert base.P_SIGN in sent_params


def test_iop_client_execute_get_error_logs(monkeypatch):
    raw_response = Mock()
    raw_response.json.return_value = {"code": "15", "message": "bad"}
    get = Mock(return_value=raw_response)
    log = Mock()
    monkeypatch.setattr(base.requests, "get", get)
    monkeypatch.setattr(base, "logApiError", log)

    request = base.IopRequest("api.name", http_method="GET")
    client = base.IopClient("https://api.example/rest", "app", "secret")
    client.log_level = base.P_LOG_LEVEL_DEBUG

    response = client.execute(request)

    assert response.code == "15"
    assert response.message == "bad"
    assert get.called
    assert log.call_args.args[-2:] == ("15", "bad")


def test_iop_client_execute_reraises_http_errors(monkeypatch):
    request = base.IopRequest("api.name")
    client = base.IopClient("https://api.example/rest", "app", "secret")
    error = RuntimeError("network")
    monkeypatch.setattr(base.requests, "post", Mock(side_effect=error))
    monkeypatch.setattr(base, "logApiError", Mock())

    with pytest.raises(RuntimeError):
        client.execute(request)
