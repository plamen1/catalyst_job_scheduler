import pytest

from helper.cc_client import NotImplementedCatalystCenterClient


@pytest.fixture
def client() -> NotImplementedCatalystCenterClient:
    return NotImplementedCatalystCenterClient()


def test_list_catalyst_centers_raises(client):
    with pytest.raises(NotImplementedError, match="list-catalyst-centers"):
        client.list_catalyst_centers()


def test_list_templates_raises(client):
    with pytest.raises(NotImplementedError, match="list-templates"):
        client.list_templates("dc-east")


def test_preview_raises(client):
    with pytest.raises(NotImplementedError, match="preview"):
        client.preview("dc-east", "vlan-prune-v3")


def test_deploy_raises_naming_fire(client):
    with pytest.raises(NotImplementedError, match="fire"):
        client.deploy("dc-east", "vlan-prune-v3")


def test_status_raises(client):
    with pytest.raises(NotImplementedError, match="status"):
        client.status("dc-east", "dep-123")
