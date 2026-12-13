import enum
import json
import pathlib
import typing
from collections.abc import Iterable, Mapping, Sequence

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from strto import StrToTypeParser, core, get_parser


class Choice(enum.Enum):
    RED = 1
    BLUE = 2


def test_len_and_getitem(parser: StrToTypeParser) -> None:
    assert len(parser) > 0
    int_parser = parser[int]
    assert callable(int_parser)
    assert callable(parser.get(int))
    parse_int = parser.get_parse_func(int)
    assert parse_int("7") == 7
    assert repr(parse_int) == "parser[int]"
    parser.extend({complex: complex})
    assert parser.parse("1+2j", complex) == complex(1, 2)


def test_parse_none_returns_none(parser: StrToTypeParser) -> None:
    assert parser.parse(None, type(None)) is None


def test_is_supported_variants(parser: StrToTypeParser) -> None:
    assert parser.is_supported(list[int])
    assert parser.is_supported(tuple[int])
    assert parser.is_supported(tuple[int, ...])
    assert parser.is_supported(tuple[int, str])
    assert parser.is_supported(int | str)
    assert not parser.is_supported(Iterable[str])
    assert not parser.is_supported(Sequence[int])
    assert not parser.is_supported(Mapping[str, int])
    assert not parser.is_supported(tuple[()])
    assert not parser.is_supported(set[()])
    assert not parser.is_supported(typing.Type[int])  # noqa: UP006


def test_is_supported_handles_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()

    def boom(t: typing.Any) -> bool:
        if t is sentinel:
            raise TypeError

        return False

    parser = core.StrToTypeParser()
    monkeypatch.setattr(core, "is_generic_alias", boom)
    assert parser.is_supported(sentinel) is False


def test_parse_alias_mapping_error() -> None:
    parser = core.StrToTypeParser({int: int, str: str, dict: dict})
    with pytest.raises(ValueError, match="invalid JSON object"):
        parser.parse("{", dict[str, int])


@given(number=st.integers(min_value=0, max_value=10**30), padding=st.integers(1, 12))
@example(number=0, padding=1)
def test_parse_mapping_rejects_converted_key_collisions(number: int, padding: int) -> None:
    value = json.dumps({str(number): "left", "0" * padding + str(number): "right"})
    parser = get_parser(from_file=False)

    with pytest.raises((ValueError, TypeError)):
        parser.parse(value, dict[int, str])


def test_parse_alias_abstract_collection_error(parser: StrToTypeParser) -> None:
    with pytest.raises(TypeError, match="unsupported abstract iterable type"):
        parser.parse("1,2", Sequence[int])

    with pytest.raises(TypeError, match="unsupported abstract mapping type"):
        parser.parse('{"a": 1}', Mapping[str, int])


def test_parse_alias_tuple_length_mismatch(parser: StrToTypeParser) -> None:
    with pytest.raises(ValueError, match="expected 3 items"):
        parser.parse("1,2", tuple[int, int, int])


def test_parse_alias_unsupported_origin() -> None:
    parser = core.StrToTypeParser({int: int})
    with pytest.raises(TypeError):
        parser.parse("value", typing.Type[int])  # noqa: UP006


def test_parse_union_error(parser: StrToTypeParser) -> None:
    with pytest.raises(ValueError, match="tried types") as exc:
        parser.parse("not-a-number", int | float)

    assert "tried types" in str(exc.value)


def test_parse_enum_success_and_error() -> None:
    parser = core.StrToTypeParser()
    parser.add(str, lambda v: v)
    assert parser.parse("RED", Choice) is Choice.RED

    with pytest.raises(ValueError, match="valid choices"):
        parser.parse("MISSING", Choice)


def test_parse_literal_success_and_error() -> None:
    parser = core.StrToTypeParser()
    parser.add(int, int)
    assert parser.parse("1", typing.Literal[1, 2]) == 1

    with pytest.raises(ValueError, match="valid choices"):
        parser.parse("nope", typing.Literal[1, 2])


def test_parse_special_type_error(parser: StrToTypeParser) -> None:
    with pytest.raises(TypeError):
        parser.parse("some-bytes", bytes)


def test_parse_array_with_int_annotation(parser: StrToTypeParser) -> None:
    import array
    import sys

    if sys.version_info < (3, 12):
        pytest.skip("array.array[T] not subscriptable before Python 3.12")

    result = parser.parse("1,2,3", array.array[int])
    assert result.typecode == "l"
    assert list(result) == [1, 2, 3]


def test_parse_array_with_float_annotation(parser: StrToTypeParser) -> None:
    import array
    import sys

    if sys.version_info < (3, 12):
        pytest.skip("array.array[T] not subscriptable before Python 3.12")

    result = parser.parse("1.5,2.5,3.5", array.array[float])
    assert result.typecode == "d"
    assert list(result) == [1.5, 2.5, 3.5]


def test_parse_array_with_ctypes_annotation(parser: StrToTypeParser) -> None:
    import array
    import ctypes
    import sys

    if sys.version_info < (3, 12):
        pytest.skip("array.array[T] not subscriptable before Python 3.12")

    result = parser.parse("1,2,3", array.array[ctypes.c_short])
    assert result.typecode == "h"
    assert list(result) == [1, 2, 3]


def test_parse_bare_array_infers_from_values(parser: StrToTypeParser) -> None:
    import array

    result = parser.parse("1,2,3", array.array)
    assert result.typecode == "l"
    assert list(result) == [1, 2, 3]


def test_parse_none_for_optional_returns_none(parser: StrToTypeParser) -> None:
    assert parser.parse(None, str | None) is None
    assert parser.parse(None, typing.Optional[int]) is None  # noqa: UP045
    assert get_parser(allow_class_init=True).parse(None, int | None) is None


def test_parse_union_falls_back_after_member_parse_errors(
    parser: StrToTypeParser, tmp_path: pathlib.Path
) -> None:
    missing = f"@{tmp_path / 'bob'}"
    missing_pair = f"@{tmp_path / 'alice'},@bob"
    assert parser.parse("1/0", int | str) == "1/0"
    assert parser.parse(missing, list | str) == missing
    assert parser.parse(missing_pair, list[str] | str) == missing_pair


def test_parse_any_nested(parser: StrToTypeParser) -> None:
    assert parser.parse('{"a": [1]}', dict[str, typing.Any]) == {"a": [1]}
    assert parser.parse("a,b", list[typing.Any]) == ["a", "b"]
    assert parser.parse("x", typing.Any | None) == "x"
    assert parser.is_supported(dict[str, typing.Any])


def test_parse_object_passes_values_through(parser: StrToTypeParser) -> None:
    item = object()
    assert parser.parse('[1, "x"]', list[object]) == [1, "x"]
    assert parser.parse('{"a": [1]}', dict[str, object]) == {"a": [1]}
    assert parser.parse(item, object) is item
    assert parser.is_supported(object)
    assert parser.is_supported(list[object])


def test_custom_parser_for_annotated_type_takes_priority() -> None:
    port = typing.Annotated[int, "port"]
    parser = get_parser()
    parser.add(port, lambda value: int(value) + 1000)
    assert parser.parse("80", port) == 1080
    assert parser.parse("1,2", list[port]) == [1001, 1002]
    assert parser.parse("80", int) == 80


def test_unhashable_annotated_metadata(parser: StrToTypeParser) -> None:
    annotated = typing.Annotated[int, {"unit": "s"}]
    assert parser.parse("5", annotated) == 5
    assert parser.is_supported(annotated)


def test_parse_none_rejected_for_non_optional_targets(parser: StrToTypeParser) -> None:
    with pytest.raises(ValueError, match="valid choices"):
        parser.parse(None, Choice)

    with pytest.raises(ValueError, match="valid choices"):
        parser.parse(None, typing.Literal["a", "b"])

    with pytest.raises(TypeError, match="unsupported type"):
        parser.parse(None, bytes)

    with pytest.raises(ValueError, match="valid choices"):
        parser.parse(json.dumps({"choice": None}), dict[str, Choice])

    with pytest.raises(ValueError, match="valid choices"):
        parser.parse("[null]", list[typing.Literal["a", "b"]])

    assert parser.parse(None, typing.Literal["a", None]) is None  # noqa: PYI061
