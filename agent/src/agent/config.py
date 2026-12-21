from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_MTLS_DIR = Path.home() / ".config/openshell/gateways/demo-openshell/mtls"


class Settings(BaseSettings):
    """Agent service settings.

    The defaults run the agent on the host against the kind cluster: the gateway on
    its NodePort and the client certificates that `make openshell_connect` writes.
    The Deployment overrides them with in-cluster addresses and a mounted Secret.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The NAT workflow: the LLM, the tools, and the agent. Reads the OLLAMA_* variables.
    workflow_file: Path = Path("workflow.yml")

    # OpenShell gateway (gRPC over mTLS) that runs the agent's tool calls.
    openshell_endpoint: str = "127.0.0.1:9004"
    openshell_mtls_dir: Path = _DEFAULT_MTLS_DIR
    openshell_workspace: str = "default"
    # The image of each chat's sandbox: OpenShell's default image plus curl and jq, with
    # the Wikipedia-only policy baked in (sandbox/). Empty uses the gateway's default.
    sandbox_image: str = "openshell-sandbox:0.1.1"

    # The shell tool that every harness uses to run commands in a chat's sandbox.
    shell_timeout_seconds: int = 60
    shell_max_output_chars: int = 8000

    # Chat history. Postgres stores it, and Redis caches reads. Without a database
    # URL the history endpoints return 503, and the frontend keeps chats in the
    # browser instead. Without a Redis URL, reads go straight to Postgres.
    database_url: SecretStr | None = None
    redis_url: str | None = None
    cache_ttl_seconds: int = 300


settings = Settings()
