from mrl.answer.assistant import NO_ANSWER, Answer, Source
from mrl.evaluate.dataset import Question
from mrl.evaluate.metrics import grade, summarise
from mrl.evaluate.run import spread

NUMBER = Question("1", "BMO net income 2025?", "number", "test", "BMO", [8.725e9], "net income")
UNANSWERABLE = Question("2", "BMO net income 2035?", "unanswerable", "test")


def answer(text, passage="| Net income | $8,725 |"):
    return Answer("q", text, [Source(1, "BMO", "40-F", 2025, "FY", "s", "u", passage, True)])


def test_number_grading_requires_right_value_and_scale():
    verdict = lambda t: grade(NUMBER, answer(t)).verdict
    assert verdict("It was $8,725 million [1].") == "correct"
    assert verdict("It was $8.7 billion [1].") == "correct"
    assert verdict("It was $8,725 [1].") == "wrong"  # off by a million
    assert verdict("It was $7,327 million [1].") == "wrong"
    assert verdict(NO_ANSWER) == "refused"
    assert grade(NUMBER, answer(NO_ANSWER)).retrieved
    assert not grade(NUMBER, answer(NO_ANSWER, "| Revenue | 1 |")).retrieved


def test_unanswerable_needs_a_refusal():
    assert grade(UNANSWERABLE, answer(NO_ANSWER)).verdict == "correct"
    assert grade(UNANSWERABLE, answer("It was $9 billion [1].")).verdict == "wrong"


def test_summary_and_spread():
    graded = [grade(NUMBER, answer(t)) for t in ("$8,725 million [1]", "$1,111 million [1]", NO_ANSWER, NO_ANSWER)]
    s = summarise(graded)
    assert (s["number_accuracy"], s["number_wrong"], s["number_refused"]) == (0.25, 0.25, 0.5)
    many = [Question(str(i), "q", "number", "dev") for i in range(50)] + [UNANSWERABLE]
    assert len(spread(many, 10)) == 10 and UNANSWERABLE in spread(many, 10)
