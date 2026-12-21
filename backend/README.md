# Inference server

A FastAPI server that serves one of two toy sentiment models. `MODEL_VARIANT`
selects the model:

- `a`: `lexicon-v1`, which counts positive and negative words.
- `b`: `lexicon-v2-negation`, which adds word weights, negation, and intensifiers.

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness check. |
| `GET` | `/v1/info` | The variant, model name, and pod hostname. |
| `POST` | `/v1/predict` | Classifies `{"text": "..."}` and returns the label, score, and latency. |

## Run locally

```sh
uv sync
MODEL_VARIANT=b uv run fastapi dev src/app/main.py
```

## Run the checks

```sh
uv run ruff check . && uv run mypy src && uv run pytest
```
