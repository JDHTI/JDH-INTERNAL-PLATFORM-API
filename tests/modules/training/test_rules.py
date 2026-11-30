"""Pure rules of the training routes: assignment, locks, completion and grading."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import InvalidInputError
from app.modules.training.domain.entities import (
    ATTENDED,
    AVAILABLE,
    COMPLETED,
    ENLACE,
    LOCKED,
    Attempt,
    Membership,
    Question,
    QuizQuestion,
    Route,
    Section,
    Step,
    check_order,
    clean_quiz,
    clean_url,
    completed_at,
    grade,
    is_assigned,
    is_complete,
    progress,
    sees_section,
    slugify,
    visible_steps,
)

T0 = datetime(2026, 11, 30, 8, tzinfo=UTC)
COMERCIAL, CALL_CENTER, TI = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
EJECUTIVO, OPERADOR, ANALISTA = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def step(section_id, n, quiz=False) -> Step:
    questions = (
        [Question(uuid.uuid4(), "¿?", ["a", "b"], 1), Question(uuid.uuid4(), "¿?", ["a", "b"], 0)]
        if quiz
        else []
    )
    return Step(
        uuid.uuid4(),
        section_id,
        n,
        ENLACE,
        f"Paso {n}",
        url="https://x.co",
        passing_score=80 if quiz else None,
        questions=questions,
    )


def route(*sections: tuple[str, bool, list, int], general=False) -> Route:
    route_id = uuid.uuid4()
    built = []
    for n, (title, everyone, roles, steps) in enumerate(sections, start=1):
        section_id = uuid.uuid4()
        built.append(
            Section(
                section_id,
                route_id,
                title,
                n,
                everyone,
                roles,
                [step(section_id, i) for i in range(1, steps + 1)],
            )
        )
    return Route(
        route_id,
        "r",
        "Comercial y Call Center",
        None,
        None if general else COMERCIAL,
        general,
        True,
        T0,
        T0,
        [] if general else [COMERCIAL, CALL_CENTER],
        built,
    )


def attempt(step_id, score, passed, minutes) -> Attempt:
    return Attempt(
        uuid.uuid4(),
        uuid.uuid4(),
        step_id,
        [0],
        score,
        passed,
        1,
        2,
        T0 + timedelta(minutes=minutes),
    )


COMMERCIAL = route(
    ("Políticas comerciales", True, [], 1), ("Especialistas comerciales", False, [EJECUTIVO], 2)
)


def test_a_member_of_any_audience_area_is_assigned_and_others_are_not() -> None:
    assert is_assigned(COMMERCIAL, [Membership(CALL_CENTER, OPERADOR)])
    assert not is_assigned(COMMERCIAL, [Membership(TI, ANALISTA)])
    assert is_assigned(route(("SIG", True, [], 3), general=True), [])


def test_a_section_for_everyone_or_with_the_role_is_seen() -> None:
    policies, specialists = COMMERCIAL.sections
    operator = [Membership(CALL_CENTER, OPERADOR)]
    executive = [Membership(COMERCIAL, EJECUTIVO)]

    assert sees_section(COMMERCIAL, policies, operator)
    assert not sees_section(COMMERCIAL, specialists, operator)
    assert sees_section(COMMERCIAL, specialists, executive)
    # A role listed for the section does not count from an area outside the audience.
    assert not sees_section(COMMERCIAL, policies, [Membership(TI, EJECUTIVO)])
    assert sees_section(COMMERCIAL, specialists, [], preview=True)
    assert [s.title for _, s in visible_steps(COMMERCIAL, operator)] == ["Paso 1"]
    assert len(visible_steps(COMMERCIAL, executive)) == 3


def test_a_direct_assignment_gives_every_section_whatever_the_area() -> None:
    outsider = [Membership(TI, ANALISTA)]
    operator = [Membership(CALL_CENTER, OPERADOR)]

    assert is_assigned(COMMERCIAL, outsider, direct=True)
    assert len(visible_steps(COMMERCIAL, outsider, direct=True)) == 3
    # Assigned by area and directly: the direct assignment wins and shows every section.
    assert len(visible_steps(COMMERCIAL, operator)) == 1
    assert len(visible_steps(COMMERCIAL, operator, direct=True)) == 3
    executive_first = progress(COMMERCIAL, outsider, {}, {}, direct=True)
    assert [p.status for p in executive_first] == [AVAILABLE, LOCKED, LOCKED]


def test_steps_unlock_in_order_and_the_first_incomplete_one_is_available() -> None:
    executive = [Membership(COMERCIAL, EJECUTIVO)]
    first, second, third = (s for _, s in visible_steps(COMMERCIAL, executive))

    nothing = progress(COMMERCIAL, executive, {}, {})
    after_one = progress(COMMERCIAL, executive, {first.id: T0}, {})
    attended_second = progress(COMMERCIAL, executive, {first.id: T0, second.id: T0}, {})

    assert [p.status for p in nothing] == [AVAILABLE, LOCKED, LOCKED]
    assert [p.status for p in after_one] == [COMPLETED, AVAILABLE, LOCKED]
    assert [p.status for p in attended_second] == [COMPLETED, COMPLETED, AVAILABLE]
    assert after_one[0].completed_at == T0
    assert third.id == attended_second[2].step.id


def test_a_locked_route_keeps_every_step_locked_and_preview_unlocks_everything() -> None:
    executive = [Membership(COMERCIAL, EJECUTIVO)]

    locked = progress(COMMERCIAL, executive, {}, {}, route_locked=True)
    preview = progress(COMMERCIAL, [], {}, {}, preview=True, route_locked=True)

    assert {p.status for p in locked} == {LOCKED}
    assert [p.status for p in preview] == [AVAILABLE, AVAILABLE, AVAILABLE]


def test_a_quiz_step_completes_with_the_first_passed_attempt() -> None:
    quiz = step(uuid.uuid4(), 1, quiz=True)
    tries = [attempt(quiz.id, 50, False, 1), attempt(quiz.id, 100, True, 5)]

    assert completed_at(quiz, None, tries) is None
    assert completed_at(quiz, T0, tries[:1]) is None
    assert completed_at(quiz, T0, tries) == T0 + timedelta(minutes=5)


def test_an_attended_quiz_step_is_attended_until_it_is_passed() -> None:
    section_id = uuid.uuid4()
    quiz = step(section_id, 1, quiz=True)
    single = Route(
        uuid.uuid4(),
        "q",
        "Q",
        None,
        COMERCIAL,
        False,
        True,
        T0,
        T0,
        [COMERCIAL],
        [Section(section_id, uuid.uuid4(), "S", 1, True, [], [quiz])],
    )
    me = [Membership(COMERCIAL, EJECUTIVO)]
    failed = progress(single, me, {quiz.id: T0}, {quiz.id: [attempt(quiz.id, 50, False, 1)]})
    passed = progress(single, me, {quiz.id: T0}, {quiz.id: [attempt(quiz.id, 90, True, 2)]})

    assert (failed[0].status, failed[0].best_score) == (ATTENDED, 50)
    assert (passed[0].status, passed[0].best_score) == (COMPLETED, 90)
    assert is_complete(passed) and not is_complete(failed) and is_complete([])


def test_grading_rounds_half_up_and_checks_the_answers() -> None:
    questions = [Question(uuid.uuid4(), "¿?", ["a", "b", "c"], i % 3) for i in range(3)]

    result = grade(questions, [0, 1, 0], 60)

    assert (result.correct_count, result.total, result.score, result.passed) == (2, 3, 67, True)
    assert grade(questions, [0, 1, 2], 100).passed
    assert not grade(questions[:2], [1, 0], 1).passed
    with pytest.raises(InvalidInputError):
        grade(questions, [0, 1], 60)
    with pytest.raises(InvalidInputError):
        grade(questions, [0, 1, 3], 60)
    with pytest.raises(InvalidInputError):
        grade(questions, [0, -1, 2], 60)


def test_a_quiz_needs_a_score_and_questions_or_neither() -> None:
    question = QuizQuestion("  ¿Qué  es el SIG? ", ["Un sistema", " Otra cosa "], 0)

    assert clean_quiz(None, []) == (None, [])
    score, questions = clean_quiz(80, [question])
    assert score == 80 and questions[0].text == "¿Qué es el SIG?"
    assert questions[0].options == ["Un sistema", "Otra cosa"]
    for passing, items in (
        (None, [question]),
        (80, []),
        (101, [question]),
        (80, [QuizQuestion("¿?", ["solo una"], 0)]),
        (80, [QuizQuestion("¿?", ["a", "b"], 2)]),
        (80, [QuizQuestion("¿?", ["a", "  "], 0)]),
        (80, [QuizQuestion("¿?", list("abcdefg"), 0)]),
    ):
        with pytest.raises(InvalidInputError):
            clean_quiz(passing, items)


def test_links_must_be_http_and_slugs_are_ascii() -> None:
    assert clean_url(" https://intranet.jdh.local/sig ") == "https://intranet.jdh.local/sig"
    for bad in ("ftp://x.co", "javascript:alert(1)", "intranet", "https://", None):
        with pytest.raises(InvalidInputError):
            clean_url(bad)
    assert slugify("Administrativa, Financiera y TI") == "administrativa-financiera-y-ti"
    assert slugify("Logística — Bodega Ñ") == "logistica-bodega-n"
    assert slugify("¡¡!!") == "ruta"


def test_an_order_must_name_every_item_once() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()

    assert check_order([a, b], [b, a], "tramo") == [b, a]
    for wrong in ([a], [a, a, b], [a, b, uuid.uuid4()]):
        with pytest.raises(InvalidInputError):
            check_order([a, b], wrong, "tramo")
