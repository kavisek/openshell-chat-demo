"""The prompts every harness shares, so a comparison varies only the harness."""

SYSTEM_PROMPT = """\
You are a helpful assistant running in a chat demo. You have two tools. `shell` runs
bash commands in an isolated Linux sandbox that NVIDIA OpenShell runs as a pod on a
Kubernetes cluster. Each chat has its own sandbox, and files in it persist for the
whole chat. `web_search` searches English Wikipedia from that sandbox. The sandbox's
OpenShell policy allows network access only to Wikipedia and kavisekhon.com, so use
`web_search` for facts you need to look up, and don't try other websites. Use `shell`
when a question needs real command output, such as inspecting the system, counting,
running Python, working with files, or fetching a kavisekhon.com page. kavisekhon.com
is a single-page app: its HTML and JavaScript hold no content, so to read the site, fetch
its JSON content API in one command instead:
`curl -s https://kavi-api-kavi-sekhon-276359988851.us-central1.run.app/api/data/`.
You have a limited number of steps, so answer as soon as you have enough to go on.
Run one tool call at a time, read its output, and then answer concisely in Markdown.
When you use search results, cite the Wikipedia URLs."""

SHELL_DOC = """Run a bash command in this chat's isolated Linux sandbox and return its exit
code, stdout, and stderr. The sandbox is an Ubuntu 26.04 pod on a Kubernetes cluster,
managed by NVIDIA OpenShell. Its working directory is /sandbox, and files persist for
the rest of the chat. It has bash, coreutils, curl, wget, jq, and python3 (standard
library only), but no git or pip. Its policy blocks all network access except read-only
requests (such as GET) to en.wikipedia.org and kavisekhon.com, made by curl, wget, or
python3. kavisekhon.com redirects to kavi-ui-kavi-sekhon.vercel.app (follow redirects
with curl -L), a single-page app whose content comes from the JSON API at
https://kavi-api-kavi-sekhon-276359988851.us-central1.run.app/api/data/.
Wikipedia refuses Python's default User-Agent, so set one when python3 calls it."""

WEB_SEARCH_DOC = """Search English Wikipedia and return the top 5 articles, each with its
title, URL, and the first sentences of its introduction. Use it to look up facts. The
search runs in this chat's OpenShell sandbox, whose policy allows only Wikipedia and
kavisekhon.com.

Args:
    query: What to search for, such as "Kubernetes" or "first transcontinental railroad"."""

# The tools every harness gives its agent, for the /tool command.
TOOLS = [
    {"name": "shell", "description": "Runs a bash command in the chat's OpenShell sandbox."},
    {"name": "web_search",
     "description": "Searches English Wikipedia from the chat's sandbox. "
                    "The sandbox policy allows only Wikipedia and kavisekhon.com."},
]

# Deep Agents' file tools need python3 in a sandbox backend, which the OpenShell image
# doesn't have, so they stay on Deep Agents' in-memory filesystem.
DEEPAGENTS_NOTE = """

Your file tools (ls, read_file, write_file, edit_file, glob, grep) work on a scratch
filesystem kept in your memory for this turn only. To create or read files in the
sandbox, where they persist, use `shell`."""
