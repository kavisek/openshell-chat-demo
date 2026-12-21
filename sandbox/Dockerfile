# The image of every chat sandbox. It's OpenShell's default sandbox image plus curl and
# jq, which the agents' web_search tool runs, and the policy that the sandbox's
# supervisor enforces. Built and loaded into kind with `make images`.
FROM nvcr.io/nvidia/base/ubuntu:24.04

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl jq ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# OpenShell reads the sandbox's policy from this file when the create request has none.
COPY policy.yaml /etc/openshell/policy.yaml
