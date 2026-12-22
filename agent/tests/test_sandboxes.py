import pytest

from agent.sandboxes import SandboxManager, sandbox_name
from tests.conftest import FakeSandboxClient


def test_sandbox_name_is_a_valid_object_name() -> None:
    assert sandbox_name("3F2a_9C!x") == "chat-3f2a-9c-x"
    assert len(sandbox_name("a" * 100)) <= 45


def test_sandbox_name_rejects_empty_ids() -> None:
    with pytest.raises(ValueError):
        sandbox_name("!!!")


def test_first_command_creates_the_sandbox_and_later_ones_reuse_it(
    fake_client: FakeSandboxClient,
) -> None:
    manager = SandboxManager(fake_client, "default")
    first = manager.run("chat1", "touch a", timeout_seconds=5)
    second = manager.run("chat1", "ls", timeout_seconds=5)
    assert (first.created, second.created) == (True, False)
    assert fake_client.created == ["chat-chat1"]
    assert fake_client.sandboxes["chat-chat1"] == ["touch a", "ls"]


def test_each_chat_gets_its_own_sandbox(fake_client: FakeSandboxClient) -> None:
    manager = SandboxManager(fake_client, "default")
    manager.run("one", "true", timeout_seconds=5)
    manager.run("two", "true", timeout_seconds=5)
    assert sorted(fake_client.sandboxes) == ["chat-one", "chat-two"]


def test_status_and_delete(fake_client: FakeSandboxClient) -> None:
    manager = SandboxManager(fake_client, "default")
    assert manager.status("chat1") is None
    manager.run("chat1", "true", timeout_seconds=5)
    assert manager.status("chat1") == {"name": "chat-chat1", "workspace": "default",
                                       "phase": "ready"}
    manager.delete("chat1")
    assert manager.status("chat1") is None


def test_a_sandbox_from_an_outdated_image_is_replaced_on_its_next_command(
    fake_client: FakeSandboxClient,
) -> None:
    images = {"chat-chat1": "nvcr.io/nvidia/base/ubuntu:24.04"}
    manager = SandboxManager(fake_client, "default", image="openshell-sandbox:0.1.2",
                             read_image=images.__getitem__)
    fake_client.sandboxes["chat-chat1"] = ["old command"]
    result = manager.run("chat1", "curl --version", timeout_seconds=5)
    assert result.created is True
    assert fake_client.deleted == ["chat-chat1"] and fake_client.created == ["chat-chat1"]
    assert fake_client.sandboxes["chat-chat1"] == ["curl --version"]


def test_a_sandbox_from_the_configured_image_is_kept(fake_client: FakeSandboxClient) -> None:
    manager = SandboxManager(fake_client, "default", image="openshell-sandbox:0.1.2",
                             read_image=lambda name: "openshell-sandbox:0.1.2")
    fake_client.sandboxes["chat-chat1"] = []
    assert manager.run("chat1", "ls", timeout_seconds=5).created is False
    assert fake_client.deleted == []


@pytest.mark.parametrize("read", [lambda name: "", lambda name: 1 / 0])
def test_a_sandbox_whose_image_is_unknown_is_kept(
    fake_client: FakeSandboxClient, read: object,
) -> None:
    manager = SandboxManager(fake_client, "default", image="openshell-sandbox:0.1.2",
                             read_image=read)  # type: ignore[arg-type]
    fake_client.sandboxes["chat-chat1"] = []
    assert manager.run("chat1", "ls", timeout_seconds=5).created is False
    assert fake_client.deleted == []
