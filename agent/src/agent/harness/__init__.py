"""Agent harnesses that a chat panel can run, behind one interface.

The package is split by role, and composed rather than inherited:

- `base`: the `Harness` interface, the `Turn` a harness runs, and `RunParams`.
- `drivers`: the only code that talks to outside systems. `SandboxShell` runs
  commands in OpenShell, and `CrusoeModel` builds clients for Crusoe Managed
  Inference.
- `nat`, `deep_agents`, `adk`: one adapter per harness. Each takes its drivers in its
  constructor, and turns its framework's event stream into `RunTracker` events.
- `orchestrator`: `HarnessRunner` holds the adapters, streams one turn's events, and
  owns the run's lifecycle. `build_runner` is the composition root that wires the
  real drivers from `Settings`.
"""

from agent.harness.base import Emit, Harness, HarnessId, RunParams, Turn
from agent.harness.orchestrator import HarnessRunner, build_runner

__all__ = ["Emit", "Harness", "HarnessId", "HarnessRunner", "RunParams", "Turn", "build_runner"]
