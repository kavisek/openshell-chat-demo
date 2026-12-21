import pytest

from app.predict.service import predict_a, predict_b


@pytest.mark.parametrize(
    ("text", "label"),
    [("this is great", "positive"), ("this is terrible", "negative"), ("the sky", "neutral")],
)
def test_both_models_agree_on_simple_text(text: str, label: str) -> None:
    assert predict_a(text).label == label
    assert predict_b(text).label == label


def test_model_b_handles_negation_and_model_a_does_not() -> None:
    assert predict_a("not good").label == "positive"
    assert predict_b("not good").label == "negative"
