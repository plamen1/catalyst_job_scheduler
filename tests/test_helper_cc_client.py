import pytest

from helper.cc_client import NotImplementedCatalystCenterClient
from helper.cc_registry import CatalystCenterInstance

INSTANCE = CatalystCenterInstance(
    key="dc-east",
    base_url="https://cc-east.example.com",
    username="svc-catalyst-job",
    ca_bundle="/etc/catalyst_job/dc-east-ca.pem",
    credential_file="/etc/credstore.encrypted/catalyst_job_master_credential__dc-east",
)


@pytest.fixture
def client() -> NotImplementedCatalystCenterClient:
    return NotImplementedCatalystCenterClient()


def test_list_templates_raises(client):
    with pytest.raises(NotImplementedError, match="list-templates"):
        client.list_templates(INSTANCE)


def test_preview_raises(client):
    with pytest.raises(NotImplementedError, match="preview"):
        client.preview(INSTANCE, "vlan-prune-v3")


def test_deploy_raises_naming_fire(client):
    with pytest.raises(NotImplementedError, match="fire"):
        client.deploy(INSTANCE, "vlan-prune-v3")


def test_status_raises(client):
    with pytest.raises(NotImplementedError, match="status"):
        client.status(INSTANCE, "dep-123")
