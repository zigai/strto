import datetime
import enum
import fractions
import math
import pathlib
import uuid
from collections import Counter, OrderedDict, deque
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from strto import StrToTypeParser, get_parser


class TestInt:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse("5", int) == 5

    def test_exponent_power(self, parser: StrToTypeParser):
        assert parser.parse("2**4", int) == 16
        assert parser.parse("3**2", int) == 9

    def test_scientific_notation(self, parser: StrToTypeParser):
        assert parser.parse("2e4", int) == 20000
        assert parser.parse("1e3", int) == 1000
        assert parser.parse("9007199254740993e2 + 1", int) == 900719925474099301
        assert parser.parse("-9007199254740993e2", int) == -900719925474099300

    @given(
        coefficient=st.integers(min_value=-(2**60), max_value=2**60),
        exponent=st.integers(min_value=0, max_value=12),
    )
    @example(coefficient=576_460_752_305, exponent=6)
    def test_scientific_notation_preserves_exact_integer(
        self, coefficient: int, exponent: int
    ) -> None:
        value = f"{coefficient}e{exponent}"
        parser = get_parser(from_file=False)

        assert parser.parse(value, int) == int(Decimal(value))

    def test_caret_power(self, parser: StrToTypeParser):
        assert parser.parse("2^4", int) == 16
        assert parser.parse("3^2", int) == 9

    def test_multiplication(self, parser: StrToTypeParser):
        assert parser.parse("2*4", int) == 8
        assert parser.parse("3*5", int) == 15

    def test_complex_expression(self, parser: StrToTypeParser):
        assert parser.parse("2*3**2", int) == 18
        assert parser.parse("2^3*4", int) == 32

    def test_negative_numbers(self, parser: StrToTypeParser):
        assert parser.parse("-5", int) == -5
        assert parser.parse("-2**3", int) == -8

    def test_subtraction(self, parser: StrToTypeParser):
        assert parser.parse("10-3", int) == 7
        assert parser.parse("20-5-2", int) == 13

    def test_division(self, parser: StrToTypeParser):
        assert parser.parse("10/2", int) == 5
        assert parser.parse("20/4", int) == 5

    def test_floor_division(self, parser: StrToTypeParser):
        assert parser.parse("10//3", int) == 3
        assert parser.parse("17//4", int) == 4

    def test_modulo(self, parser: StrToTypeParser):
        assert parser.parse("10%3", int) == 1
        assert parser.parse("17%4", int) == 1

    def test_addition(self, parser: StrToTypeParser):
        assert parser.parse("5+3", int) == 8
        assert parser.parse("10+5+2", int) == 17

    def test_division_by_zero(self, parser: StrToTypeParser):
        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("10/0", int)

        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("5//0", int)

        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("10%0", int)

    def test_union_with_float_keeps_fractional_exponent(self, parser: StrToTypeParser):
        assert parser.parse("1e-3", int | float) == 0.001

    def test_union_with_exact_numbers_keeps_fractional(self, parser: StrToTypeParser):
        assert parser.parse(Decimal("3.7"), int | Decimal) == Decimal("3.7")
        assert parser.parse(Fraction(7, 2), int | Fraction) == Fraction(7, 2)

    def test_union_with_bool_parses_boolean_text_as_bool(self, parser: StrToTypeParser):
        assert parser.parse("True", int | bool) is True
        assert parser.parse("False", float | bool) is False


class TestFloat:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse("1.5", float) == 1.5

    def test_exponent_power(self, parser: StrToTypeParser):
        assert parser.parse("2**4", float) == 16.0
        assert parser.parse("3**2", float) == 9.0

    def test_scientific_notation(self, parser: StrToTypeParser):
        assert parser.parse("2e4", float) == 20000.0
        assert parser.parse("1.5e3", float) == 1500.0

    def test_caret_power(self, parser: StrToTypeParser):
        assert parser.parse("2^4", float) == 16.0
        assert parser.parse("3^2", float) == 9.0

    def test_multiplication(self, parser: StrToTypeParser):
        assert parser.parse("2*4", float) == 8.0
        assert parser.parse("3.5*2", float) == 7.0

    def test_complex_expression(self, parser: StrToTypeParser):
        assert parser.parse("2*3**2", float) == 18.0
        assert parser.parse("2^3*4", float) == 32.0

    def test_negative_numbers(self, parser: StrToTypeParser):
        assert parser.parse("-5.5", float) == -5.5
        assert parser.parse("-2**3", float) == -8.0

    def test_subtraction(self, parser: StrToTypeParser):
        assert parser.parse("10.5-3.2", float) == 7.3
        assert parser.parse("20-5-2", float) == 13.0

    def test_division(self, parser: StrToTypeParser):
        assert parser.parse("10/2", float) == 5.0
        assert parser.parse("20/4", float) == 5.0
        assert parser.parse("10.0/3.0", float) == 3.3333333333333335

    def test_floor_division(self, parser: StrToTypeParser):
        assert parser.parse("10//3", float) == 3.0
        assert parser.parse("17//4", float) == 4.0

    def test_modulo(self, parser: StrToTypeParser):
        assert parser.parse("10%3", float) == 1.0
        assert parser.parse("17.5%4", float) == 1.5

    def test_addition(self, parser: StrToTypeParser):
        assert parser.parse("5.5+3.2", float) == 8.7
        assert parser.parse("10+5+2", float) == 17.0

    def test_division_by_zero(self, parser: StrToTypeParser):
        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("10/0", float)

        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("5//0", float)

        with pytest.raises(ValueError, match="division by zero"):
            parser.parse("10%0", float)

    def test_constants(self, parser: StrToTypeParser):
        assert parser.parse("pi", float) == math.pi
        assert parser.parse("e", float) == math.e
        assert parser.parse("tau", float) == math.tau
        assert parser.parse("phi", float) == (1 + math.sqrt(5)) / 2
        assert parser.parse("sqrt2", float) == math.sqrt(2)
        assert parser.parse("sqrt3", float) == math.sqrt(3)

    def test_constants_in_expressions(self, parser: StrToTypeParser):
        assert parser.parse("pi*2", float) == 2 * math.pi
        assert parser.parse("e+1", float) == math.e + 1
        assert parser.parse("2*pi", float) == 2 * math.pi


class TestFraction:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse("1/3", fractions.Fraction) == fractions.Fraction("1/3")

    def test_from_float(self, parser: StrToTypeParser):
        assert parser.parse(0.1, fractions.Fraction) == fractions.Fraction(1, 10)


class TestDecimal:
    def test_from_float(self, parser: StrToTypeParser):
        assert parser.parse(0.1, Decimal) == Decimal("0.1")


class TestExactJsonNumbers:
    @pytest.mark.parametrize("number_type", [Decimal, Fraction])
    def test_array(self, parser: StrToTypeParser, number_type):
        values = parser.parse("[1e-400, 1.0000000000000001]", list[number_type])
        assert values == [number_type("1e-400"), number_type("1.0000000000000001")]

    @pytest.mark.parametrize("from_file", [False, True])
    def test_mapping(self, parser: StrToTypeParser, tmp_path: pathlib.Path, from_file: bool):
        text = '{"amount": 9007199254740993.0}'
        if from_file:
            path = tmp_path / "amounts.json"
            path.write_text(text, encoding="utf-8")
            text = f"@{path}"

        amounts = parser.parse(text, dict[str, Decimal])
        assert amounts == {"amount": Decimal("9007199254740993.0")}

    @pytest.mark.parametrize("name", ["values.json", "values.txt"])
    def test_array_file(self, parser: StrToTypeParser, tmp_path: pathlib.Path, name: str):
        path = tmp_path / name
        path.write_text("[0.1200]", encoding="utf-8")
        values = parser.parse(f"@{path}", tuple[Decimal, ...])
        assert str(values[0]) == "0.1200"

    def test_default_float(self, parser: StrToTypeParser):
        assert isinstance(parser.parse("[1.25]", list)[0], float)
        mapping = parser.parse('{"1": 1.25}', dict[Decimal, object])
        assert isinstance(mapping[Decimal(1)], float)


class TestBytearray:
    def test_from_text(self, parser: StrToTypeParser):
        assert parser.parse("abc", bytearray) == bytearray(b"abc")


class TestUUID:
    def test_from_text(self, parser: StrToTypeParser):
        value = "12345678-1234-5678-1234-567812345678"
        assert parser.parse(value, uuid.UUID) == uuid.UUID(value)


class TestPath:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse("./data/here.txt", pathlib.Path) == pathlib.Path("./data/here.txt")


class TestStr:
    def test_preserves_whitespace(self, parser: StrToTypeParser):
        assert parser.parse("  spaced  ", str) == "  spaced  "

    def test_list_trims_items(self, parser: StrToTypeParser):
        assert parser.parse(" a , b  ,c ", list[str]) == ["a", "b", "c"]

    def test_decodes_bytes_input(self, parser: StrToTypeParser):
        assert parser.parse(b"hi", str) == "hi"
        assert parser.parse(b"hi", str | int) == "hi"


class TestList:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", list) == ["1", "2", "3", "4", "5"]
        assert parser.parse(" 1 ,2,3   ,4   ,5", list) == ["1", "2", "3", "4", "5"]

    def test_int(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", list[int]) == [1, 2, 3, 4, 5]

    def test_float(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", list[float]) == [1.0, 2.0, 3.0, 4.0, 5.0]

    def test_str(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", list[str]) == ["1", "2", "3", "4", "5"]

    def test_empty_and_whitespace(self, parser: StrToTypeParser):
        assert parser.parse("", list) == []
        assert parser.parse(" ", list[int]) == []

    def test_bracket_leading_text_is_split(self, parser: StrToTypeParser):
        assert parser.parse("[WIP] fix,docs", list[str]) == ["[WIP] fix", "docs"]

    def test_bytes_are_decoded_as_text(self, parser: StrToTypeParser):
        assert parser.parse(b"1,2", list[int]) == [1, 2]
        assert parser.parse(b"1,2", list) == ["1", "2"]

    def test_typed_list_from_line_file(self, parser: StrToTypeParser, tmp_path: pathlib.Path):
        path = tmp_path / "ids.txt"
        path.write_text("1\n2\n3\n")
        assert parser.parse(f"@{path}", list[int]) == [1, 2, 3]

    def test_bare_list_from_json_file(self, parser: StrToTypeParser, tmp_path: pathlib.Path):
        path = tmp_path / "ids.json"
        path.write_text("[1, 2, 3]")
        assert parser.parse(f"@{path}", list) == [1, 2, 3]

    def test_json_object_file_is_rejected(self, parser: StrToTypeParser, tmp_path: pathlib.Path):
        path = tmp_path / "object.json"
        path.write_text('{"a": 1}')
        with pytest.raises(TypeError, match="expected list in file"):
            parser.parse(f"@{path}", list[str])

    def test_missing_file_is_parse_error(self, parser: StrToTypeParser, tmp_path: pathlib.Path):
        with pytest.raises(FileNotFoundError, match="file not found"):
            parser.parse(f"@{tmp_path / 'alice'},@bob", list[str])

    def test_fraction(self, parser: StrToTypeParser):
        assert parser.parse("1/2,2/2,3/2,4/2,5/2", list[Fraction]) == [
            Fraction(1, 2),
            Fraction(2, 2),
            Fraction(3, 2),
            Fraction(4, 2),
            Fraction(5, 2),
        ]


class TestTuple:
    def test_int(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", tuple[int]) == (1, 2, 3, 4, 5)

    def test_float(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", tuple[float]) == (1.0, 2.0, 3.0, 4.0, 5.0)

    def test_str(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", tuple[str]) == ("1", "2", "3", "4", "5")

    def test_variadic_with_ellipsis_int(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3", tuple[int, ...]) == (1, 2, 3)

    def test_variadic_with_ellipsis_float(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3.5", tuple[float, ...]) == (1.0, 2.0, 3.5)

    def test_fixed_length_two(self, parser: StrToTypeParser):
        assert parser.parse("1,hello", tuple[int, str]) == (1, "hello")

    def test_fixed_length_three(self, parser: StrToTypeParser):
        assert parser.parse("1,2.5,True", tuple[int, float, bool]) == (1, 2.5, True)

    def test_fixed_length_mismatch_raises(self, parser: StrToTypeParser):
        with pytest.raises(ValueError, match="expected 3 items"):
            parser.parse("1,2", tuple[int, str, int])


class TestBareIterables:
    @pytest.mark.parametrize("t", [tuple, set, frozenset, deque, list])
    def test_iterable_input_is_converted_item_by_item(self, parser: StrToTypeParser, t: type):
        assert parser.parse(("a,b", 2), t) == t(["a,b", 2])


class TestSet:
    def test_int(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", set[int]) == {1, 2, 3, 4, 5}

    def test_float(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", set[float]) == {1.0, 2.0, 3.0, 4.0, 5.0}

    def test_str(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", set[str]) == {"1", "2", "3", "4", "5"}


class TestFrozenset:
    def test_int(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", frozenset[int]) == frozenset({1, 2, 3, 4, 5})

    def test_float(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", frozenset[float]) == frozenset({1.0, 2.0, 3.0, 4.0, 5.0})

    def test_str(self, parser: StrToTypeParser):
        assert parser.parse("1,2,3,4,5", frozenset[str]) == frozenset({"1", "2", "3", "4", "5"})


class TestDict:
    def test_simple(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2,"c":3}', dict) == {"a": 1, "b": 2, "c": 3}

    def test_str_int(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2,"c":3}', dict[str, int]) == {"a": 1, "b": 2, "c": 3}

    def test_str_float(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2,"c":3}', dict[str, float]) == {
            "a": 1.0,
            "b": 2.0,
            "c": 3.0,
        }

    def test_str_str(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2,"c":3}', dict[str, str]) == {"a": "1", "b": "2", "c": "3"}

    def test_str_union_float_int(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2.5,"c":3.1}', dict[str, float | int]) == {
            "a": 1,
            "b": 2.5,
            "c": 3.1,
        }

    def test_typed_dict_from_file(self, parser: StrToTypeParser, tmp_path: pathlib.Path):
        path = tmp_path / "limits.json"
        path.write_text('{"a": 1}')
        assert parser.parse(f"@{path}", dict) == {"a": 1}
        assert parser.parse(f"@{path}", dict[str, int]) == {"a": 1}

    def test_key_value_text(self, parser: StrToTypeParser):
        assert parser.parse("a=1 b=2", dict[str, int]) == {"a": 1, "b": 2}
        assert parser.parse("a=1", dict) == {"a": "1"}

    @pytest.mark.parametrize("t", [OrderedDict, Counter])
    def test_mapping_input_for_dict_subclasses(self, parser: StrToTypeParser, t: type):
        result = parser.parse({"a": 1}, t)
        assert result == t(a=1)
        assert type(result) is t

    def test_counter_with_key_type(self, parser: StrToTypeParser):
        assert parser.parse('{"a": "2"}', Counter[str]) == Counter(a=2)
        assert parser.is_supported(Counter[str])

    def test_str_union_int_float(self, parser: StrToTypeParser):
        assert parser.parse('{"a":1,"b":2.5,"c":3.1}', dict[str, int | float]) == {
            "a": 1,
            "b": 2.5,
            "c": 3.1,
        }


class TestSlice:
    def test_slice(self, parser: StrToTypeParser):
        assert parser.parse("0:5", slice) == slice(0, 5)
        assert parser.parse(":5", slice) == slice(None, 5)
        assert parser.parse("0:", slice) == slice(0, None)
        assert parser.parse("0:5:2", slice) == slice(0, 5, 2)
        assert parser.parse("::5", slice) == slice(None, None, 5)

        with pytest.raises(ValueError, match="1-3 parts"):
            parser.parse("0:5:2:4", slice)


class TestRange:
    def test_range(self, parser: StrToTypeParser):
        assert parser.parse("5", range) == range(5)
        assert parser.parse("5:6", range) == range(5, 6)
        assert parser.parse("0:5", range) == range(5)
        assert parser.parse(":5", range) == range(5)
        assert parser.parse("5:", range) == range(5)
        assert parser.parse("0:5:2", range) == range(0, 5, 2)

        with pytest.raises(ValueError, match="1-3 parts"):
            parser.parse("0:5:2:4", range)

        assert parser.parse(":5:2", range) == range(0, 5, 2)

        with pytest.raises(ValueError, match="stop value is required"):
            parser.parse("1::2", range)


class TestDatetime:
    def test_datetime(self, parser: StrToTypeParser):
        date = datetime.datetime.combine(
            datetime.date(year=2022, day=19, month=7),
            datetime.time.min,
        )
        assert parser.parse("2022.07.19", datetime.datetime) == date
        assert parser.parse("2022/07/19", datetime.datetime) == date
        assert parser.parse("19-7-2022", datetime.datetime) == date
        assert parser.parse("July 19th 2022", datetime.datetime) == date


class TestTime:
    def test_keeps_utc_offset(self, parser: StrToTypeParser):
        parsed = parser.parse("10:00:00+02:00", datetime.time)
        assert parsed.utcoffset() == datetime.timedelta(hours=2)

    def test_rejects_date_only_input(self, parser: StrToTypeParser):
        with pytest.raises(ValueError, match="could not parse"):
            parser.parse("2020-01-01", datetime.time)

    def test_date_or_time_union_picks_time_for_time_only_input(self, parser: StrToTypeParser):
        assert parser.parse("10:30", datetime.date | datetime.time) == datetime.time(10, 30)


class TestTimedelta:
    def test_negative_seconds(self, parser: StrToTypeParser):
        assert parser.parse("-5", datetime.timedelta) == datetime.timedelta(seconds=-5)

    def test_overflow_falls_back_in_union(self, parser: StrToTypeParser):
        assert parser.parse("1000000000000000", datetime.timedelta | str) == "1000000000000000"
        assert parser.parse("10**400", float | str) == "10**400"


class TestDate:
    def test_date(self, parser: StrToTypeParser):
        date = datetime.date(year=2022, day=19, month=7)
        assert parser.parse("2022.07.19", datetime.date) == date
        assert parser.parse("2022/07/19", datetime.date) == date
        assert parser.parse("19-7-2022", datetime.date) == date
        assert parser.parse("July 19th 2022", datetime.date) == date

    def test_rejects_input_without_year_or_day(self, parser: StrToTypeParser):
        with pytest.raises(ValueError, match="could not parse"):
            parser.parse("March", datetime.date)


class TestEnum:
    def test_enum(self, parser: StrToTypeParser):
        class MyEnum(enum.Enum):
            A = 1
            B = 2
            C = 3

        assert parser.parse("A", MyEnum) == MyEnum.A

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("D", MyEnum)

    @pytest.mark.skipif(not hasattr(enum, "StrEnum"), reason="StrEnum requires Python 3.11+")
    def test_str_enum_accepts_name_value_and_instance(self, parser: StrToTypeParser):
        class MyStrEnum(enum.StrEnum):
            RED = "red"
            GREEN = "green"
            BLUE = "blue"

        assert parser.parse("RED", MyStrEnum) == MyStrEnum.RED
        assert parser.parse("red", MyStrEnum) == MyStrEnum.RED
        assert parser.parse(MyStrEnum.RED, MyStrEnum) == MyStrEnum.RED

        with pytest.raises(ValueError, match="valid values") as exc:
            parser.parse("nope", MyStrEnum)

        assert "red" in str(exc.value)

    def test_int_enum_by_value_text(self, parser: StrToTypeParser):
        class Level(enum.Enum):
            LOW = 1
            HIGH = 2

        assert parser.parse("2", Level) is Level.HIGH
        assert parser.parse(2, Level) is Level.HIGH

    def test_flag_combined_names(self, parser: StrToTypeParser):
        class Perm(enum.Flag):
            R = 1
            W = 2

        assert parser.parse("R|W", Perm) == Perm.R | Perm.W

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("R|X", Perm)


class TestLiteral:
    def test_literal(self, parser: StrToTypeParser):
        from typing import Literal

        MyLiteral = Literal[1, 2, 3]
        assert parser.parse("1", MyLiteral) == 1
        assert parser.parse("False", Literal[True, False]) is False
        assert parser.parse(b"bytes", Literal[b"bytes", b"string"]) == b"bytes"

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("4", MyLiteral)

    def test_bool_literal_rejects_other_text(self, parser: StrToTypeParser):
        from typing import Literal

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("banana", Literal[False])

    def test_bytes_literal_from_text(self, parser: StrToTypeParser):
        from typing import Literal

        assert parser.parse("x", Literal[b"x"]) == b"x"


class TestBool:
    def test_bool_synonyms_default(self, parser: StrToTypeParser):
        for v in ["1", "true", "True", "TRUE", "yes", "YeS", "y", "Y", "on", "On"]:
            assert parser.parse(v, bool) is True

        for v in ["0", "false", "False", "FALSE", "no", "No", "n", "N", "off", "OFF"]:
            assert parser.parse(v, bool) is False

    def test_bool_case_sensitive_override(self):
        parser = get_parser()
        from strto.parsers import BoolParser

        parser.add(bool, BoolParser(case_sensitive=True))

        for v in ["true", "yes", "y", "on", "1"]:
            assert parser.parse(v, bool) is True

        for v in ["false", "no", "n", "off", "0"]:
            assert parser.parse(v, bool) is False

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("True", bool)

        with pytest.raises(ValueError, match="valid choices"):
            parser.parse("False", bool)


class TestAnnotated:
    def test_direct(self, parser: StrToTypeParser):
        from typing import Annotated

        assert parser.parse("5", Annotated[int, "meta"]) == 5

    def test_list_item(self, parser: StrToTypeParser):
        from typing import Annotated

        assert parser.parse("1,2,3", list[Annotated[int, "meta"]]) == [1, 2, 3]

    def test_union(self, parser: StrToTypeParser):
        from typing import Annotated

        assert parser.parse("1.5", Annotated[int | float, "meta"]) == 1.5


class TestIsSupported:
    class UnsupportedType:
        pass

    def test_basic_types(self, parser: StrToTypeParser):
        assert parser.is_supported(int) is True
        assert parser.is_supported(float) is True
        assert parser.is_supported(str) is True
        assert parser.is_supported(bool) is True

        assert parser.is_supported(self.UnsupportedType) is False
        assert parser.is_supported(bytes) is False

    def test_generic_types(self, parser: StrToTypeParser):
        assert parser.is_supported(list[int]) is True
        assert parser.is_supported(list[float]) is True
        assert parser.is_supported(list[str]) is True
        assert parser.is_supported(dict[str, int]) is True
        assert parser.is_supported(dict[str, float]) is True
        assert parser.is_supported(set[int]) is True

        assert parser.is_supported(list[self.UnsupportedType]) is False
        assert parser.is_supported(dict[self.UnsupportedType, int]) is False

        assert parser.is_supported(tuple[int, ...]) is True
        assert parser.is_supported(tuple[int, str]) is True
        assert parser.is_supported(tuple[self.UnsupportedType, ...]) is False
        assert parser.is_supported(tuple[int, self.UnsupportedType]) is False

    def test_union_types(self, parser: StrToTypeParser):
        assert parser.is_supported(int | float) is True
        assert parser.is_supported(str | int) is True
        assert parser.is_supported(float | str) is True

        assert parser.is_supported(int | self.UnsupportedType) is True  # int is supported
        assert parser.is_supported(self.UnsupportedType | bytes) is False

    def test_literal_types(self, parser: StrToTypeParser):
        from typing import Literal

        assert parser.is_supported(Literal[1, 2, 3]) is True
        assert parser.is_supported(Literal["a", "b", "c"]) is True
        assert parser.is_supported(Literal[True, False]) is True
        assert parser.is_supported(Literal[b"x"]) is True

    def test_literal_of_enum_member_is_unsupported(self, parser: StrToTypeParser):
        from typing import Literal

        class Color(enum.Enum):
            RED = 1

        assert parser.is_supported(Literal[Color.RED]) is False

    def test_enum_types(self, parser: StrToTypeParser):
        import enum

        class Color(enum.Enum):
            RED = 1
            GREEN = 2
            BLUE = 3

        assert parser.is_supported(Color) is True

    def test_unsupported_types(self, parser: StrToTypeParser):
        assert parser.is_supported(type) is False
        assert parser.is_supported(None) is False
