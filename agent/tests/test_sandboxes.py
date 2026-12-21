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
