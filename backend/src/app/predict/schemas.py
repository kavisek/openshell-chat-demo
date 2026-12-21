from pydantic import BaseModel, Field

from app.config import Variant
from app.predict.service import Label


class PredictRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class PredictResponse(BaseModel):
    variant: Variant
    model: str
    label: Label
    score: float = Field(ge=-1.0, le=1.0)
    latency_ms: float


class InfoResponse(BaseModel):
    variant: Variant
    model: str
    hostname: str
