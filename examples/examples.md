# Chat Examples

## Overview

This page shows prompts that you can send in the chat app, and what the agent
does with each one in its OpenShell sandbox. Each example ran on 2026-12-21 with
`deepseek-ai/DeepSeek-V4.1-Flash`, the `openshell-sandbox:0.1.2` image, and the
default parameters (temperature 0.2, thinking on, 8 steps). The model's wording
changes from run to run, so your replies won't match these word for word.

The sandbox runs Ubuntu 26.04 with `bash`, `curl`, `wget`, `jq`, and Python 3
(standard library only). Its OpenShell policy allows the following:

- **Files:** read and write in `/sandbox` and `/tmp`. Files in `/sandbox` last
  for the whole chat. The rest of the system is read-only.
- **Network:** read-only requests, such as `GET`, to `en.wikipedia.org` and
  `kavisekhon.com`, made by `curl`, `wget`, or `python3`. Every other host is
  refused.

To try an example, open http://localhost:9000, click **+ New chat**, and send
the prompt. To compare harnesses, keep the split screen and send it to
**Both** panels.

## Write and Test a Python Script

This example shows the agent writing a file in the sandbox, running it with
Python, and reading it back.

**Prompt:**

```text
Can you write and test a python script? Make it check whether a number is
prime, save it in the sandbox, run it on a few numbers, and then read the file
back to me.
```

Every harness (NeMo Agent Toolkit, Deep Agents, Google ADK, and Strands Agents)
finished in 3 LLM calls and 2 `shell` tool calls:

1. The first call writes the script with a heredoc and runs it:

   ```sh
   cat > /sandbox/is_prime.py << 'EOF'
   ...
   EOF
   python3 /sandbox/is_prime.py 1 2 3 4 17 91 97 561 7919 1000003
   ```

1. The second call reads the file back, for example with
   `cat /sandbox/is_prime.py`.

The script that the NeMo Agent Toolkit harness wrote, read from the sandbox
afterward:

```python
#!/usr/bin/env python3
"""Check whether numbers are prime."""

import sys


def is_prime(n: int) -> bool:
    """Return True if n is a prime number, False otherwise."""
    if n < 2:
        return False
    if n < 4:
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    i = 5
    while i * i <= n:
        if n % i == 0 or n % (i + 2) == 0:
            return False
        i += 6
    return True


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: is_prime.py N [N ...]", file=sys.stderr)
        return 1
    for arg in argv:
        try:
            n = int(arg)
        except ValueError:
            print(f"{arg}: not an integer", file=sys.stderr)
            continue
        print(f"{n}: {'prime' if is_prime(n) else 'not prime'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

The test run, as the Strands Agents harness reported it:

```console
$ python3 /sandbox/is_prime.py 1 2 3 4 17 91 97 561 7919 1000003
1: not prime
2: prime
3: prime
4: not prime
17: prime
91: not prime
97: prime
561: not prime
7919: prime
1000003: prime
```

The Deep Agents harness also checked `is_prime()` against brute-force trial
division for every integer from -50 to 19,999, and reported no mismatches.

> **Note:** Read the tool output in the debug panel, not only the reply. In one
> run, the NeMo Agent Toolkit harness first wrote "97: not prime" in its reply,
> and then corrected it to the actual output, "97: prime".

To send a follow-up in the same chat, such as "Run it on 2147483647", the agent
reuses `/sandbox/is_prime.py`, because the file stays in the chat's sandbox.

## Look Up a Fact on Wikipedia

This example uses the `web_search` tool, which searches English Wikipedia with
`curl` from the chat's sandbox.

**Prompt:**

```text
What is Canada on Wikipedia?
```

The Deep Agents harness finished in 2 LLM calls and 1 tool call,
`web_search "Canada"`. Its reply began as follows:

> **Canada** is a country in North America. Its ten provinces and three
> territories extend from the Atlantic Ocean to the Pacific Ocean and northward
> into the Arctic Ocean, making it the **second-largest country by total
> area**, with the **longest coastline** of any country.

The reply cited its source, https://en.wikipedia.org/wiki/Canada.

## Read the `kavisekhon.com` Site

This example fetches a site that the policy allows. kavisekhon.com is a
single-page app: its HTML is an empty shell, and the page loads its content
from a JSON API at
`https://kavi-api-kavi-sekhon-276359988851.us-central1.run.app/api/data/`. The
system prompt tells the model to fetch that API directly.

**Prompt:**

```text
What is the site kavisekhon.com about?
```

Every harness finished in 4 LLM calls and 3 `shell` tool calls. Each fetched
the API with `curl`, for example:

```sh
curl -s https://kavi-api-kavi-sekhon-276359988851.us-central1.run.app/api/data/ | head -c 3000
```

Each then piped the JSON into `python3` to count the entries by category. The
replies described the site as Kavi Sekhon's personal website: a catalog of 218
entries, each with a category, a title, and a link, mostly to demo repositories
on GitHub. The largest categories included Swift, Kubernetes, Databases, and
Google Cloud.

## See a Request That the Policy Blocks

This example shows what the sandbox does with a site that the policy doesn't
allow.

**Prompt:**

```text
Fetch https://example.com from the sandbox with curl, wget, and python3, and
show me each error.
```

Each program fails, and the model sees the error in the tool output. These
errors come from running the same commands directly in a sandbox on
`openshell-sandbox:0.1.2`, with `openshell sandbox exec`:

| Program | Error |
|---|---|
| `curl` | `curl: (7) Failed to connect to example.com port 443 after 3 ms: Could not connect to server` |
| `wget` | `Connecting to example.com (example.com)\|198.18.0.5\|:443... failed: Permission denied.` |
| `python3` | `urllib.error.URLError: <urlopen error [Errno 13] Permission denied>` |

A `POST` to an allowed site, such as kavisekhon.com, gets `403`, because the
policy allows only read requests.

## What's Next

- To see why a request was allowed or refused, open the **Policies** tab, or
  see "How OpenShell Handles Network Traffic" in the [README](../README.md).
- To allow another site, add an endpoint to `sandbox/policy.yaml`, and then
  run `make test_sandbox`.
