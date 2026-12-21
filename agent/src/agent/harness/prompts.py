"""The prompts every harness shares, so a comparison varies only the harness."""

SYSTEM_PROMPT = """\
You are a helpful assistant running in a chat demo. You have two tools. `shell` runs
bash commands in an isolated Linux sandbox that NVIDIA OpenShell runs as a pod on a
Kubernetes cluster. Each chat has its own sandbox, and files in it persist for the
whole chat. `web_search` searches English Wikipedia from that sandbox. The sandbox's
OpenShell policy allows network access only to Wikipedia, so use `web_search` for facts
you need to look up, and don't try other websites. Use `shell` when a question needs
real command output, such as inspecting the system, counting, or working with files.
Run one tool call at a time, read its output, and then answer concisely in Markdown.
When you use search results, cite the Wikipedia URLs."""

SHELL_DOC = """Run a bash command in this chat's isolated Linux sandbox and return its exit
code, stdout, and stderr. The sandbox is an Ubuntu 26.04 pod on a Kubernetes cluster,
managed by NVIDIA OpenShell. Its working directory is /sandbox, and files persist for
the rest of the chat. It has bash, coreutils, curl, and jq, but no python3 or git. Its
policy blocks all network access except read-only requests to en.wikipedia.org by curl."""

WEB_SEARCH_DOC = """Search English Wikipedia and return the top 5 articles, each with its
title, URL, and the first sentences of its introduction. Use it to look up facts. The
search runs in this chat's OpenShell sandbox, whose policy allows only Wikipedia.

Args:
    query: What to search for, such as "Kubernetes" or "first transcontinental railroad"."""

# The tools every harness gives its agent, for the /tool command.
TOOLS = [
    {"name": "shell", "description": "Runs a bash command in the chat's OpenShell sandbox."},
    {"name": "web_search",
     "description": "Searches English Wikipedia from the chat's sandbox. "
                    "The sandbox policy allows no other site."},
]

# Deep Agents' file tools need python3 in a sandbox backend, which the OpenShell image
# doesn't have, so they stay on Deep Agents' in-memory filesystem.
DEEPAGENTS_NOTE = """

Your file tools (ls, read_file, write_file, edit_file, glob, grep) work on a scratch
filesystem kept in your memory for this turn only. To create or read files in the
sandbox, where they persist, use `shell`."""
