import sys
import typing
from typing import Annotated

import pytest

from strto import StrToTypeParser


class TestTypeAlias:
    def test_simple_type_alias(self, parser: StrToTypeParser) -> None:
        type IntAlias = int
        assert parser.parse("42", IntAlias) == 42

    def test_type_alias_to_list(self, parser: StrToTypeParser) -> None:
        type IntList = list[int]
        assert parser.parse("1,2,3", IntList) == [1, 2, 3]

    def test_nested_type_alias(self, parser: StrToTypeParser) -> None:
        type MyInt = int
        type MyIntList = list[MyInt]
        assert parser.parse("1,2,3", MyIntList) == [1, 2, 3]

    def test_type_alias_dict(self, parser: StrToTypeParser) -> None:
        type StrIntDict = dict[str, int]
        assert parser.parse('{"a":1,"b":2}', StrIntDict) == {"a": 1, "b": 2}

    def test_type_alias_tuple(self, parser: StrToTypeParser) -> None:
        type IntStrTuple = tuple[int, str]
        assert parser.parse("42,hello", IntStrTuple) == (42, "hello")

    def test_is_supported_type_alias(self, parser: StrToTypeParser) -> None:
        type IntAlias = int
        type IntList = list[int]
        assert parser.is_supported(IntAlias) is True
        assert parser.is_supported(IntList) is True

    def test_chained_type_alias(self, parser: StrToTypeParser) -> None:
        type A = int
        type B = A
        type C = B
        assert parser.parse("42", C) == 42

    def test_annotated_type_alias(self, parser: StrToTypeParser) -> None:
        type MyInt = int
        assert parser.parse("42", Annotated[MyInt, "meta"]) == 42

    def test_type_alias_of_annotated(self, parser: StrToTypeParser) -> None:
        type AnnotatedInt = Annotated[int, "metadata"]
        assert parser.parse("42", AnnotatedInt) == 42

    def test_type_alias_in_union(self, parser: StrToTypeParser) -> None:
        type MyInt = int
        assert parser.parse("42", MyInt | str) == 42
        assert parser.parse("hello", MyInt | str) == "hello"

    def test_custom_parser_for_type_alias_takes_priority(self, parser: StrToTypeParser) -> None:
        type Hex = int
        parser.add(Hex, lambda value: int(value, 16))
        assert parser.parse("ff", Hex) == 255
        assert parser.parse("10", int) == 10

    def test_generic_type_alias(self, parser: StrToTypeParser) -> None:
        type Items[T] = list[T]
        type Swapped[K, V] = dict[V, K]
        type Same[T] = T
        assert parser.parse("1,2", Items[int]) == [1, 2]
        assert parser.parse('{"1": "a"}', Swapped[str, int]) == {1: "a"}
        assert parser.parse("3", Same[int]) == 3
        assert parser.is_supported(Items[int])

    def test_variadic_generic_type_alias(self, parser: StrToTypeParser) -> None:
        type Row[*Ts] = tuple[*Ts]
        type Keyed[K, *Ts] = dict[K, tuple[*Ts]]
        assert parser.parse("1,a", Row[int, str]) == (1, "a")
        assert parser.parse('{"1": "2,b"}', Keyed[int, int, str]) == {1: (2, "b")}
        assert parser.is_supported(Row[int, str])

    @pytest.mark.skipif(sys.version_info < (3, 13), reason="type parameter defaults need 3.13")
    def test_generic_type_alias_with_default(self, parser: StrToTypeParser) -> None:
        T = typing.TypeVar("T")
        U = typing.TypeVar("U", default=str)  # pyrefly: ignore[unexpected-keyword]
        pair = typing.TypeAliasType("Pair", tuple[T, U], type_params=(T, U))
        assert parser.parse("1,a", pair[int]) == (1, "a")
        assert parser.parse("1,2", pair[int, int]) == (1, 2)

    def test_variadic_alias_with_unpacked_tuple_arguments(self, parser: StrToTypeParser) -> None:
        type Row[*Ts] = tuple[*Ts]
        assert parser.parse("1,2", Row[*tuple[int, ...]]) == (1, 2)
        assert parser.parse("a,1,2,b", Row[str, *tuple[int, ...], str]) == ("a", 1, 2, "b")
        assert parser.parse("1,a", Row[*tuple[int, str]]) == (1, "a")
        assert parser.parse("a,1,2", tuple[str, *tuple[int, ...]]) == ("a", 1, 2)

        with pytest.raises(ValueError, match="at least 2 items"):
            parser.parse("a", Row[str, *tuple[int, ...], str])

    @pytest.mark.skipif(sys.version_info < (3, 13), reason="type parameter defaults need 3.13")
    def test_generic_type_alias_with_dependent_defaults(self, parser: StrToTypeParser) -> None:
        T = typing.TypeVar("T")
        U = typing.TypeVar("U", default=T)  # pyrefly: ignore[unexpected-keyword]
        V = typing.TypeVar("V", default=list[T])  # pyrefly: ignore[unexpected-keyword]
        pair = typing.TypeAliasType("Pair", tuple[T, U], type_params=(T, U))
        lists = typing.TypeAliasType("Lists", dict[str, V], type_params=(T, V))
        assert parser.parse("1,2", pair[int]) == (1, 2)
        assert parser.parse('{"a": "1,2"}', lists[int]) == {"a": [1, 2]}

    @pytest.mark.skipif(sys.version_info < (3, 13), reason="type parameter defaults need 3.13")
    def test_variadic_generic_type_alias_with_default(self, parser: StrToTypeParser) -> None:
        T = typing.TypeVar("T")
        Ts = typing.TypeVarTuple(  # pyrefly: ignore[unexpected-keyword]
            "Ts", default=typing.Unpack[tuple[int, T]]
        )
        Rest = typing.TypeVarTuple(  # pyrefly: ignore[unexpected-keyword]
            "Rest", default=typing.Unpack[tuple[int, ...]]
        )
        row = typing.TypeAliasType("Row", tuple[T, *Ts], type_params=(T, Ts))
        tail = typing.TypeAliasType("Tail", tuple[T, *Rest], type_params=(T, Rest))
        assert parser.parse("a,1,b", row[str]) == ("a", 1, "b")
        assert parser.parse("a,b", row[str, str]) == ("a", "b")
        assert parser.parse("a,1,2,3", tail[str]) == ("a", 1, 2, 3)
