#!/usr/bin/env bash
# Checks the chat sandbox image: that it has what the web_search tool runs and what its
# OpenShell policy names. Builds the image locally and runs it without a network.
#
#   sandbox/test.sh            # or: make test_sandbox
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=openshell-sandbox:test
fail() { echo "FAIL: $*" >&2; exit 1; }
run() { docker run --rm --network none "$IMAGE" "$@"; }

if command -v openshell >/dev/null; then
  openshell policy lint policy.yaml
else
  echo "SKIP: openshell CLI not installed, so the policy isn't linted"
fi

docker build --quiet -t "$IMAGE" . >/dev/null
echo "Built $IMAGE from $(sed -n 's/^FROM //p' Dockerfile)"

# The policy names the programs that may use the network by exact path, so each must be
# at that path. (python3 is a symlink, and OpenShell checks the real file, python3.14.)
for path in $(sed -n 's/^ *- path: \(\/.*\)/\1/p' policy.yaml | sort -u); do
  run test -x "$path" || fail "the policy allows $path, which the image doesn't have"
done
run sh -c '[ "$(readlink -f /usr/bin/python3)" = /usr/bin/python3.14 ]' || fail "python3 isn't python3.14"
run wget --version >/dev/null || fail "wget is missing"
# wget's GnuTLS ignores SSL_CERT_FILE, so it reads the supervisor's CA bundle from wgetrc.
run grep -q '^ca_certificate = /run/openshell-supervisor-ca/' /etc/wgetrc || fail "wgetrc has no CA bundle"
run curl --version | grep -q 'Protocols:.* https' || fail "curl can't speak HTTPS"
run jq --version >/dev/null || fail "jq is missing"
run test -s /etc/ssl/certs/ca-certificates.crt || fail "the CA bundle is missing"

# The image carries the policy unchanged.
run cat /etc/openshell/policy.yaml | cmp -s - policy.yaml || fail "the image's policy differs from policy.yaml"

# Every filesystem path the policy names exists (/proc, /sys, and /dev are mounted at run time).
for path in $(sed -n '/^filesystem_policy:/,/^[a-z]/s/^ *- \(\/.*\)/\1/p' policy.yaml); do
  run test -e "$path" || fail "the policy names $path, which the image doesn't have"
done

# The image's jq runs the web_search filter the same way as the agent's tests expect.
PROGRAM=$(cd ../agent && uv run --quiet python -c 'from agent.harness.drivers import _JQ; print(_JQ)')
FIXTURE='{"query":{"pages":[{"index":2,"title":"B","fullurl":"u2"},{"index":1,"title":"A","fullurl":"u1","extract":"x"}]}}'
GOT=$(echo "$FIXTURE" | docker run --rm -i --network none "$IMAGE" jq -r "$PROGRAM")
[ "$GOT" = "$(printf '## A\nu1\nx\n\n## B\nu2\n')" ] || fail "jq printed: $GOT"
GOT=$(echo '{}' | docker run --rm -i --network none "$IMAGE" jq -r "$PROGRAM")
[ "$GOT" = "No results." ] || fail "jq printed: $GOT"

echo "Sandbox image checks passed: $(run sh -c '. /etc/os-release; echo $PRETTY_NAME'), $(run curl --version | head -1 | cut -d' ' -f1-2), $(run wget --version | head -1 | cut -d' ' -f1-3), $(run python3 --version), $(run jq --version)"
