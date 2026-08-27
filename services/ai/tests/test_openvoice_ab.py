from services.ai.scripts.evaluate_openvoice_ab import decide_openvoice


def row(speaker: float, pronunciation: float = 1.0, boundary: bool = True) -> dict:
    return {
        "speaker_similarity_mean": speaker,
        "pronunciation_score": pronunciation,
        "boundary_words_match": boundary,
    }


def test_openvoice_requires_absolute_quality_and_identity_gain() -> None:
    aggregate, decision = decide_openvoice(
        [row(0.82), row(0.83), row(0.81)],
        [row(0.76), row(0.77), row(0.78)],
        [row(0.40), row(0.42), row(0.41)],
        0.75,
    )

    assert decision == "manual_review"
    assert aggregate["identity_win"] is True
    assert aggregate["openvoice_hard_gates"] == [True, True, True]


def test_openvoice_rejects_voice_below_absolute_threshold() -> None:
    aggregate, decision = decide_openvoice(
        [row(0.60), row(0.61), row(0.59)],
        [row(0.55), row(0.56), row(0.54)],
        [row(0.40), row(0.41), row(0.39)],
        0.75,
    )

    assert decision == "openvoice_rejected"
    assert aggregate["openvoice_hard_gates"] == [False, False, False]


def test_openvoice_rejects_pronunciation_or_boundary_regression() -> None:
    aggregate, decision = decide_openvoice(
        [row(0.82), row(0.83, pronunciation=0.90), row(0.84, boundary=False)],
        [row(0.76), row(0.77), row(0.78)],
        [row(0.40), row(0.42), row(0.41)],
        0.75,
    )

    assert decision == "openvoice_rejected"
    assert aggregate["openvoice_hard_gates"] == [True, False, False]
