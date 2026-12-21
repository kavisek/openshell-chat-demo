"""Two toy sentiment models that stand in for real inference backends.

Model A is a plain word-count lexicon. Model B adds weights, negation handling,
and intensifiers, so the two arms disagree on some inputs and an A/B
comparison has something to measure.
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.config import Variant

Label = Literal["positive", "negative", "neutral"]

_TOKEN = re.compile(r"[a-z']+")

_POSITIVE = {"good", "great", "excellent", "love", "happy", "fast", "nice", "amazing", "like"}
_NEGATIVE = {"bad", "terrible", "awful", "hate", "sad", "slow", "broken", "poor", "dislike"}

_WEIGHTS_B = {
    "excellent": 2.0,
    "amazing": 2.0,
    "love": 1.5,
    "great": 1.5,
    "terrible": 2.0,
    "awful": 2.0,
    "hate": 1.5,
    "broken": 1.5,
}
_NEGATIONS = {"not", "no", "never", "don't", "isn't", "wasn't", "can't"}
_INTENSIFIERS = {"very": 1.5, "really": 1.5, "extremely": 2.0}

MODEL_NAMES: dict[Variant, str] = {"a": "lexicon-v1", "b": "lexicon-v2-negation"}


@dataclass(frozen=True)
class Prediction:
    label: Label
    score: float


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _label(score: float, threshold: float) -> Label:
    if score > threshold:
        return "positive"
    if score < -threshold:
        return "negative"
    return "neutral"


def predict_a(text: str) -> Prediction:
    tokens = _tokens(text)
    pos = sum(t in _POSITIVE for t in tokens)
    neg = sum(t in _NEGATIVE for t in tokens)
    total = pos + neg
    score = 0.0 if total == 0 else (pos - neg) / total
    return Prediction(_label(score, 0.0), round(score, 4))


def predict_b(text: str) -> Prediction:
    raw = 0.0
    magnitude = 0.0
    flip = False
    boost = 1.0
    for token in _tokens(text):
        if token in _NEGATIONS:
            flip = True
            continue
        if token in _INTENSIFIERS:
            boost = _INTENSIFIERS[token]
            continue
        polarity = 1 if token in _POSITIVE else -1 if token in _NEGATIVE else 0
        if polarity:
            weight = _WEIGHTS_B.get(token, 1.0) * boost
            raw += -polarity * weight if flip else polarity * weight
            magnitude += weight
        flip = False
        boost = 1.0
    score = 0.0 if magnitude == 0 else raw / magnitude
    return Prediction(_label(score, 0.2), round(score, 4))


def predict(variant: Variant, text: str) -> Prediction:
    return predict_a(text) if variant == "a" else predict_b(text)
