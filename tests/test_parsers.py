import array
import ast
import datetime
import json
import shlex
from collections import OrderedDict
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from strto import parsers


class DummyParser(parsers.ParserBase):
    def parse(self, value: str):
        return super().parse(value)


def test_parser_base_call_and_clean() -> None:
    class Identity(parsers.ParserBase):
        def parse(self, value: str):
            return value

    parser = Identity()
    assert parser("  spaced  ") == "spaced"


def test_parser_base_not_implemented() -> None:
    parser = DummyParser()
    with pytest.raises(NotImplementedError):
        parser.parse("value")


def test_cast_success_and_error() -> None:
    caster = parsers.Cast(int)
    assert caster("5") == 5

    with pytest.raises(ValueError, match="could not parse"):
        caster("not-int")


def test_cast_str_preserves_whitespace() -> None:
    caster = parsers.Cast(str)
    assert caster("  spaced  ") == "  spaced  "
    assert parsers.Cast(int)(" 5 ") == 5


def test_iterable_parser_from_file(tmp_path) -> None:
    data_file = tmp_path / "values.txt"
    data_file.write_text("1,2,3")
    parser = parsers.IterableParser(list, from_file=True)
    assert parser(f"@{data_file}") == ["1", "2", "3"]


def test_iterable_parser_multiline_file(tmp_path) -> None:
    data_file = tmp_path / "values.txt"
    data_file.write_text("1\n2\n3\n")
    parser = parsers.IterableParser(from_file=True)
    assert parser(f"@{data_file}") == ["1", "2", "3"]


def test_iterable_parser_missing_file(tmp_path) -> None:
    parser = parsers.IterableParser(list, from_file=True)
    with pytest.raises(FileNotFoundError):
        parser(f"@{tmp_path / 'missing.txt'}")


def test_iterable_parser_from_iterable_keeps_items() -> None:
    parser = parsers.IterableParser(tuple)
    assert parser(["a,b", "c,d"]) == ("a,b", "c,d")
    assert parser([1, 2]) == (1, 2)


def test_iterable_parser_invalid_type() -> None:
    parser = parsers.IterableParser()
    with pytest.raises(TypeError):
        parser(42)  # type: ignore[arg-type]


def test_mapping_parser_from_json() -> None:
    parser = parsers.MappingParser(dict)
    assert parser(json.dumps({"a": 1})) == {"a": 1}


def test_mapping_parser_without_target() -> None:
    parser = parsers.MappingParser()
    assert parser(json.dumps({"a": 1})) == {"a": 1}


def test_mapping_parser_from_file_yaml(tmp_path) -> None:
    yaml_file = tmp_path / "data.yaml"
    yaml_file.write_text("a: 1\n")
    parser = parsers.MappingParser(dict, from_file=True)
    assert parser(f"@{yaml_file}") == {"a": 1}


def test_mapping_parser_from_file_json(tmp_path) -> None:
    json_file = tmp_path / "data.json"
    json_file.write_text(json.dumps({"a": 1}))
    parser = parsers.MappingParser(dict, from_file=True)
    assert parser(f"@{json_file}") == {"a": 1}


def test_mapping_parser_unpacked_mode() -> None:
    class Container(SimpleNamespace):
        pass

    parser = parsers.MappingParser(Container, mode="unpack")
    result = parser(json.dumps({"a": 1}))
    assert isinstance(result, Container)
    assert result.a == 1


def test_mapping_parser_invalid_mode() -> None:
    parser = parsers.MappingParser(dict, mode="invalid")
    with pytest.raises(ValueError, match="Invalid mode"):
        parser(json.dumps({"a": 1}))


def test_mapping_parser_converts_mapping() -> None:
    parser = parsers.MappingParser(OrderedDict)
    result = parser({"a": 1})
    assert result == OrderedDict(a=1)
    assert type(result) is OrderedDict


def test_mapping_parser_invalid_type() -> None:
    parser = parsers.MappingParser(dict)
    with pytest.raises(TypeError):
        parser(42)


def test_mapping_parser_missing_file(tmp_path) -> None:
    parser = parsers.MappingParser(dict, from_file=True)
    with pytest.raises(FileNotFoundError):
        parser(f"@{tmp_path / 'missing.json'}")


def test_datetime_parser_error() -> None:
    parser = parsers.DatetimeParser()
    with pytest.raises(ValueError, match="use common date formats"):
        parser("not-a-date")


def test_date_parser_error() -> None:
    parser = parsers.DateParser()
    with pytest.raises(ValueError, match="use common date formats"):
        parser("not-a-date")


def test_time_parser_success() -> None:
    parser = parsers.TimeParser()
    t = parser("12:34:56")
    assert t.hour == 12
    assert t.minute == 34
    assert t.second == 56


def test_time_parser_error() -> None:
    parser = parsers.TimeParser()
    with pytest.raises(ValueError, match="use common time formats"):
        parser("not-a-time")


def test_timedelta_parser_numeric() -> None:
    parser = parsers.TimedeltaParser()
    assert parser("3600") == datetime.timedelta(hours=1)
    assert parser(1800) == datetime.timedelta(minutes=30)
    assert parser(90.5) == datetime.timedelta(seconds=90.5)


def test_timedelta_parser_string_hms() -> None:
    parser = parsers.TimedeltaParser()
    assert parser("01:00:00") == datetime.timedelta(hours=1)
    assert parser("00:30:00") == datetime.timedelta(minutes=30)


def test_timedelta_parser_error() -> None:
    parser = parsers.TimedeltaParser()
    with pytest.raises(ValueError, match="use formats like HH:MM:SS or seconds"):
        parser("invalid")


def test_slice_parser_existing_slice() -> None:
    parser = parsers.SliceParser()
    existing = slice(1, 5, 2)
    assert parser(existing) is existing


def test_slice_parser_returns_integer_indices() -> None:
    parser = parsers.SliceParser()
    result = parser("1:5:2")
    assert result == slice(1, 5, 2)
    assert result.start == 1
    assert result.stop == 5
    assert result.step == 2
    assert [0, 1, 2, 3, 4, 5][result] == [1, 3]


def test_slice_parser_invalid_length() -> None:
    parser = parsers.SliceParser()
    with pytest.raises(ValueError, match="1-3 parts"):
        parser("1:2:3:4")


def test_range_parser_success() -> None:
    parser = parsers.RangeParser()
    assert parser("1:4:1") == range(1, 4, 1)


def test_int_parser_rejects_float_like() -> None:
    parser = parsers.IntParser()
    with pytest.raises(ValueError, match="looks like a float"):
        parser.parse("3.5")


def test_int_parser_invalid_expression() -> None:
    parser = parsers.IntParser()
    with pytest.raises(ValueError, match="invalid expression or name"):
        parser.parse("(1,2)")


def test_int_parser_no_expressions() -> None:
    parser = parsers.IntParser(allow_expressions=False)
    with pytest.raises(ValueError, match="invalid integer value"):
        parser.parse("abc")


@pytest.mark.parametrize(
    "parser",
    [parsers.IntParser(), parsers.FloatParser(), parsers.SliceParser(), parsers.RangeParser()],
)
def test_scalar_parser_rejects_list_value(parser: parsers.ParserBase) -> None:
    with pytest.raises((ValueError, TypeError)):
        parser([1, 2])  # type: ignore[arg-type]


def test_int_parser_convert_result_error() -> None:
    parser = parsers.IntParser()
    with pytest.raises(TypeError):
        parser._convert_result("oops")  # type: ignore[arg-type]


def test_int_parser_eval_binop_error() -> None:
    parser = parsers.IntParser()
    with pytest.raises(TypeError):
        parser._eval_binop(ast.BitAnd(), 1, 2)


def test_float_parser_invalid_expression() -> None:
    parser = parsers.FloatParser()
    with pytest.raises(ValueError, match="invalid expression or name"):
        parser.parse("unknown_name")


def test_float_parser_no_expressions() -> None:
    parser = parsers.FloatParser(allow_expressions=False)
    with pytest.raises(ValueError, match="invalid float value"):
        parser.parse("1+2")


def test_float_parser_convert_result_error() -> None:
    parser = parsers.FloatParser()
    with pytest.raises(TypeError):
        parser._convert_result("oops")  # type: ignore[arg-type]


def test_float_parser_eval_binop_error() -> None:
    parser = parsers.FloatParser()
    with pytest.raises(TypeError):
        parser._eval_binop(ast.BitAnd(), 1.0, 2.0)


def test_bool_parser_synonyms_and_errors() -> None:
    parser = parsers.BoolParser(case_sensitive=True)
    assert parser("true") is True
    assert parser("false") is False
    assert parser(1) is True
    false_value = False
    assert parser(false_value) is False

    with pytest.raises(ValueError, match="valid choices"):
        parser("maybe")

    with pytest.raises(TypeError):
        parser(3.14)  # type: ignore[arg-type]


def test_bool_parser_custom_synonyms_case_sensitive() -> None:
    parser = parsers.BoolParser(
        true_synonyms={"YES"},
        false_synonyms={"NO"},
        case_sensitive=True,
    )
    assert parser("YES") is True
    assert parser("NO") is False

    with pytest.raises(ValueError, match="valid choices"):
        parser("yes")


def test_bool_parser_custom_synonyms_case_insensitive() -> None:
    parser = parsers.BoolParser(
        true_synonyms={"YES"},
        false_synonyms={"NO"},
    )
    assert parser("YES") is True
    assert parser("no") is False


@given(
    first=st.text(alphabet="abc012 ='\"\\;\t\nΩ", max_size=24),
    second=st.text(alphabet="abc012 ='\"\\;\t\nΩ", max_size=24),
)
@example(first="", second=" ")
def test_parse_kv_mapping_preserves_quoted_strings(first: str, second: str) -> None:
    value = f"first={shlex.quote(first)};second={shlex.quote(second)}"

    assert parsers.parse_kv_mapping(value) == {"first": first, "second": second}


def test_parse_kv_mapping_rejects_invalid_json_value() -> None:
    with pytest.raises(ValueError, match="invalid JSON value for key 'payload'"):
        parsers.parse_kv_mapping('payload={"a":}')


def test_literal_parser_behaviour() -> None:
    parser = parsers.LiteralParser((1, "two", b"three", True), target_t="Choice")
    assert parser("1") == 1
    assert parser("two") == "two"
    assert parser("true") is True

    with pytest.raises(ValueError, match="valid choices"):
        parser("missing")


def test_literal_parser_empty_choices() -> None:
    parser = parsers.LiteralParser((), target_t="Choice")
    with pytest.raises(ValueError, match="no valid Literal choices"):
        parser("anything")


def test_number_parser_not_implemented() -> None:
    number_parser = parsers.NumberParser()
    with pytest.raises(NotImplementedError):
        number_parser.parse("1")

    with pytest.raises(NotImplementedError):
        number_parser._convert_value("1")

    with pytest.raises(NotImplementedError):
        number_parser._convert_constant(1)

    with pytest.raises(NotImplementedError):
        number_parser._eval_binop(ast.Add(), 1, 2)


def test_number_parser_eval_node_behaviour() -> None:
    parser = parsers.FloatParser()
    assert parser._eval_node(ast.Constant("pi")) == pytest.approx(
        parsers.FloatParser.CONSTANTS["pi"]
    )
    assert parser._eval_node(ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(2))) == 2.0

    with pytest.raises(TypeError):
        parser._eval_node(ast.Constant("not_const"))

    with pytest.raises(TypeError):
        parser._eval_node(ast.Constant(None))

    with pytest.raises(TypeError):
        parser._eval_node(ast.UnaryOp(op=ast.Not(), operand=ast.Constant(1)))

    with pytest.raises(TypeError):
        parser._eval_node(ast.List(elts=[], ctx=ast.Load()))


def test_int_parser_constant_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(parsers.IntParser.CONSTANTS, "ten", 10)
    parser = parsers.IntParser()
    assert parser.parse("ten") == 10


def test_array_parser_with_explicit_type_code() -> None:
    parser = parsers.ArrayParser(type_code="i")
    result = parser("1,2,3")
    assert result == array.array("i", [1, 2, 3])


def test_array_parser_with_float_type_code() -> None:
    parser = parsers.ArrayParser(type_code="d")
    result = parser("1.5,2.5,3.5")
    assert result == array.array("d", [1.5, 2.5, 3.5])


def test_array_parser_infer_float_from_values() -> None:
    parser = parsers.ArrayParser()
    result = parser("1.5,2.5")
    assert result.typecode == "d"
    assert list(result) == [1.5, 2.5]


def test_array_parser_infer_int_from_values() -> None:
    parser = parsers.ArrayParser()
    result = parser("1,2,3")
    assert result.typecode == "l"
    assert list(result) == [1, 2, 3]


def test_array_parser_passthrough_existing_array() -> None:
    parser = parsers.ArrayParser(type_code="i")
    arr = array.array("i", [1, 2])
    assert parser(arr) is arr


def test_array_parser_invalid_value() -> None:
    parser = parsers.ArrayParser(type_code="i")
    with pytest.raises(ValueError, match="invalid value for type code"):
        parser("1,abc,3")


def test_array_parser_custom_separator() -> None:
    parser = parsers.ArrayParser(type_code="i", sep=";")
    result = parser("1;2;3")
    assert result == array.array("i", [1, 2, 3])


def test_array_parser_ctypes_short() -> None:
    import ctypes

    type_code = parsers.ArrayParser.get_type_code(ctypes.c_short)
    assert type_code == "h"
    parser = parsers.ArrayParser(type_code=type_code)
    result = parser("1,2,3")
    assert result.typecode == "h"


def test_array_parser_ctypes_ulonglong() -> None:
    import ctypes

    type_code = parsers.ArrayParser.get_type_code(ctypes.c_ulonglong)
    assert type_code == "Q"


def test_array_parser_get_type_code_none() -> None:
    assert parsers.ArrayParser.get_type_code(None) is None


def test_array_parser_get_type_code_unknown() -> None:
    assert parsers.ArrayParser.get_type_code(str) is None


def test_iterable_parser_file_formats(tmp_path) -> None:
    parser = parsers.IterableParser(list, from_file=True)
    json_file = tmp_path / "ids.json"
    json_file.write_text("[1, 2, 3]")
    blank_lines = tmp_path / "items.txt"
    blank_lines.write_text("a\n\nb\n\n")
    object_file = tmp_path / "object.json"
    object_file.write_text('{"a": 1}')

    assert parser(f"@{json_file}") == [1, 2, 3]
    assert parser(f"@{blank_lines}") == ["a", "b"]

    with pytest.raises(TypeError, match="expected list in file"):
        parser(f"@{object_file}")


def test_iterable_parser_text_edges() -> None:
    parser = parsers.IterableParser(list)
    assert parser("") == []
    assert parser(" ") == []
    assert parser("[1, 2]") == [1, 2]
    assert parser("[WIP] fix,docs") == ["[WIP] fix", "docs"]
    assert parser(b"a,b") == ["a", "b"]


def test_mapping_parser_rejects_invalid_text_with_parse_error() -> None:
    parser = parsers.MappingParser(dict)
    assert parser("a=1 b=2") == {"a": "1", "b": "2"}

    with pytest.raises(ValueError, match="invalid JSON object"):
        parser('{"a":')


def test_mapping_parser_yaml_dates_and_int_keys(tmp_path) -> None:
    yaml_file = tmp_path / "data.yaml"
    yaml_file.write_text("date: 2024-01-02\n1: one\n")
    parser = parsers.MappingParser(dict, from_file=True)
    assert parser(f"@{yaml_file}") == {"date": datetime.date(2024, 1, 2), 1: "one"}


def test_parse_kv_mapping_keeps_unquoted_json_text() -> None:
    assert parsers.parse_kv_mapping('tags=["a","b"] meta={"k":1}') == {
        "tags": '["a","b"]',
        "meta": '{"k":1}',
    }


def test_parse_kv_mapping_keeps_spaced_json_text() -> None:
    assert parsers.parse_kv_mapping('tags=["a", "b"] meta={"k": [1, 2]} name=x') == {
        "tags": '["a", "b"]',
        "meta": '{"k": [1, 2]}',
        "name": "x",
    }


def test_literal_parser_prefers_exact_type_choice() -> None:
    assert type(parsers.LiteralParser((1, "1"))("1")) is str
    assert parsers.LiteralParser((1, "1"))(1) == 1
    assert parsers.LiteralParser((True, "true"))("true") == "true"


def test_parse_kv_mapping_quoted_braces_stay_text() -> None:
    assert parsers.parse_kv_mapping("pattern='{name}.txt'") == {"pattern": "{name}.txt"}


@pytest.mark.parametrize("value", ["a=1 a.b=2", "a.b=2 a=1", "a.b=1 a.b.c=2"])
def test_parse_kv_mapping_rejects_scalar_and_nested_key_conflict(value: str) -> None:
    with pytest.raises(ValueError, match="already has"):
        parsers.parse_kv_mapping(value)


@pytest.mark.parametrize("value", ["a.=1", ".a=1", "a..b=1"])
def test_parse_kv_mapping_rejects_empty_key_segments(value: str) -> None:
    with pytest.raises(ValueError, match="non-empty key segments"):
        parsers.parse_kv_mapping(value)


def test_literal_parser_requires_matching_type() -> None:
    with pytest.raises(ValueError, match="valid choices"):
        parsers.LiteralParser((False,))("banana")

    with pytest.raises(ValueError, match="valid choices"):
        parsers.LiteralParser((True, 2))("1")

    bool_value = True
    with pytest.raises(ValueError, match="valid choices"):
        parsers.LiteralParser((1,))(bool_value)

    assert parsers.LiteralParser((True, False))("false") is False
    assert parsers.LiteralParser((b"x",))("x") == b"x"


def test_array_parser_from_list_and_empty_text() -> None:
    assert parsers.ArrayParser()([1, 2]) == array.array("l", [1, 2])
    assert parsers.ArrayParser()([1.5, 2]) == array.array("d", [1.5, 2.0])
    assert list(parsers.ArrayParser()("")) == []

    with pytest.raises(ValueError, match="invalid value for type code"):
        parsers.ArrayParser(type_code="l")([1.5])


@pytest.mark.parametrize("item", [Decimal("1.5"), Fraction(3, 2)])
def test_array_parser_rejects_fractional_exact_numbers_for_integer_codes(item) -> None:
    with pytest.raises(ValueError, match="invalid value for type code"):
        parsers.ArrayParser(type_code="l")([item])

    assert parsers.ArrayParser()([item]) == array.array("d", [1.5])


def test_array_parser_accepts_integral_exact_numbers_for_integer_codes() -> None:
    parsed = parsers.ArrayParser(type_code="l")([Decimal("2.0"), Fraction(4, 2)])
    assert parsed == array.array("l", [2, 2])


def test_array_parser_c_wchar_parses_characters() -> None:
    import ctypes

    parser = parsers.ArrayParser(type_code=parsers.ArrayParser.get_type_code(ctypes.c_wchar))
    assert list(parser("a,b")) == ["a", "b"]

    with pytest.raises(ValueError, match="invalid value for type code"):
        parser("ab")


@pytest.mark.parametrize(
    ("value", "expected"),
    [(":5:2", range(0, 5, 2)), (":5:", range(5)), ("1:5:", range(1, 5))],
)
def test_range_parser_empty_parts_keep_positions(value: str, expected: range) -> None:
    assert parsers.RangeParser()(value) == expected


@pytest.mark.parametrize("value", ["1::2", "::2", ":", "1:5:0", "a:5"])
def test_range_parser_rejects_invalid_parts(value: str) -> None:
    with pytest.raises(ValueError, match="could not parse"):
        parsers.RangeParser()(value)


def test_timedelta_parser_keeps_sign() -> None:
    parser = parsers.TimedeltaParser()
    assert parser("-5") == datetime.timedelta(seconds=-5)
    assert parser("-00:00:05") == datetime.timedelta(seconds=-5)

    with pytest.raises(ValueError, match="use formats like"):
        parser("--5")


def test_time_parser_keeps_utc_offset() -> None:
    parsed = parsers.TimeParser()("10:00:00+02:00")
    assert parsed.utcoffset() == datetime.timedelta(hours=2)


@pytest.mark.parametrize(
    ("parser", "value"),
    [
        (parsers.TimeParser(), "2020-01-01"),
        (parsers.DateParser(), "March"),
        (parsers.DateParser(), "10:30"),
        (parsers.DatetimeParser(), "10:30"),
        (parsers.DateParser(), "March 2024 Monday"),
        (parsers.DatetimeParser(), "March 2024 Monday"),
    ],
)
def test_datetime_parsers_reject_partial_input(parser: parsers.ParserBase, value: str) -> None:
    with pytest.raises(ValueError, match="could not parse"):
        parser(value)


@pytest.mark.parametrize(
    ("parser", "value"),
    [
        (parsers.DatetimeParser(), datetime.datetime(2024, 1, 2, 3, 4, tzinfo=datetime.UTC)),
        (parsers.DateParser(), datetime.date(2024, 1, 2)),
        (parsers.TimeParser(), datetime.time(3, 4)),
        (parsers.TimedeltaParser(), datetime.timedelta(seconds=5)),
    ],
)
def test_datetime_parsers_return_instances_unchanged(parser: parsers.ParserBase, value) -> None:
    assert parser(value) is value


@pytest.mark.parametrize("value", ["1e-3", "15e-1", "2**-1"])
def test_int_parser_rejects_non_integral_values(value: str) -> None:
    with pytest.raises(ValueError, match="whole number"):
        parsers.IntParser()(value)


def test_float_parser_non_real_expression_is_parse_error() -> None:
    with pytest.raises(ValueError, match="real number"):
        parsers.FloatParser()("(-8)**0.5")


def test_exact_number_parser_uses_float_repr() -> None:
    assert parsers.ExactNumberParser(Decimal)(0.1) == Decimal("0.1")
    assert parsers.ExactNumberParser(Fraction)(0.1) == Fraction(1, 10)


def test_bytes_parser_encodes_text() -> None:
    parser = parsers.BytesParser(bytearray)
    assert parser(" abc ") == bytearray(b" abc ")
    assert parser(b"abc") == bytearray(b"abc")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ([65, 66], b"AB"),
        ((65, 66), b"AB"),
        (3, b"\x00\x00\x00"),
        (memoryview(b"AB"), b"AB"),
    ],
)
def test_bytes_parser_accepts_constructor_inputs(value, expected: bytes) -> None:
    assert parsers.BytesParser(bytearray)(value) == bytearray(expected)


@pytest.mark.parametrize("value", [1.5, None, [300], -1])
def test_bytes_parser_rejects_values_the_constructor_rejects(value) -> None:
    with pytest.raises((TypeError, ValueError), match="could not parse"):
        parsers.BytesParser(bytearray)(value)


def test_cast_str_decodes_bytes_like() -> None:
    caster = parsers.Cast(str)
    assert caster(b"  hi  ") == "  hi  "
    assert caster(bytearray(b"hi")) == "hi"
    assert caster(memoryview(b"hi")) == "hi"

    with pytest.raises(ValueError, match="expected UTF-8 text"):
        caster(b"\xff")


def test_datetime_named_timezones_ignore_host_tz(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    try:
        for tz_name in ("UTC", "America/New_York", "Europe/London"):
            monkeypatch.setenv("TZ", tz_name)

            if hasattr(time, "tzset"):
                time.tzset()

            est = parsers.DatetimeParser()("2024-07-01 12:00:00 EST")
            edt = parsers.DatetimeParser()("2024-01-15 12:00:00 EDT")
            cet = parsers.DatetimeParser()("2024-07-01 12:00:00 CET")
            est_time = parsers.TimeParser()("12:00:00 EST")

            assert est.utcoffset() == datetime.timedelta(hours=-5)
            assert edt.utcoffset() == datetime.timedelta(hours=-4)
            assert cet.utcoffset() == datetime.timedelta(hours=1)
            assert est_time.utcoffset() == datetime.timedelta(hours=-5)

        with pytest.raises(ValueError, match="could not parse"):
            parsers.DatetimeParser()("2024-07-01 12:00:00 XYZ")
    finally:
        monkeypatch.undo()

        if hasattr(time, "tzset"):
            time.tzset()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("PT0S", datetime.timedelta(0)),
        ("PT5S", datetime.timedelta(seconds=5)),
        ("-PT23H59M57S", -datetime.timedelta(hours=23, minutes=59, seconds=57)),
        ("-P1DT3S", -datetime.timedelta(days=1, seconds=3)),
        ("P10DT2H3M4.56789S", datetime.timedelta(days=10, hours=2, minutes=3, seconds=4.56789)),
        ("P21D", datetime.timedelta(days=21)),
        ("P1W", datetime.timedelta(weeks=1)),
        ("P1M", datetime.timedelta(days=30)),
        ("P1Y", datetime.timedelta(days=365)),
        ("-P1Y30DT2H", -datetime.timedelta(days=395, hours=2)),
        ("P1Y2M3W4DT5H6M7.5S", datetime.timedelta(days=450, seconds=18367, microseconds=500000)),
    ],
)
def test_timedelta_parser_iso_duration(value: str, expected: datetime.timedelta) -> None:
    assert parsers.TimedeltaParser()(value) == expected


@pytest.mark.parametrize(
    "value",
    ["1000000000000000", 10**20, float("inf"), "inf", "P1000000000D", "P3000000Y", "PT"],
)
def test_timedelta_parser_overflow_and_invalid_iso_are_parse_errors(value) -> None:
    with pytest.raises(ValueError, match="use formats like HH:MM:SS or seconds"):
        parsers.TimedeltaParser()(value)


@pytest.mark.parametrize("value", ["2**1024", "10**400", 10**400])
def test_float_parser_overflow_is_parse_error(value) -> None:
    with pytest.raises(ValueError, match="numeric result out of range"):
        parsers.FloatParser()(value)


def test_int_parser_exact_numbers_reject_fractional_and_accept_integral() -> None:
    parser = parsers.IntParser()
    assert parser(Decimal("3.0")) == 3
    assert parser(Fraction(4, 2)) == 2

    for value in (Decimal("3.7"), Decimal("NaN"), Decimal("Infinity"), Fraction(7, 2)):
        with pytest.raises(TypeError, match="looks like a float"):
            parser(value)


@pytest.mark.parametrize(
    ("parser", "value"),
    [
        (parsers.IntParser(), "True"),
        (parsers.IntParser(), "False"),
        (parsers.IntParser(), "True+1"),
        (parsers.FloatParser(), "True"),
        (parsers.FloatParser(), "False"),
    ],
)
def test_number_parsers_reject_boolean_literals(parser: parsers.ParserBase, value: str) -> None:
    with pytest.raises(ValueError, match="invalid expression or name"):
        parser(value)
