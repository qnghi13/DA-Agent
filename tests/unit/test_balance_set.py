"""The balance question set: dev-shop questions about what remains at the end of a day."""

import json
from pathlib import Path

from eval.splits.add_balance_set import add_balance_set, balance_question_ids

ROWS = [
    {"id": "q1", "business_id": "s1", "question": "Đến hết ngày 12/11, còn bao nhiêu khách nợ?"},
    {"id": "q2", "business_id": "s1", "question": "tinh den het ngay hom nay cong no la bao nhieu"},
    {"id": "q3", "business_id": "s1", "question": "Tồn kho cuối ngày của sữa là bao nhiêu?"},
    {"id": "q4", "business_id": "s1", "question": "Lô gần hết hạn nhất có hạn dùng ngày nào?"},
    {"id": "q5", "business_id": "s2", "question": "Còn mấy hộp Panadol cuối ngày hôm nay?"},
    {"id": "q6", "business_id": "s2", "question": "Tháng này thu hồi được bao nhiêu tiền công nợ?"},
    {"id": "q7", "business_id": "s2", "question": "Doanh thu tháng 5 là bao nhiêu?"},
    {"id": "q8", "business_id": "held", "question": "Còn bao nhiêu khách đang nợ?"},
    {"id": "q9", "business_id": "s2", "question": "Khách nào đang nợ nhiều nhất?"},
]


def test_only_dev_balance_questions_outside_other_sets_are_drawn() -> None:
    ids = balance_question_ids(ROWS, dev_shops=["s1", "s2"], taken={"q9"}, size=10, per_shop=10)

    assert ids == ["q1", "q2", "q3", "q4", "q5"]


def shops_of(ids: list[str]) -> list[str]:
    return [next(r["business_id"] for r in ROWS if r["id"] == i) for i in ids]


def test_at_most_per_shop_from_each_shop() -> None:
    ids = balance_question_ids(ROWS, dev_shops=["s1", "s2"], taken={"q9"}, size=10, per_shop=2)

    assert sorted(shops_of(ids)) == ["s1", "s1", "s2"]


def test_at_most_size_in_all() -> None:
    ids = balance_question_ids(ROWS, dev_shops=["s1", "s2"], taken=set(), size=3, per_shop=10)

    assert len(ids) == 3 and "s2" in shops_of(ids)


def test_the_draw_is_deterministic() -> None:
    first = balance_question_ids(ROWS, dev_shops=["s1", "s2"], taken=set(), size=3, per_shop=2)

    assert first == balance_question_ids(
        ROWS, dev_shops=["s1", "s2"], taken=set(), size=3, per_shop=2
    )


def test_adding_the_set_leaves_everything_else_as_it_was(tmp_path: Path) -> None:
    splits = {
        "seed": 1,
        "dev_shops": ["s1", "s2"],
        "holdout_shops": ["held"],
        "question_sets": {"regression": ["q9"], "smoke": ["q9"]},
    }
    path = tmp_path / "splits.json"
    path.write_text(json.dumps(splits, indent=2) + "\n", encoding="utf-8")

    add_balance_set(path, ROWS, size=10, per_shop=10)

    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["question_sets"]["balance"] == ["q1", "q2", "q3", "q4", "q5"]
    del written["question_sets"]["balance"]
    assert written == splits
