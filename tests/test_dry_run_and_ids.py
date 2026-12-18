"""A dry run never prompts and never posts; ids are validated and quoted; API_TIMEOUT is checked.

Nothing here touches the network: the client is replaced with a mock.
"""
import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, main  # noqa: E402
from src.jamf_client import JamfProClient  # noqa: E402

RECORD = {'general': {'id': 7, 'name': 'demo-mac'}, 'location': {'real_name': 'Alex Example'}}


def _fake_client():
    client = MagicMock()
    client.get_computer_by_serial.return_value = RECORD
    client.get_dynamic_group_computers.return_value = [RECORD]
    client.extract_user_info.return_value = {'full_name': 'Alex Example', 'username': None, 'position': None}
    return client


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(config, 'JAMF_PRO_URL', 'https://jamf.example.test')
    monkeypatch.setattr(config, 'JAMF_PRO_API_TOKEN', 'tok')
    monkeypatch.setattr(config, 'JAMF_DYNAMIC_GROUP_ID', '')
    monkeypatch.setattr('builtins.input', lambda *a: pytest.fail('a dry run must not prompt'))


@pytest.mark.parametrize('call', [
    lambda: main.wake_up_single_computer('DEMO1', dry_run=True),
    lambda: main.wake_up_dynamic_group('42', dry_run=True),
])
def test_dry_run_does_not_prompt_or_send_and_prints_targets(configured, capsys, call):
    client = _fake_client()
    with patch.object(main, 'JamfProClient', return_value=client):
        assert call() == 0
    out = capsys.readouterr().out
    assert 'DRY RUN' in out and 'demo-mac' in out and 'Alex Example' in out
    client.redeploy_management_framework.assert_not_called()
    client.redeploy_batch.assert_not_called()


def test_dry_run_from_file_does_not_prompt_or_send(configured, capsys, tmp_path):
    serials = tmp_path / 's.txt'
    serials.write_text('# comment\nDEMO1\n')
    client = _fake_client()
    with patch.object(main, 'JamfProClient', return_value=client):
        assert main.wake_up_from_file(str(serials), dry_run=True) == 0
    assert 'demo-mac' in capsys.readouterr().out
    client.redeploy_batch.assert_not_called()


def test_real_run_still_asks_before_sending(configured, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda *a: 'no')
    client = _fake_client()
    with patch.object(main, 'JamfProClient', return_value=client):
        assert main.wake_up_dynamic_group('42') == 0
    client.redeploy_batch.assert_not_called()


def test_redeploy_refuses_a_non_numeric_id():
    client = JamfProClient('https://x.example', api_token='t')
    with patch.object(client, '_make_request') as req:
        with pytest.raises(ValueError, match='not a number'):
            client.redeploy_management_framework('12/../../x')
        req.assert_not_called()


def test_group_id_is_quoted_in_path():
    client = JamfProClient('https://x.example', api_token='t')
    with patch.object(client, '_make_request') as req:
        req.return_value.json.return_value = {'computer_group': {'computers': []}}
        client.get_dynamic_group_computers('4/../2')
    assert req.call_args[0][1] == '/JSSResource/computergroups/id/4%2F..%2F2'


@pytest.mark.parametrize('value', ['abc', '0', '-5'])
def test_bad_api_timeout_names_the_variable(monkeypatch, value):
    import dotenv
    monkeypatch.setattr(dotenv, 'load_dotenv', lambda *a, **k: None)
    monkeypatch.setenv('API_TIMEOUT', value)
    with pytest.raises(ValueError, match='API_TIMEOUT'):
        importlib.reload(config)
    monkeypatch.delenv('API_TIMEOUT')
    importlib.reload(config)
    assert config.API_TIMEOUT == 30
