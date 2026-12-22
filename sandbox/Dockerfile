# The image of every chat sandbox. It's OpenShell's default sandbox image plus the tools
# the agents' shell tool calls use (curl and jq, which web_search runs, plus wget and
# Python 3), and the policy that the sandbox's supervisor enforces. Built and loaded
# into kind with `make images`.
FROM nvcr.io/nvidia/base/ubuntu:26.04

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl wget jq python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# wget uses GnuTLS, which ignores SSL_CERT_FILE, so point it at the CA bundle that
# OpenShell mounts: it includes the supervisor's CA, which signs the TLS connections
# the supervisor inspects. curl and Python read SSL_CERT_FILE.
RUN echo "ca_certificate = /run/openshell-supervisor-ca/material/ca-bundle.crt" >> /etc/wgetrc

# OpenShell reads the sandbox's policy from this file when the create request has none.
COPY policy.yaml /etc/openshell/policy.yaml
