import pytest

from app.config import Variant
from app.predict.service import MODEL_NAMES, Prediction, predict, predict_a, predict_b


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


@pytest.mark.parametrize("text", ["", "the sky is blue", "1234 !!!"])
def test_text_without_sentiment_words_is_neutral_with_zero_score(text: str) -> None:
    for model in (predict_a, predict_b):
        assert model(text) == Prediction("neutral", 0.0)


@pytest.mark.parametrize(
    "text",
    ["great", "terrible", "not good", "very bad and really great", "I LOVE it, it's AMAZING"],
)
def test_scores_stay_between_minus_one_and_one(text: str) -> None:
    for model in (predict_a, predict_b):
        assert -1.0 <= model(text).score <= 1.0


def test_model_b_weights_strong_words_over_weak_ones() -> None:
    # "terrible" (2.0) outweighs "good" (1.0) in B; A counts one word each, a tie.
    assert predict_a("good but terrible").label == "neutral"
    assert predict_b("good but terrible").label == "negative"


def test_model_b_negation_only_flips_the_next_sentiment_word() -> None:
    assert predict_b("not bad").label == "positive"
    assert predict_b("not bad, it is great").label == "positive"
    assert predict_b("never slow and never broken").label == "positive"


def test_model_b_intensifier_boosts_only_the_next_word() -> None:
    plain = predict_b("good and bad and bad")
    boosted = predict_b("extremely good and bad and bad")
    assert plain.label == "negative"
    assert boosted.score > plain.score


def test_tokens_are_case_insensitive() -> None:
    assert predict_a("GREAT") == predict_a("great")
    assert predict_b("NOT GOOD") == predict_b("not good")


@pytest.mark.parametrize(("variant", "model"), [("a", predict_a), ("b", predict_b)])
def test_predict_dispatches_on_the_variant(variant: Variant, model: object) -> None:
    assert predict(variant, "not good") == model("not good")  # type: ignore[operator]


def test_each_variant_has_a_model_name() -> None:
    assert set(MODEL_NAMES) == {"a", "b"}
    assert MODEL_NAMES["a"] != MODEL_NAMES["b"]
