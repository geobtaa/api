from unittest.mock import Mock

import pytest

from scripts.manage_application_auth import main


def test_cli_requires_actor_before_mutation(monkeypatch):
    from scripts import manage_application_auth as cli

    send = Mock()
    monkeypatch.setattr(cli.membership, "send_invitation", send)
    with pytest.raises(SystemExit) as result:
        main(["invite", "--email", "person@example.edu", "--idp", "urn:campus:example"])
    assert result.value.code == 2
    send.assert_not_called()
