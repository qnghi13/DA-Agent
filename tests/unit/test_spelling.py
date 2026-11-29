"""Spellings of one value in a text column, merged by code without a dictionary (ADR 0056).

The examples are made up, with the kinds of mess found in the dev shops: case, doubled spaces, a
space before a unit, old and new tone placement, names typed without accents, and ids padded
with non-breaking spaces.
"""

from da_agent.ingestion.spelling import merge_spellings


def mapping(counts: dict[str, int]) -> dict[str, str]:
    return {v: m.canonical for m in merge_spellings(counts) for v in m.variants}


def test_case_and_spaces_join_the_most_frequent_spelling() -> None:
    merges = merge_spellings(
        {"Bánh quy bơ": 10, "BÁNH QUY BƠ": 3, "Bánh  quy bơ": 2, " Bánh quy bơ ": 1}
    )

    assert len(merges) == 1
    assert merges[0].canonical == "Bánh quy bơ"
    assert sorted(merges[0].variants) == sorted(["BÁNH QUY BƠ", "Bánh  quy bơ", " Bánh quy bơ "])
    assert merges[0].rows == 6


def test_a_space_before_a_unit_is_the_same_spelling() -> None:
    assert mapping({"Nước suối 500ml": 5, "Nước suối 500 ml": 2}) == {
        "Nước suối 500 ml": "Nước suối 500ml"
    }


def test_old_and_new_tone_placement_are_the_same_word() -> None:
    assert mapping({"Gạch Hòa Bình": 5, "Gạch Hoà Bình": 2}) == {"Gạch Hoà Bình": "Gạch Hòa Bình"}
    assert mapping({"hủy": 3, "Huỷ": 1}) == {"Huỷ": "hủy"}


def test_a_name_typed_without_accents_joins_the_one_accented_spelling() -> None:
    assert mapping({"Ống nhựa phi 21 Tiền Phong": 100, "Ong nhua phi 21 Tien Phong": 7}) == {
        "Ong nhua phi 21 Tien Phong": "Ống nhựa phi 21 Tiền Phong"
    }
    assert mapping({"Muối hạt Đồng Nai 1kg": 9, "Muoi hat Dong Nai 1 kg": 2}) == {
        "Muoi hat Dong Nai 1 kg": "Muối hạt Đồng Nai 1kg"
    }


def test_the_accented_spelling_wins_even_when_rarer() -> None:
    assert mapping({"Keo gung que": 50, "Kẹo gừng que": 10, "KẸO GỪNG QUE": 1}) == {
        "Keo gung que": "Kẹo gừng que",
        "KẸO GỪNG QUE": "Kẹo gừng que",
    }


def test_two_different_accented_spellings_keep_the_unaccented_one_apart() -> None:
    """Lê and Lệ are different names; "Le" could be either, so code does not guess."""
    assert mapping({"Lê Văn An": 5, "Lệ Văn An": 3, "Le Van An": 2}) == {}


def test_near_names_that_are_different_things_stay_apart() -> None:
    counts = {"Nước cam (M)": 5, "Nước cam (L)": 4, "Ống D21": 3, "Ống D27": 2, "SP0101": 1}
    counts |= {"SP0107": 1, "Phạm Văn Bình": 2, "Phan Văn Bình": 2}

    assert merge_spellings(counts) == []


def test_unaccented_spellings_merge_by_case_alone() -> None:
    assert mapping({"Sting": 3, "STING": 1}) == {"STING": "Sting"}


def test_ties_are_broken_the_same_way_every_time() -> None:
    first = mapping({"Sting": 2, "STING": 2})
    second = mapping({"STING": 2, "Sting": 2})

    assert first == second
    assert len(first) == 1


def test_the_canonical_spelling_never_keeps_stray_spaces() -> None:
    """Exports pad ids with non-breaking spaces; the padded spelling can be the most frequent."""
    assert mapping({"DH0042 \xa0": 2, "DH0042": 1}) == {"DH0042 \xa0": "DH0042"}
    assert mapping({"Sting  330ml": 5, "Sting 330 ml": 1}) == {
        "Sting  330ml": "Sting 330ml",
        "Sting 330 ml": "Sting 330ml",
    }


def test_a_padded_value_with_no_other_spelling_is_trimmed() -> None:
    assert mapping({"\xa0NV007": 1, "NV008": 3}) == {"\xa0NV007": "NV007"}


def test_blank_cells_are_not_spellings() -> None:
    assert merge_spellings({"": 4, "  ": 2, "Sting": 1}) == []
