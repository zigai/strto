from __future__ import annotations

import array
import builtins
import collections
import dataclasses
import enum
import functools
import inspect
import json
import operator
import sys
import typing
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any, ClassVar, Generic, Protocol, TypeGuard, TypeVar, get_type_hints, overload

from objinspect import Class, Parameter
from objinspect.constants import EMPTY as OBJ_EMPTY
from objinspect.typing import (
    get_literal_choices,
    is_direct_literal,
    is_generic_alias,
    is_iterable_type,
    is_mapping_type,
    is_union_type,
    type_args,
    type_origin,
)

from strto.parsers import (
    ArrayParser,
    LiteralParser,
    Parser,
    load_iterable_items,
    load_mapping_value,
)
from strto.utils import (
    ParsedValue,
    ParseInput,
    TypeAnnotation,
    fmt_parser_err,
    unpacked_tuple_args,
    unwrap_type,
    unwrap_type_once,
)

T = TypeVar("T")
_PARSE_MISSING = object()
_NO_REPEATED_ITEM = object()
_NONE_TYPE = type(None)
_BUILTIN_COLLECTION_TYPES = (list, dict, set, tuple, frozenset)
_PASSTHROUGH_TYPES = (Any, object)
# Errors that mean "this union member cannot parse the value", so the next member is tried.
_MEMBER_PARSE_ERRORS = (ValueError, TypeError, KeyError, FileNotFoundError)
_VARIADIC_PARAM_KINDS = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)


class PydanticV2Field(Protocol):
    annotation: TypeAnnotation
    alias: str | None
    validation_alias: ParseInput


class PydanticV2Model(Protocol):
    model_config: ClassVar[Mapping[str, Any]]
    model_fields: ClassVar[Mapping[str, PydanticV2Field]]

    @classmethod
    def model_validate(cls, obj: ParseInput) -> ParsedValue: ...


@dataclasses.dataclass
class _KeyMatch:
    ignored: int = 0
    matched: int = 0

    def add(self, other: _KeyMatch) -> None:
        self.ignored += other.ignored
        self.matched += other.matched


def _has_key(container: ParseInput, key: str | int) -> bool:
    if isinstance(container, Mapping):
        return isinstance(key, str) and key in container

    return (
        isinstance(container, (list, tuple))
        and isinstance(key, int)
        and -len(container) <= key < len(container)
    )


def _has_path(container: ParseInput, path: tuple[str | int, ...]) -> bool:
    for key in path:
        if not _has_key(container, key):
            return False

        container = container[key]

    return True


def _tuple_item_types(
    sub_t: tuple[TypeAnnotation, ...],
) -> tuple[tuple[TypeAnnotation, ...], TypeAnnotation, tuple[TypeAnnotation, ...]]:
    """
    Split tuple type arguments into leading item types, a repeated item type and trailing types.

    Unpacked tuples such as `*tuple[int, ...]` are expanded. The repeated item type is
    `_NO_REPEATED_ITEM` for a fixed-length tuple.
    """
    if len(sub_t) == 2 and sub_t[1] is Ellipsis:
        return (), sub_t[0], ()

    head: list[TypeAnnotation] = []
    tail: list[TypeAnnotation] = []
    current, repeated = head, _NO_REPEATED_ITEM
    for arg in sub_t:
        nested = unpacked_tuple_args(arg)
        if nested is None:
            if arg is Ellipsis:
                raise TypeError("'...' is only valid as tuple[T, ...]")

            current.append(arg)
            continue

        nested_head, nested_repeated, nested_tail = _tuple_item_types(nested)
        current.extend(nested_head)
        if nested_repeated is not _NO_REPEATED_ITEM:
            if repeated is not _NO_REPEATED_ITEM:
                raise TypeError("a tuple type can unpack only one unbounded tuple")

            repeated, current = nested_repeated, tail
            current.extend(nested_tail)

    return tuple(head), repeated, tuple(tail)


def _tuple_types_for_length(
    sub_t: tuple[TypeAnnotation, ...], length: int
) -> tuple[TypeAnnotation, ...]:
    """Expand tuple annotations the same way for parsing and union key matching."""
    if len(sub_t) == 1 and unpacked_tuple_args(sub_t[0]) is None:  # tuple[T]
        return sub_t * length

    head, repeated, tail = _tuple_item_types(sub_t)
    if repeated is _NO_REPEATED_ITEM:
        if length != len(head):
            raise ValueError(f"expected {len(head)} items")

        return head

    fixed = len(head) + len(tail)
    if length < fixed:
        raise ValueError(f"expected at least {fixed} items")

    return head + (repeated,) * (length - fixed) + tail


def _format_type_for_repr(t: TypeAnnotation) -> str:
    name = getattr(t, "__name__", None)
    if name:
        return name

    return str(t)


class StrToTypeParser:
    def __init__(
        self,
        parsers: dict[Any, Parser | Callable[[str], Any]] | None = None,
        *,
        from_file: bool = False,
        allow_class_init: bool = False,
    ) -> None:
        self.parsers: dict[Any, Parser | Callable[[str], Any]] = parsers or {}
        self.from_file = from_file
        self.allow_class_init = allow_class_init

    def __len__(self) -> int:
        return len(self.parsers)

    def __getitem__(self, t: type[T]) -> Parser | Callable[[str], T]:
        return self.get(t)

    def add(self, t: type[T], parser: Parser | Callable[[str], T]) -> None:
        self.parsers[t] = parser

    def extend(self, parsers: dict[type[T], Parser | Callable[[str], T]]) -> None:
        self.parsers.update(parsers)

    def get(self, t: type[T]) -> Parser | Callable[[str], T]:
        return self.parsers[t]

    def get_parse_func(self, t: type[T]) -> ParseFunc[T]:
        return ParseFunc(self, t)

    def is_supported(self, t: TypeAnnotation) -> bool:
        """Check if a type is supported for parsing."""
        return self._is_supported(t, set())

    def _is_supported(
        self,
        t: TypeAnnotation,
        seen: set[TypeAnnotation],
        *,
        every_union_member: bool = False,
    ) -> bool:
        """
        Check `t` recursively.

        A union is supported when any member is, or with `every_union_member`, only when all are.
        """
        check = functools.partial(
            self._is_supported, seen=seen, every_union_member=every_union_member
        )
        try:
            parser, t = self._resolve_type(t)
            if parser is not None:
                return True
            if self._is_directly_supported(t, seen, check):
                return True
            if is_generic_alias(t):
                return self._is_generic_supported(t, check)
            if is_union_type(t):
                members = (check(arg) for arg in type_args(t))
                return all(members) if every_union_member else any(members)
        except (TypeError, ValueError):
            return False

        return False

    def _is_directly_supported(
        self,
        t: TypeAnnotation,
        seen: set[TypeAnnotation],
        check: Callable[[TypeAnnotation], bool],
    ) -> bool:
        if t in _PASSTHROUGH_TYPES or self._is_pydantic_v2_model(t):
            return True
        if self._is_dataclass_type(t):
            return self._are_dataclass_fields_supported(t, seen, check)
        if self.allow_class_init and self._is_class_init_parsable(t):
            return True
        if is_direct_literal(t):
            return all(
                type(choice) in LiteralParser.CHOICE_TYPES for choice in get_literal_choices(t)
            )

        return inspect.isclass(t) and issubclass(t, enum.Enum)

    def _are_dataclass_fields_supported(
        self,
        t: type[Any],
        seen: set[TypeAnnotation],
        check: Callable[[TypeAnnotation], bool],
    ) -> bool:
        if t in seen:
            return True

        # `seen` holds only the dataclasses being checked, so recursive fields terminate while a
        # failed check does not mark the dataclass as supported for later union members.
        seen.add(t)
        try:
            hints = self._get_type_hints_for_class(t)
            return all(
                check(param_type)
                for param in self._get_init_params(t)
                if param.kind not in _VARIADIC_PARAM_KINDS
                and (param_type := hints.get(param.name, param.type)) is not OBJ_EMPTY
            )
        finally:
            seen.discard(t)

    def _is_generic_supported(
        self,
        t: TypeAnnotation,
        check: Callable[[TypeAnnotation], bool],
    ) -> bool:
        base_t = type_origin(t)
        sub_t = type_args(t)

        if is_mapping_type(base_t):
            item_types = self._mapping_item_types(base_t, sub_t)
            if item_types is None or not self._is_constructible_generic_base(base_t):
                return False

            return all(check(item_t) for item_t in item_types)

        if base_t is array.array:
            item_t = sub_t[0] if sub_t else None
            return item_t is None or (
                inspect.isclass(item_t) and ArrayParser.get_type_code(item_t) is not None
            )

        if is_iterable_type(base_t):
            if not self._is_constructible_generic_base(base_t):
                return False

            return self._is_iterable_alias_supported(base_t, sub_t, check)

        return False

    def _is_constructible_generic_base(self, base_t: TypeAnnotation) -> bool:
        return callable(base_t) and not (inspect.isclass(base_t) and inspect.isabstract(base_t))

    def _mapping_item_types(
        self,
        base_t: TypeAnnotation,
        sub_t: tuple[TypeAnnotation, ...],
    ) -> tuple[TypeAnnotation, TypeAnnotation] | None:
        if inspect.isclass(base_t) and issubclass(base_t, collections.Counter):
            return (sub_t[0], int) if len(sub_t) == 1 else None
        if len(sub_t) != 2:
            return None

        key_type, value_type = sub_t

        return key_type, value_type

    def _is_iterable_alias_supported(
        self,
        base_t: TypeAnnotation,
        sub_t: tuple[TypeAnnotation, ...],
        check: Callable[[TypeAnnotation], bool],
    ) -> bool:
        if base_t is tuple:  # tuple[T] or tuple[T, ...] or fixed-length tuple[T1, T2, ...]
            return self._is_tuple_alias_supported(sub_t, check)
        if not sub_t:
            return False

        return check(sub_t[0])

    def _is_tuple_alias_supported(
        self,
        sub_t: tuple[TypeAnnotation, ...],
        check: Callable[[TypeAnnotation], bool],
    ) -> bool:
        try:
            head, repeated, tail = _tuple_item_types(sub_t)
        except TypeError:
            return False

        item_types = (*head, *tail) if repeated is _NO_REPEATED_ITEM else (*head, repeated, *tail)
        return bool(item_types) and all(check(item_t) for item_t in item_types)

    @overload
    def parse(self, value: ParseInput, t: type[T]) -> T: ...

    @overload
    def parse(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue: ...

    def parse(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue:
        parser, t = self._resolve_type(t)
        if parser is not None:
            return parser(value)
        if self._is_returned_unchanged(value, t):
            return value

        parsed = self._parse_known_type(value, t)
        if parsed is not _PARSE_MISSING:
            return parsed

        return self._parse_special(value, t)

    def _resolve_type(
        self,
        t: TypeAnnotation,
    ) -> tuple[Parser | Callable[[str], Any] | None, TypeAnnotation]:
        """Unwrap `t` layer by layer until a registered parser or a plain type is found."""
        while True:
            parser = self._registered_parser(t)
            if parser is not None:
                return parser, t

            unwrapped = unwrap_type_once(t)
            if unwrapped is t:
                return None, t

            t = unwrapped

    def _registered_parser(self, t: TypeAnnotation) -> Parser | Callable[[str], Any] | None:
        try:
            return self.parsers.get(t)
        except TypeError:  # unhashable annotations, such as Annotated metadata holding a dict
            return None

    def _is_returned_unchanged(self, value: ParseInput, t: TypeAnnotation) -> bool:
        if t in _PASSTHROUGH_TYPES:
            return True
        if value is None:
            return self._admits_none(t)

        return self._is_passthrough_collection_instance(value, t)

    def _admits_none(self, t: TypeAnnotation) -> bool:
        if t is None or t is _NONE_TYPE:
            return True

        return is_union_type(t) and any(unwrap_type(arg) is _NONE_TYPE for arg in type_args(t))

    def _is_passthrough_collection_instance(self, value: ParseInput, t: TypeAnnotation) -> bool:
        return t in _BUILTIN_COLLECTION_TYPES and isinstance(value, t)

    def _parse_known_type(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue:
        if self._is_dataclass_type(t):
            return self._parse_dataclass(value, t)
        if self._is_pydantic_v2_model(t):
            return self._parse_pydantic_v2(value, t)
        if self.allow_class_init and self._is_class_init_parsable(t):
            return self._parse_class_init(value, t)

        return self._parse_alias_or_union(value, t)

    def _parse_alias_or_union(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue:
        if is_generic_alias(t):
            return self._parse_alias(value, t)
        if is_union_type(t):
            return self._parse_union(value, t)

        return _PARSE_MISSING

    def _parse_alias(self, value: ParseInput, t: type[T]) -> ParsedValue:
        base_t = type_origin(t)
        sub_t = type_args(t)

        if is_mapping_type(base_t):
            if not self._is_constructible_generic_base(base_t):
                raise TypeError(fmt_parser_err(value, t, "unsupported abstract mapping type"))

            item_types = self._mapping_item_types(base_t, sub_t)
            if item_types is None:
                raise TypeError(fmt_parser_err(value, t, "unsupported mapping type arguments"))

            return self._parse_mapping_alias(value, t, base_t, *item_types)

        if base_t is array.array:
            item_t = sub_t[0] if sub_t else None
            type_code = ArrayParser.get_type_code(item_t if inspect.isclass(item_t) else None)
            parser = ArrayParser(type_code=type_code)

            return parser(value)

        if is_iterable_type(base_t):
            if not self._is_constructible_generic_base(base_t):
                raise TypeError(fmt_parser_err(value, t, "unsupported abstract iterable type"))

            return self._parse_iterable_alias(value, t, base_t, sub_t)

        raise TypeError(fmt_parser_err(value, t, "unsupported generic alias"))

    def _parse_mapping_alias(
        self,
        value: ParseInput,
        t: type[T],
        base_t: TypeAnnotation,
        key_type: TypeAnnotation,
        value_type: TypeAnnotation,
    ) -> ParsedValue:
        mapping_instance = base_t()
        items = load_mapping_value(value, t, from_file=self.from_file)
        for key, item_value in items.items():
            parsed_key = self.parse(key, key_type)
            if parsed_key in mapping_instance:
                raise ValueError(fmt_parser_err(key, t, "duplicate key after conversion"))

            mapping_instance[parsed_key] = self.parse(item_value, value_type)

        return mapping_instance

    def _parse_iterable_alias(
        self,
        value: ParseInput,
        t: type[T],
        base_t: TypeAnnotation,
        sub_t: tuple[TypeAnnotation, ...],
    ) -> ParsedValue:
        parts = load_iterable_items(value, t, from_file=self.from_file)

        if base_t is tuple:
            return self._parse_tuple_alias(parts, value, t, sub_t)

        item_t = sub_t[0]  # iterables with single parameter, e.g., list[T], set[T]

        return base_t([self.parse(item, item_t) for item in parts])

    def _parse_tuple_alias(
        self,
        parts: list[ParseInput],
        value: ParseInput,
        t: type[T],
        sub_t: tuple[TypeAnnotation, ...],
    ) -> tuple[ParsedValue, ...]:
        try:
            item_types = _tuple_types_for_length(sub_t, len(parts))
        except (TypeError, ValueError) as e:
            raise type(e)(fmt_parser_err(value, t, str(e))) from e

        return tuple(
            self.parse(item, item_t) for item, item_t in zip(parts, item_types, strict=True)
        )

    def _parse_union(self, value: ParseInput, t: type[T]) -> ParsedValue:
        """
        Return the first member that parses the value.

        For mapping input, a model member that ignores some of the keys, counted through nested
        models, is used only when no member reads all of them. Among such members, the one that
        ignores the fewest keys wins, then the one that reads the most.
        """
        members = type_args(t)
        mapping = self._union_input_mapping(value, members)
        best = _PARSE_MISSING
        best_rank: tuple[int, int] | None = None
        for member_t in members:
            parsed = self._try_parse_union_value(value, member_t)
            if parsed is _PARSE_MISSING:
                continue

            match = None if mapping is None else self._key_match(mapping, member_t)
            if match is None or match.ignored == 0:
                return parsed

            rank = (-match.ignored, match.matched)
            if best_rank is None or rank > best_rank:
                best, best_rank = parsed, rank

        if best is not _PARSE_MISSING:
            return best

        tried = ", ".join(getattr(item_t, "__name__", str(item_t)) for item_t in type_args(t))

        raise ValueError(fmt_parser_err(value, t, f"tried types: {tried}"))

    def _try_parse_union_value(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue:
        try:
            return self.parse(value, t)
        except _MEMBER_PARSE_ERRORS:
            return _PARSE_MISSING

    def _union_input_mapping(
        self,
        value: ParseInput,
        members: tuple[TypeAnnotation, ...],
    ) -> Mapping[ParseInput, ParseInput] | None:
        if all(self._accepted_fields(member_t) is None for member_t in members):
            return None
        if isinstance(value, Mapping):
            return value
        if not isinstance(value, (str, bytes, bytearray)):
            return None

        try:
            return load_mapping_value(value, from_file=self.from_file)
        except _MEMBER_PARSE_ERRORS:
            return None

    def _key_match(
        self,
        mapping: Mapping[ParseInput, ParseInput],
        t: TypeAnnotation,
    ) -> _KeyMatch | None:
        """Count the keys of `mapping` that model `t` reads and ignores, through nested models."""
        fields = self._accepted_fields(t)
        if fields is None:
            return None

        match = _KeyMatch()
        for key, item in mapping.items():
            if key not in fields:
                match.ignored += 1
                continue

            match.matched += 1
            nested = self._nested_key_match(item, fields[key])
            if nested is not None:
                match.add(nested)

        return match

    def _nested_key_match(self, value: ParseInput, t: TypeAnnotation) -> _KeyMatch | None:
        parser, t = self._resolve_type(t)
        if parser is not None or t in _PASSTHROUGH_TYPES:
            return None
        # Key/value input keeps inline JSON verbatim. Inspect its structure
        # without running a field parser or loading a file a second time.
        if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
            try:
                value = json.loads(value)
            except ValueError:
                return None

        if is_union_type(t):
            matches = [
                match
                for member_t in type_args(t)
                if (match := self._nested_key_match(value, member_t)) is not None
            ]
            return min(matches, key=lambda match: (match.ignored, -match.matched), default=None)

        return self._container_key_match(value, t)

    def _container_key_match(self, value: ParseInput, t: TypeAnnotation) -> _KeyMatch | None:
        """Follow the value type of a mapping or each position of a sequence."""
        if isinstance(value, Mapping):
            if is_generic_alias(t) and is_mapping_type(type_origin(t)):
                item_types = self._mapping_item_types(type_origin(t), type_args(t))
                if item_types is not None:
                    _, value_type = item_types
                    return self._items_key_match((item, value_type) for item in value.values())

            return self._key_match(value, t)
        if isinstance(value, (list, tuple)) and is_generic_alias(t):
            base_t = type_origin(t)
            sub_t = type_args(t)
            if base_t is tuple:
                try:
                    positions = _tuple_types_for_length(sub_t, len(value))
                except (TypeError, ValueError):
                    # An unselected branch of a nested union may have a different shape.
                    return None

                return self._items_key_match(zip(value, positions, strict=True))
            if len(sub_t) == 1 and not is_mapping_type(base_t):
                return self._items_key_match((item, sub_t[0]) for item in value)

        return None

    def _items_key_match(
        self, items: Iterable[tuple[ParseInput, TypeAnnotation]]
    ) -> _KeyMatch | None:
        total: _KeyMatch | None = None
        for item, item_t in items:
            match = self._nested_key_match(item, item_t)
            if match is not None:
                total = total or _KeyMatch()
                total.add(match)

        return total

    def _accepted_fields(self, t: TypeAnnotation) -> dict[ParseInput, TypeAnnotation] | None:
        """Map the input keys a model type reads to their types, or None for non-keyed types."""
        parser, t = self._resolve_type(t)
        if parser is not None:
            return None
        if self._is_dataclass_type(t):
            return self._dataclass_field_types(t)[0]
        if self._is_pydantic_v2_model(t):
            if self._is_pydantic_root_model(t):
                return None

            return self._pydantic_accepted_fields(t)
        if self.allow_class_init and self._is_class_init_parsable(t):
            return self._class_init_accepted_fields(t)

        return None

    def _pydantic_accepted_fields(self, t: type[PydanticV2Model]) -> dict[ParseInput, Any]:
        fields: dict[ParseInput, TypeAnnotation] = {}
        for field_t, paths in self._pydantic_field_paths(t):
            for path in paths:
                fields.setdefault(path[0], field_t if len(path) == 1 else Any)

        return fields

    def _class_init_accepted_fields(
        self,
        t: type[Any],
    ) -> dict[ParseInput, TypeAnnotation] | None:
        if typing.is_typeddict(t):
            return dict(get_type_hints(t, include_extras=True))
        if issubclass(t, tuple) and hasattr(t, "_fields"):
            hints = self._get_type_hints_for_class(t)
            return {name: hints.get(name, Any) for name in t._fields}

        params = self._get_init_params(t)
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            return None

        init_hints = self._get_init_type_hints(t)
        class_hints = self._get_type_hints_for_class(t)
        return {
            p.name: self._resolve_class_init_param_type(p, init_hints, class_hints, t)
            for p in params
            if p.kind != inspect.Parameter.VAR_POSITIONAL
        }

    def _parse_special(self, value: ParseInput, t: TypeAnnotation) -> ParsedValue:
        """Parse enum or literal."""
        if inspect.isclass(t) and issubclass(t, enum.Enum):
            return self._parse_enum(value, t)

        if is_direct_literal(t):
            parser = LiteralParser(
                get_literal_choices(t),
                target_t=t,
            )
            return parser(value)

        raise TypeError(
            fmt_parser_err(
                value,
                t,
                "unsupported type; add a custom parser via parser.add(T, ...).",
            )
        )

    def _parse_enum(self, value: ParseInput, t: type[enum.Enum]) -> enum.Enum:
        if isinstance(value, t):
            return value
        if issubclass(t, enum.Flag) and isinstance(value, str) and "|" in value:
            members = [self._parse_enum_member(part.strip(), t) for part in value.split("|")]
            return functools.reduce(operator.or_, members)

        return self._parse_enum_member(value, t)

    def _parse_enum_member(self, value: ParseInput, t: type[enum.Enum]) -> enum.Enum:
        lookups = (
            (self._enum_member_by_value, self._enum_member_by_name)
            if issubclass(t, str)
            else (
                self._enum_member_by_name,
                self._enum_member_by_value,
                self._enum_member_by_parsed_value,
            )
        )
        for lookup in lookups:
            member = lookup(value, t)
            if member is not None:
                return member

        members = t.__members__
        name_choices = list(members)
        if issubclass(t, str):
            value_choices = [member.value for member in members.values()]
            detail = f"valid values: {value_choices}; valid names: {name_choices}"
        else:
            detail = f"valid choices: {name_choices}"

        raise ValueError(fmt_parser_err(value, t, detail))

    def _enum_member_by_name(self, value: ParseInput, t: type[enum.Enum]) -> enum.Enum | None:
        return t.__members__.get(value) if isinstance(value, str) else None

    def _enum_member_by_value(self, value: ParseInput, t: type[enum.Enum]) -> enum.Enum | None:
        try:
            return t(value)
        except (ValueError, TypeError):
            return None

    def _enum_member_by_parsed_value(
        self,
        value: ParseInput,
        t: type[enum.Enum],
    ) -> enum.Enum | None:
        if not isinstance(value, str):
            return None

        for member in t.__members__.values():
            value_t = type(member.value)
            parser = self._registered_parser(value_t)
            if parser is None or value_t is str:
                continue

            try:
                parsed = parser(value)
            except _MEMBER_PARSE_ERRORS:
                continue

            if type(parsed) is value_t and parsed == member.value:
                return member

        return None

    def _is_dataclass_type(self, t: TypeAnnotation) -> bool:
        return inspect.isclass(t) and dataclasses.is_dataclass(t)

    def _is_pydantic_v2_model(self, t: TypeAnnotation) -> TypeGuard[type[PydanticV2Model]]:
        if not inspect.isclass(t):
            return False

        # A pydantic model can only exist after pydantic was imported; avoid paying for that import.
        pydantic = sys.modules.get("pydantic")
        if pydantic is None:
            return False

        base = getattr(pydantic, "BaseModel", None)
        if base is None:
            return False
        if not hasattr(base, "model_validate"):
            return False

        return issubclass(t, base)

    def _is_class_init_parsable(self, t: TypeAnnotation) -> bool:
        if not inspect.isclass(t):
            return False
        if self._is_dataclass_type(t) or self._is_pydantic_v2_model(t):
            return False
        if issubclass(t, enum.Enum):
            return False

        return t is not _NONE_TYPE and t not in _BUILTIN_COLLECTION_TYPES

    def _get_init_params(self, t: type[Any]) -> list[Parameter]:
        cls_info = Class(t)
        params = cls_info.init_args
        return params or []

    def _get_type_hints_for_class(self, t: type[Any]) -> dict[str, Any]:
        try:
            return get_type_hints(t, include_extras=True)
        except (TypeError, NameError):
            try:
                return get_type_hints(t)
            except (TypeError, NameError):
                annotations = dict(getattr(t, "__annotations__", {}) or {})
                return self._resolve_string_annotations(annotations, t)

    def _get_init_type_hints(self, t: type[Any]) -> dict[str, Any]:
        try:
            return get_type_hints(t.__init__, include_extras=True)
        except (TypeError, NameError, AttributeError):
            return {}

    def _resolve_string_annotations(
        self,
        annotations: Mapping[str, Any],
        t: type[Any],
    ) -> dict[str, Any]:
        return {
            name: self._resolve_annotation(annotation, t)
            for name, annotation in annotations.items()
        }

    def _resolve_annotation(self, annotation: TypeAnnotation, t: type[Any]) -> TypeAnnotation:
        if isinstance(annotation, typing.ForwardRef):
            annotation = annotation.__forward_arg__

        if isinstance(annotation, str):
            module = sys.modules.get(t.__module__)
            module_ns = vars(module) if module is not None else {}
            if annotation in module_ns:
                return module_ns[annotation]

            builtin = getattr(builtins, annotation, None)
            if builtin is not None:
                return builtin

        return annotation

    def _parse_fields(
        self,
        value: ParseInput,
        t: TypeAnnotation,
        mapping: Mapping[ParseInput, ParseInput],
        field_types: Mapping[str, TypeAnnotation],
        required: Collection[str],
    ) -> dict[str, ParsedValue]:
        missing = [name for name in field_types if name in required and name not in mapping]
        if missing:
            raise ValueError(
                fmt_parser_err(value, t, f"missing required fields: {', '.join(missing)}")
            )

        return {
            name: self.parse(mapping[name], field_t)
            for name, field_t in field_types.items()
            if name in mapping
        }

    def _parse_dataclass(self, value: ParseInput, t: type[T]) -> T:
        if isinstance(value, t):
            return value

        mapping = load_mapping_value(value, t, from_file=self.from_file)
        field_types, required = self._dataclass_field_types(t)
        return t(**self._parse_fields(value, t, mapping, field_types, required))

    def _dataclass_field_types(self, t: type[Any]) -> tuple[dict[str, TypeAnnotation], list[str]]:
        """Return the init field types of dataclass `t` and the names of its required fields."""
        hints = self._get_type_hints_for_class(t)
        field_types: dict[str, TypeAnnotation] = {}
        required: list[str] = []
        for param in self._get_init_params(t):
            if param.kind in _VARIADIC_PARAM_KINDS:
                continue

            param_type = hints.get(param.name, param.type)
            field_types[param.name] = Any if param_type is OBJ_EMPTY else param_type
            if param.default is OBJ_EMPTY:
                required.append(param.name)

        return field_types, required

    def _parse_pydantic_v2(self, value: ParseInput, t: type[PydanticV2Model]) -> ParsedValue:
        if isinstance(value, t):
            return value
        if self._is_pydantic_root_model(t):
            return t.model_validate(
                self._parse_pydantic_value(value, t.model_fields["root"].annotation)
            )

        parsed: ParseInput = dict(load_mapping_value(value, t, from_file=self.from_file))
        for field_t, paths in self._pydantic_field_paths(t):
            path = next((path for path in paths if _has_path(parsed, path)), None)
            if path is not None:
                parsed = self._parse_pydantic_path_value(parsed, path, field_t)

        return t.model_validate(parsed)

    def _parse_pydantic_path_value(
        self,
        container: ParseInput,
        path: tuple[str | int, ...],
        field_type: TypeAnnotation,
    ) -> ParsedValue:
        """Return a copy of `container` with the value at existing `path` parsed as `field_type`."""
        if not path:
            return self._parse_pydantic_value(container, field_type)

        key, rest = path[0], path[1:]
        if isinstance(key, str):  # an existing path has string keys only into mappings
            return {
                **container,
                key: self._parse_pydantic_path_value(container[key], rest, field_type),
            }

        items = list(container)
        items[key] = self._parse_pydantic_path_value(items[key], rest, field_type)
        return tuple(items) if isinstance(container, tuple) else items

    def _parse_pydantic_value(self, raw: ParseInput, field_type: TypeAnnotation) -> ParsedValue:
        if not self.is_supported(field_type):
            return raw  # pydantic validates types strto has no parser for

        try:
            return self.parse(raw, field_type)
        except _MEMBER_PARSE_ERRORS:
            if self._is_supported(field_type, set(), every_union_member=True):
                raise

            return raw  # a union member strto cannot parse may still accept it in pydantic

    def _pydantic_field_paths(
        self,
        t: type[PydanticV2Model],
    ) -> list[tuple[TypeAnnotation, list[tuple[str | int, ...]]]]:
        """Return each field's type and the input key paths pydantic reads it from, in order."""
        alias_path = sys.modules["pydantic"].AliasPath
        config = t.model_config
        by_alias = config.get("validate_by_alias", True)
        by_name = config.get("validate_by_name", config.get("populate_by_name", False))
        fields: list[tuple[TypeAnnotation, list[tuple[str | int, ...]]]] = []
        for name, field in t.model_fields.items():
            alias = field.alias if field.validation_alias is None else field.validation_alias
            paths: list[tuple[str | int, ...]] = []
            if alias is not None and by_alias:
                for choice in getattr(alias, "choices", [alias]):
                    if isinstance(choice, str):
                        paths.append((choice,))
                    elif isinstance(choice, alias_path):
                        paths.append(tuple(choice.path))
            if alias is None or by_name:
                paths.append((name,))

            fields.append((field.annotation, paths))

        return fields

    def _is_pydantic_root_model(self, t: type[PydanticV2Model]) -> bool:
        root_model = getattr(sys.modules["pydantic"], "RootModel", None)
        return root_model is not None and issubclass(t, root_model)

    def _parse_class_init(self, value: ParseInput, t: type[T]) -> T:
        if typing.is_typeddict(t):
            mapping = load_mapping_value(value, t, from_file=self.from_file)
            return self._parse_typed_dict(value, t, mapping)
        if isinstance(value, t):
            return value

        mapping = load_mapping_value(value, t, from_file=self.from_file)
        if issubclass(t, tuple) and hasattr(t, "_fields"):
            return self._parse_named_tuple(value, t, mapping)

        return self._parse_init_args(value, t, mapping)

    def _parse_init_args(
        self,
        value: ParseInput,
        t: type[T],
        mapping: Mapping[ParseInput, ParseInput],
    ) -> T:
        params = self._get_init_params(t)
        init_hints = self._get_init_type_hints(t)
        class_hints = self._get_type_hints_for_class(t)
        field_types: dict[str, TypeAnnotation] = {}
        required: list[str] = []
        positional_only: list[Parameter] = []
        var_keyword: Parameter | None = None
        for param in params:
            if param.kind == inspect.Parameter.VAR_POSITIONAL:
                continue
            if param.kind == inspect.Parameter.VAR_KEYWORD:
                var_keyword = param
                continue

            field_types[param.name] = self._resolve_class_init_param_type(
                param, init_hints, class_hints, t
            )
            if param.default is OBJ_EMPTY:
                required.append(param.name)

            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                positional_only.append(param)

        kwargs = self._parse_fields(value, t, mapping, field_types, required)
        args = self._pop_positional_args(kwargs, positional_only)

        if var_keyword is not None:
            extra_type = self._resolve_class_init_param_type(
                var_keyword, init_hints, class_hints, t
            )
            extra = {key: raw for key, raw in mapping.items() if key not in field_types}
            kwargs.update({key: self.parse(raw, extra_type) for key, raw in extra.items()})

        return t(*args, **kwargs)

    def _pop_positional_args(
        self,
        kwargs: dict[str, ParsedValue],
        params: list[Parameter],
    ) -> list[ParsedValue]:
        """Move positional-only values out of `kwargs`, filling omitted ones with defaults."""
        given = [index for index, param in enumerate(params) if param.name in kwargs]
        if not given:
            return []

        return [
            kwargs.pop(param.name) if param.name in kwargs else param.default
            for param in params[: given[-1] + 1]
        ]

    def _parse_typed_dict(
        self,
        value: ParseInput,
        t: type[T],
        mapping: Mapping[ParseInput, ParseInput],
    ) -> T:
        field_types = get_type_hints(t, include_extras=True)
        required = {
            name
            for name, hint in field_types.items()
            if self._is_required_typed_dict_key(t, name, hint)
        }
        return t(**self._parse_fields(value, t, mapping, field_types, required))

    def _is_required_typed_dict_key(self, t: type[Any], name: str, hint: TypeAnnotation) -> bool:
        # `__required_keys__` misses `Required`/`NotRequired` written as postponed annotations,
        # so an explicit qualifier in the evaluated hint takes precedence.
        while (origin := typing.get_origin(hint)) is not None:
            if origin is typing.Required:
                return True
            if origin is typing.NotRequired:
                return False

            unwrapped = unwrap_type_once(hint)
            if unwrapped is hint:
                break

            hint = unwrapped

        return name in t.__required_keys__

    def _parse_named_tuple(
        self,
        value: ParseInput,
        t: type[T],
        mapping: Mapping[ParseInput, ParseInput],
    ) -> T:
        hints = self._get_type_hints_for_class(t)
        fields: tuple[str, ...] = getattr(t, "_fields", ())
        defaults: dict[str, Any] = getattr(t, "_field_defaults", {})
        field_types = {name: hints.get(name, Any) for name in fields}
        required = [name for name in fields if name not in defaults]

        return t(**self._parse_fields(value, t, mapping, field_types, required))

    def _resolve_class_init_param_type(
        self,
        param: Parameter,
        init_hints: Mapping[str, TypeAnnotation],
        class_hints: Mapping[str, TypeAnnotation],
        t: type[T],
    ) -> TypeAnnotation:
        if param.name in init_hints:
            return init_hints[param.name]

        param_type = param.type
        if param_type is OBJ_EMPTY:
            param_type = class_hints.get(param.name, Any)
        else:
            param_type = self._resolve_annotation(param_type, t)

        return Any if param_type is OBJ_EMPTY else param_type


class ParseFunc(Generic[T]):
    def __init__(self, parser: StrToTypeParser, t: type[T]) -> None:
        self._parser = parser
        self._t = t

    def __call__(self, value: str) -> T:
        return self._parser.parse(value, self._t)

    def __repr__(self) -> str:
        return f"parser[{_format_type_for_repr(self._t)}]"


def get_parser(from_file: bool = True, *, allow_class_init: bool = False) -> StrToTypeParser:
    import datetime
    import decimal
    import fractions
    import pathlib
    import uuid
    from collections import Counter, OrderedDict, deque

    from strto.parsers import (
        BoolParser,
        BytesParser,
        Cast,
        DateParser,
        DatetimeParser,
        ExactNumberParser,
        FloatParser,
        IntParser,
        IterableParser,
        MappingParser,
        RangeParser,
        SliceParser,
        TimedeltaParser,
        TimeParser,
    )

    DIRECTLY_CASTABLE_TYPES = [
        str,
        pathlib.Path,
        pathlib.PosixPath,
        pathlib.WindowsPath,
        pathlib.PureWindowsPath,
        pathlib.PurePosixPath,
        uuid.UUID,
    ]

    ITERABLE_TYPES = [list, frozenset, deque, set, tuple]
    MAPPING_TYPES_CAST = [dict, OrderedDict, Counter]
    MAPPING_TYPES_UNPACK = []

    parser = StrToTypeParser(from_file=from_file, allow_class_init=allow_class_init)
    for t in DIRECTLY_CASTABLE_TYPES:
        parser.add(t, Cast(t))

    for t in MAPPING_TYPES_CAST:
        parser.add(t, MappingParser(t, from_file=from_file, mode="cast"))

    for t in MAPPING_TYPES_UNPACK:
        parser.add(t, MappingParser(t, from_file=from_file, mode="unpack"))

    for t in ITERABLE_TYPES:
        parser.add(t, IterableParser(t, from_file=from_file))

    parser.add(decimal.Decimal, ExactNumberParser(decimal.Decimal))
    parser.add(fractions.Fraction, ExactNumberParser(fractions.Fraction))
    parser.add(bytearray, BytesParser(bytearray))
    parser.extend(
        {
            int: IntParser(),
            float: FloatParser(),
            bool: BoolParser(),
            range: RangeParser(),
            slice: SliceParser(),
            datetime.datetime: DatetimeParser(),
            datetime.date: DateParser(),
            datetime.time: TimeParser(),
            datetime.timedelta: TimedeltaParser(),
            array.array: ArrayParser(),
        }
    )

    return parser


__all__ = ["ParseFunc", "StrToTypeParser", "get_parser"]
