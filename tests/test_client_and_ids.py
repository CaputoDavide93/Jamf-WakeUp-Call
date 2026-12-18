"""Token expiry, 401 re-auth, token invalidation, URL quoting and missing-ID safety"""
import importlib
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import main  # noqa: E402
from src.jamf_client import JamfProClient  # noqa: E402


def _resp(status=200, body=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body or {}
    if status >= 400:
        import requests
        r.raise_for_status.side_effect = requests.HTTPError(response=r)
    return r


def test_expires_timestamp_is_parsed():
    soon = time.time() + 600
    stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(soon))
    exp = JamfProClient._parse_expiry({'token': 't', 'expires': stamp}, time.time())
    assert abs(exp - (soon - 30)) < 2


def test_expires_in_still_honoured_and_default_applies():
    now = 1000.0
    assert JamfProClient._parse_expiry({'expires_in': 100}, now) == now + 70
    assert JamfProClient._parse_expiry({}, now) == now + 1770


def test_group_record_without_general_is_not_posted_as_none():
    flat = {'id': 5, 'name': 'flat'}
    nothing = {'name': 'no id'}
    assert main.computer_ids_from([flat, nothing]) == ['5']


def test_redeploy_refuses_missing_id():
    client = JamfProClient('https://x.example', api_token='t')
    with patch.object(client, '_make_request') as req:
        for bad in (None, '', 'None'):
            with pytest.raises(ValueError):
                client.redeploy_management_framework(bad)
        req.assert_not_called()


def test_serial_is_quoted_in_path():
    client = JamfProClient('https://x.example', api_token='t')
    with patch.object(client, '_make_request') as req:
        req.return_value.json.return_value = {'computer': {'general': {'id': 1}}}
        client.get_computer_by_serial('AB/../C 1')
    assert req.call_args[0][1] == '/JSSResource/computers/serialnumber/AB%2F..%2FC%201'


def test_dedupe_serials_is_case_insensitive_and_ordered():
    assert main.dedupe_serials(['B', 'a', 'b', 'A', 'c']) == ['B', 'a', 'c']


def test_401_reauthenticates_once_and_retries():
    client = JamfProClient('https://x.example', username='u', password='p')
    client._token, client._token_exp = 'old', float('inf')
    tokens = iter(['new'])

    def fake_token():
        if not client._token:
            client._token = next(tokens)
            client._token_exp = float('inf')
        return client._token

    client._get_token = fake_token
    client.session = MagicMock()
    client.session.request.side_effect = [_resp(401), _resp(200, {'ok': 1})]
    assert client._make_request('GET', '/x').json() == {'ok': 1}
    assert client.session.request.call_count == 2
    assert client.session.request.call_args[1]['headers']['Authorization'] == 'Bearer new'


def test_persistent_401_is_not_retried_forever():
    import requests
    client = JamfProClient('https://x.example', username='u', password='p')
    client._get_token = lambda: 'tok'
    client.session = MagicMock()
    client.session.request.return_value = _resp(401)
    with pytest.raises(requests.HTTPError):
        client._make_request('GET', '/x')
    assert client.session.request.call_count == 2


def test_close_invalidates_a_minted_token_but_not_a_supplied_one():
    minted = JamfProClient('https://x.example', username='u', password='p')
    minted._token, minted._minted_token = 'tok', True
    with patch('src.jamf_client.requests.post') as post:
        minted.close()
    assert post.call_args[0][0].endswith('/api/v1/auth/invalidate-token')
    assert post.call_args[1]['headers']['Authorization'] == 'Bearer tok'

    supplied = JamfProClient('https://x.example', api_token='mine')
    with patch('src.jamf_client.requests.post') as post:
        supplied.close()
    post.assert_not_called()


def _config(monkeypatch, level):
    monkeypatch.setenv('LOG_LEVEL', level)
    import dotenv
    monkeypatch.setattr(dotenv, 'load_dotenv', lambda *a, **k: None)
    from src import config
    return importlib.reload(config)


def test_log_level_is_uppercased(monkeypatch):
    assert _config(monkeypatch, 'info').LOG_LEVEL == 'INFO'


def test_bad_log_level_names_the_variable(monkeypatch):
    with pytest.raises(ValueError, match='LOG_LEVEL'):
        _config(monkeypatch, 'loud')
    monkeypatch.setenv('LOG_LEVEL', 'INFO')
    from src import config
    importlib.reload(config)
