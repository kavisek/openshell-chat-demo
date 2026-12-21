# Contributing to OpenShell Chat Demo

This guide is for developers who want to change this project. It covers setup,
the checks a change must pass, and how to open a pull request.

## Set Up Your Environment

The full setup, with the tools to install and the Crusoe API key, is in the
README's [Before You Begin](README.md#before-you-begin) section. In short:

```sh
git clone https://github.com/kavisek/openshell-chat-demo.git
cd openshell-chat-demo
cp .env.example .env    # then set CRUSOE_API_KEY
make start
```

`make start` creates a local kind cluster, builds and loads the images, deploys
every app through Argo CD, and runs the health checks.

## Run the Checks

To run the linters, type checkers, and tests of every service, run:

```sh
make test
```

The agent's integration tests start Postgres in a container, so they need
Docker. To run only them:

```sh
cd agent && uv run pytest -m integration
```

If you change `sandbox/`, also run the sandbox image check, which needs Docker:

```sh
make test_sandbox
```

## Make a Change

1. For anything bigger than a small fix, open an issue first, so we can agree
   on the approach.
2. Fork the repository, and create a branch: `git switch -c feat/my-change`.
3. When you change a service's code, bump its image tag in the `Makefile`, in
   its manifest, and in its `package.json` or `pyproject.toml`. Argo CD deploys
   only committed files, and kind never pulls a tag it already has.
4. Add or update tests, and make sure `make test` passes.
5. Write documentation in the style of the Google Cloud documentation, without
   emojis.
6. Open a pull request against `main`, and fill in the template.

## License

By contributing, you agree that your contributions are licensed under the
project's [MIT License](LICENSE).
