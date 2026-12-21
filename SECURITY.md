# Security Policy

## Report a Vulnerability

Don't open a public issue for a security problem.

Report it privately through GitHub: on this repository's **Security** tab,
click **Report a vulnerability**. Include the commit you tested, the steps to
reproduce the problem, and the impact you expect.

This is a demo maintained by one person, so responses are best effort. You can
expect an acknowledgement within 7 days. Once a fix is merged, you're credited
in the commit or release notes, unless you'd rather stay anonymous.

## Supported Versions

Only the latest commit on `main` receives security fixes.

## Scope

This project runs on a local kind cluster, and isn't hardened for production.
For example, the Argo CD login (`argo` / `argo`) is a local default, and the
OpenShell supervisor pods allow all egress (see "Restrict Supervisor Egress" in
the README). Reports about those defaults are welcome, but expect them to be
documented rather than changed.
