import socket
import time

from fastapi import APIRouter

from app.config import settings
from app.predict import service
from app.predict.schemas import InfoResponse, PredictRequest, PredictResponse

router = APIRouter()


@router.get("/info", response_model=InfoResponse)
def info() -> InfoResponse:
    variant = settings.model_variant
    return InfoResponse(
        variant=variant, model=service.MODEL_NAMES[variant], hostname=socket.gethostname()
    )


# Plain def: the model is CPU-bound, so FastAPI runs it in the threadpool.
@router.post("/predict", response_model=PredictResponse)
def predict(payload: PredictRequest) -> PredictResponse:
    variant = settings.model_variant
    start = time.perf_counter()
    result = service.predict(variant, payload.text)
    latency_ms = (time.perf_counter() - start) * 1000
    return PredictResponse(
        variant=variant,
        model=service.MODEL_NAMES[variant],
        label=result.label,
        score=result.score,
        latency_ms=round(latency_ms, 3),
    )
