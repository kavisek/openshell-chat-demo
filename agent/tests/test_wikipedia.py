"""The web_search tool's command, checked against what the sandbox runs and allows.

The sandbox image runs the command with curl and jq, and its OpenShell policy
(sandbox/policy.yaml) allows only Wikipedia, so these tests keep the three in step.
"""

import json
import shlex
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from agent.harness.drivers import WIKIPEDIA_API, wikipedia_command

POLICY = Path(__file__).resolve().parents[2] / "sandbox" / "policy.yaml"


def _split(command: str) -> tuple[list[str], list[str]]:
    """The curl and jq argument lists of the command's one pipe."""
    args = shlex.split(command)
    pipe = args.index("|")
    return args[:pipe], args[pipe + 1:]


def _params(curl: list[str]) -> dict[str, str]:
    values = [curl[i + 1] for i, arg in enumerate(curl) if arg == "--data-urlencode"]
    return dict(value.split("=", 1) for value in values)


def _jq(payload: object) -> str:
    _, jq = _split(wikipedia_command("anything"))
    result = subprocess.run(
        jq, input=json.dumps(payload), capture_output=True, text=True, check=True, timeout=10
    )
    return result.stdout


needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq on the PATH")


def test_command_is_one_curl_get_piped_to_jq() -> None:
    curl, jq = _split(wikipedia_command("Eiffel Tower"))
    assert curl[0] == "curl" and jq[:2] == ["jq", "-r"]
    assert "-G" in curl and WIKIPEDIA_API in curl
    # No request body, which the read-only policy would refuse.
    assert not {"-d", "--data", "-X", "--request", "-F"} & set(curl)


@pytest.mark.parametrize(
    "query", ["Eiffel Tower", "x'; rm -rf / #", 'a "quoted" $(whoami) `id` & b', "Größe ünd Ölçü"]
)
def test_query_reaches_wikipedia_unchanged(query: str) -> None:
    curl, _ = _split(wikipedia_command(query))
    assert _params(curl)["gsrsearch"] == query


def test_limit_sets_how_many_results_and_extracts() -> None:
    params = _params(_split(wikipedia_command("q", limit=3))[0])
    assert params["gsrlimit"] == params["exlimit"] == "3"
    assert params["generator"] == "search" and params["prop"] == "extracts|info"


def test_policy_allows_the_host_and_binary_the_command_uses() -> None:
    policy = yaml.safe_load(POLICY.read_text())
    rules = policy["network_policies"]
    assert list(rules) == ["wikipedia"], "the sandbox may reach only Wikipedia"
    url = urlsplit(WIKIPEDIA_API)
    [endpoint] = rules["wikipedia"]["endpoints"]
    assert (endpoint["host"], endpoint["port"]) == (url.hostname, 443)
    assert url.scheme == "https"
    assert endpoint["access"] == "read-only" and endpoint["enforcement"] == "enforce"
    assert [b["path"] for b in rules["wikipedia"]["binaries"]] == ["/usr/bin/curl"]


@needs_jq
def test_jq_lists_results_in_search_order() -> None:
    pages = [
        {"index": 2, "title": "Gustave Eiffel", "fullurl": "https://en.wikipedia.org/wiki/Gustave_Eiffel",
         "extract": "Engineer."},
        {"index": 1, "title": "Eiffel Tower", "fullurl": "https://en.wikipedia.org/wiki/Eiffel_Tower",
         "extract": "A tower in Paris."},
    ]
    assert _jq({"query": {"pages": pages}}) == (
        "## Eiffel Tower\nhttps://en.wikipedia.org/wiki/Eiffel_Tower\nA tower in Paris.\n\n"
        "## Gustave Eiffel\nhttps://en.wikipedia.org/wiki/Gustave_Eiffel\nEngineer.\n\n"
    )


@needs_jq
def test_jq_handles_a_page_without_an_extract() -> None:
    page = {"index": 1, "title": "Stub", "fullurl": "https://en.wikipedia.org/wiki/Stub"}
    assert _jq({"query": {"pages": [page]}}) == "## Stub\nhttps://en.wikipedia.org/wiki/Stub\n\n\n"


@needs_jq
@pytest.mark.parametrize("payload", [{}, {"batchcomplete": True}, {"query": {"pages": []}}])
def test_jq_reports_no_results(payload: object) -> None:
    assert _jq(payload) == "No results.\n"
