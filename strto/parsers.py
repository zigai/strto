import array
import ast
import datetime
import json
import math
import shlex
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar, Generic, Literal, Protocol, TypeAlias, TypeVar, overload

from strto.utils import ParseInput, TypeAnnotation, fmt_parser_err

ParseResultType = TypeVar("ParseResultType")
ParseResultType_co = TypeVar("ParseResultType_co", covariant=True)
IterableType = TypeVar("IterableType", bound="Iterable")
MappingType = TypeVar("MappingType", bound="Mapping")
NumericType = TypeVar("NumericType", int, float)
JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
JsonMapping: TypeAlias = dict[str, JsonValue]
BytesType = TypeVar("BytesType", bytes, bytearray)
ExactNumberType = TypeVar("ExactNumberType", Decimal, Fraction)

ITER_SEP = ","
SLICE_SEP = ":"
FROM_FILE_PREFIX = "@"


def _ensure_json_value(value: ParseInput) -> JsonValue:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list):
        return [_ensure_json_value(item) for item in value]
    if isinstance(value, dict):
        mapping: JsonMapping = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(fmt_parser_err(key, "mapping", "expected string key"))

            mapping[key] = _ensure_json_value(item)

        return mapping

    raise TypeError(fmt_parser_err(value, "JSON", "expected JSON-compatible value"))


def _split_kv_chunks(value: str) -> list[str]:
    chunks: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    for ch in value:
        if escape:
            buf.append(ch)
            escape = False
            continue

        if ch == "\\" and not in_single:
            buf.append(ch)
            escape = True
            continue

        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            continue

        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            continue

        if ch == ";" and not in_single and not in_double:
            chunk = "".join(buf).strip()
            if chunk:
                chunks.append(chunk)

            buf = []

            continue

        buf.append(ch)

    chunk = "".join(buf).strip()
    if chunk:
        chunks.append(chunk)

    return chunks


def _set_nested_value(target: JsonMapping, key: str, value: JsonValue) -> None:
    parts = key.split(".")
    current: JsonMapping = target
    for part in parts[:-1]:
        existing = current.get(part)
        if not isinstance(existing, dict):
            existing = {}
            current[part] = existing
        current = existing

    current[parts[-1]] = value


def parse_kv_mapping(value: str) -> JsonMapping:
    mapping: JsonMapping = {}
    for chunk in _split_kv_chunks(value):
        for token in shlex.split(chunk):
            if "=" not in token:
                raise ValueError(fmt_parser_err(token, "mapping", "expected key=value"))

            key, raw = token.split("=", 1)
            if not key:
                raise ValueError(fmt_parser_err(token, "mapping", "expected non-empty key"))

            if raw.startswith(("{", "[")):
                try:
                    parsed = json.loads(raw)
                except ValueError as e:
                    raise ValueError(
                        fmt_parser_err(raw, "mapping", f"invalid JSON value for key {key!r}")
                    ) from e
            else:
                parsed = raw

            _set_nested_value(mapping, key, parsed)

    return mapping


def load_data_from_file(path: str) -> JsonValue:
    from stdl.fs import json_load, yaml_load

    if path.endswith((".yaml", ".yml")):
        return _ensure_json_value(yaml_load(path))

    return _ensure_json_value(json_load(path))


def load_mapping_value(value: ParseInput, *, from_file: bool = False) -> Mapping[str, ParseInput]:
    if isinstance(value, Mapping):
        return value
    if not isinstance(value, str):
        raise TypeError(fmt_parser_err(value, "mapping", "expected string or mapping"))

    text = value.strip()
    if from_file and text.startswith(FROM_FILE_PREFIX):
        filepath = text[len(FROM_FILE_PREFIX) :]
        if Path(filepath).is_file():
            data = load_data_from_file(filepath)
            if isinstance(data, Mapping):
                return data

            raise TypeError(fmt_parser_err(value, "mapping", "expected mapping in file"))

        raise FileNotFoundError(fmt_parser_err(value, "mapping", "file not found"))

    try:
        parsed = json.loads(text)
    except ValueError:
        return parse_kv_mapping(text)

    if not isinstance(parsed, Mapping):
        raise TypeError(fmt_parser_err(value, "mapping", "expected JSON object"))

    return parsed


class Parser(Protocol[ParseResultType_co]):
    def __call__(self, value: str) -> ParseResultType_co: ...
    def clean(self, value: ParseInput) -> ParseInput: ...
    def parse(self, value: str) -> ParseResultType_co: ...


class ParserBase(ABC, Generic[ParseResultType]):
    """Abstract base class for runtime parser implementations."""

    def __call__(self, value: str) -> ParseResultType:
        cleaned = self.clean(value)
        return self.parse(cleaned)

    def clean(self, value: ParseInput) -> ParseInput:
        if isinstance(value, str):
            return value.strip()

        return value

    @abstractmethod
    def parse(self, value: str) -> ParseResultType:
        raise NotImplementedError


class Cast(ParserBase[ParseResultType]):
    """Cast a value to a type."""

    def __init__(self, t: type[ParseResultType]) -> None:
        self.t = t

    def clean(self, value: ParseInput) -> ParseInput:
        if self.t is str:
            return value

        return super().clean(value)

    def parse(self, value: ParseInput) -> ParseResultType:
        if isinstance(value, self.t):
            return value

        try:
            constructor: Any = self.t
            return constructor(value)
        except Exception as e:
            raise ValueError(fmt_parser_err(value, self.t)) from e


class ExactNumberParser(Cast[ExactNumberType]):
    """Cast a value to `Decimal` or `Fraction`, converting floats through their shortest repr."""

    def parse(self, value: ParseInput) -> ExactNumberType:
        if isinstance(value, float):
            value = repr(value)

        return super().parse(value)


class BytesParser(ParserBase[BytesType]):
    """
    Convert text to a bytes-like value by encoding it, and other values with the type's constructor.

    Args:
        t (type): `bytes` or `bytearray`.
        encoding (str): The encoding used for text input.
    """

    def __init__(self, t: type[BytesType], encoding: str = "utf-8") -> None:
        self.t = t
        self.encoding = encoding

    def clean(self, value: ParseInput) -> ParseInput:
        return value

    def parse(self, value: ParseInput) -> BytesType:
        if isinstance(value, self.t):
            return value
        if isinstance(value, str):
            try:
                return self.t(value, self.encoding)
            except UnicodeEncodeError as e:
                raise ValueError(
                    fmt_parser_err(value, self.t, f"not encodable as {self.encoding}")
                ) from e

        try:
            return self.t(value)
        except TypeError as e:
            raise TypeError(fmt_parser_err(value, self.t, "expected text, bytes or ints")) from e
        except ValueError as e:
            raise ValueError(fmt_parser_err(value, self.t, str(e))) from e


class IterableParser(ParserBase[IterableType]):
    """
    Convert a value to an iterable.

    Args:
        t (type): The type to of the iterable. Defaults to list.
        sep (str): The separator to split the value by.
        from_file (bool): Whether to allow the value to be a readable from a file.
    """

    @overload
    def __init__(
        self,
        t: type[IterableType],
        sep: str = ...,
        from_file: bool = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        t: None = ...,
        sep: str = ...,
        from_file: bool = ...,
    ) -> None: ...

    def __init__(
        self,
        t: type[IterableType] | None = None,
        sep: str = ITER_SEP,
        from_file: bool = False,
    ) -> None:
        self.t: type[IterableType] | None = t
        self.sep = sep
        self.from_file = from_file

    def parse(self, value: str | Iterable[str]) -> IterableType:
        parts: Iterable[ParseInput]
        if isinstance(value, str):
            if self.from_file and value.startswith(FROM_FILE_PREFIX):
                filepath = value[len(FROM_FILE_PREFIX) :]
                if Path(filepath).is_file():
                    parts = self.read_from_file(filepath)
                else:
                    raise FileNotFoundError(
                        fmt_parser_err(value, self.t or "iterable", "file not found")
                    )
            else:
                parts = [i.strip() for i in value.split(self.sep)]
        elif isinstance(value, Iterable):
            parts = [i.split(self.sep) for i in value]
        else:
            raise TypeError(
                fmt_parser_err(value, self.t or "iterable", "expected string or Iterable")
            )

        if self.t is not None:
            return self.t(parts)  # type: ignore[return-value]

        return parts  # type: ignore[return-value]

    def read_from_file(self, value: str) -> Iterable[str]:
        from stdl.fs import File

        data = File(value).should_exist().splitlines()
        if len(data) == 1 and self.sep in data[0]:
            data = data[0].split(self.sep)

        return [i.strip() for i in data]


class MappingParser(IterableParser[MappingType]):  # type: ignore[type-arg]
    """
    Convert a value to a mapping.

    Args:
        t (type): The type to cast mapping values to.
        sep (str): The separator to split the value by.
        from_file (bool): Whether to allow the value to be a readable from a file.
    """

    @overload
    def __init__(
        self,
        t: type[MappingType],
        mode: Literal["cast", "unpack"] = ...,
        sep: str = ...,
        from_file: bool = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        t: None = ...,
        mode: Literal["cast", "unpack"] = ...,
        sep: str = ...,
        from_file: bool = ...,
    ) -> None: ...

    def __init__(
        self,
        t: type[MappingType] | None = None,
        mode: Literal["cast", "unpack"] = "cast",
        sep: str = ITER_SEP,
        from_file: bool = False,
    ) -> None:
        super().__init__(t, sep, from_file)  # type: ignore[arg-type]

        self.mode = mode

    def parse(self, value: str) -> MappingType:  # type: ignore[override]
        if not isinstance(value, str):
            raise TypeError(
                fmt_parser_err(value, self.t or "mapping", "expected JSON string or @file path")
            )

        if self.from_file and value.startswith(FROM_FILE_PREFIX):
            filepath = value[len(FROM_FILE_PREFIX) :]
            if not Path(filepath).is_file():
                raise FileNotFoundError(
                    fmt_parser_err(value, self.t or "mapping", "file not found")
                )

            mapping = self.read_from_file(filepath)
        else:
            parsed = json.loads(value)
            if not isinstance(parsed, Mapping):
                raise TypeError(fmt_parser_err(value, self.t or "mapping", "expected JSON object"))

            mapping = parsed

        if self.t is not None:
            if self.mode == "cast":
                return self.t(mapping)  # type: ignore[return-value]
            if self.mode == "unpack":
                return self.t(**mapping)  # type: ignore[return-value]

            raise ValueError(f"Invalid mode: {self.mode}")

        return mapping  # type: ignore[return-value]

    def read_from_file(self, value: str) -> Mapping[str, ParseInput]:
        data = load_data_from_file(value)
        if isinstance(data, Mapping):
            return data

        raise TypeError(fmt_parser_err(value, self.t or "mapping", "expected mapping in file"))


class DatetimeParser(ParserBase[datetime.datetime]):
    def parse(self, value: str) -> datetime.datetime:
        from stdl.dt import parse_datetime_str

        try:
            return parse_datetime_str(value)
        except Exception as e:
            raise ValueError(
                fmt_parser_err(value, datetime.datetime, "use common date formats like YYYY-MM-DD")
            ) from e


class DateParser(ParserBase[datetime.date]):
    def parse(self, value: str) -> datetime.date:
        from stdl.dt import parse_datetime_str

        try:
            return parse_datetime_str(value).date()
        except Exception as e:
            raise ValueError(
                fmt_parser_err(value, datetime.date, "use common date formats like YYYY-MM-DD")
            ) from e


class TimeParser(ParserBase[datetime.time]):
    def parse(self, value: str) -> datetime.time:
        from stdl.dt import parse_datetime_str

        try:
            return parse_datetime_str(value).time()
        except Exception as e:
            raise ValueError(
                fmt_parser_err(value, datetime.time, "use common time formats like HH:MM:SS")
            ) from e


class TimedeltaParser(ParserBase[datetime.timedelta]):
    def parse(self, value: str | int | float) -> datetime.timedelta:
        if isinstance(value, (int, float)):
            return datetime.timedelta(seconds=value)

        from stdl.dt import hms_to_seconds

        try:
            seconds = hms_to_seconds(value)
        except Exception as e:
            raise ValueError(
                fmt_parser_err(value, datetime.timedelta, "use formats like HH:MM:SS or seconds")
            ) from e

        if seconds is None:
            raise ValueError(
                fmt_parser_err(value, datetime.timedelta, "use formats like HH:MM:SS or seconds")
            )

        return datetime.timedelta(seconds=seconds)


class ArrayParser(ParserBase[array.array]):  # type: ignore[type-arg]
    """
    Parse comma-separated values into an array.array.

    Type code priority:
    1. Explicit type_code parameter
    2. Infer from type annotation (int → 'l', float → 'd', ctypes → matching code)
    3. Infer from input values (contains '.' → 'd', else 'l')
    """

    TYPE_CODE_MAP: ClassVar[dict[type, str]] = {
        int: "l",  # signed long
        float: "d",  # double
    }

    _CTYPES_MAP: ClassVar[dict[type, str] | None] = None

    @classmethod
    def get_type_code(cls, t: type | None) -> str | None:
        """Get type code from a type, checking both basic types and ctypes."""
        if t is None:
            return None
        if t in cls.TYPE_CODE_MAP:
            return cls.TYPE_CODE_MAP[t]

        return cls._get_ctypes_map().get(t)

    def __init__(
        self,
        type_code: str | None = None,
        sep: str = ITER_SEP,
    ) -> None:
        self.type_code = type_code
        self.sep = sep

    def parse(self, value: str | array.array) -> array.array:  # type: ignore[type-arg]
        if isinstance(value, array.array):
            return value

        parts = [p.strip() for p in value.split(self.sep)]

        code = self.type_code
        if code is None:
            code = self._infer_type_code(parts)

        try:
            parsed = [float(p) for p in parts] if code in ("f", "d") else [int(p) for p in parts]
            return array.array(code, parsed)
        except ValueError as e:
            raise ValueError(
                fmt_parser_err(value, array.array, f"invalid value for type code '{code}'")
            ) from e

    @classmethod
    def _get_ctypes_map(cls) -> dict[type, str]:
        if cls._CTYPES_MAP is None:
            import ctypes

            cls._CTYPES_MAP = {
                ctypes.c_byte: "b",  # signed char
                ctypes.c_ubyte: "B",  # unsigned char
                ctypes.c_short: "h",  # signed short
                ctypes.c_ushort: "H",  # unsigned short
                ctypes.c_int: "i",  # signed int
                ctypes.c_uint: "I",  # unsigned int
                ctypes.c_long: "l",  # signed long
                ctypes.c_ulong: "L",  # unsigned long
                ctypes.c_longlong: "q",  # signed long long
                ctypes.c_ulonglong: "Q",  # unsigned long long
                ctypes.c_float: "f",  # float
                ctypes.c_double: "d",  # double
                ctypes.c_wchar: "w",  # unicode character
            }

        return cls._CTYPES_MAP

    def _infer_type_code(self, parts: list[str]) -> str:
        """Infer type code from input values."""
        for p in parts:
            if "." in p:
                return "d"

        return "l"


class SliceParser(ParserBase[slice]):
    def __init__(self, sep: str = SLICE_SEP) -> None:
        self.sep = sep

    def parse(self, value: str | slice) -> slice:
        if isinstance(value, slice):
            return value
        if not isinstance(value, str):
            raise TypeError(fmt_parser_err(value, slice, "expected string or slice"))

        nums = self._get_nums(value)
        if len(nums) not in (1, 2, 3):
            raise ValueError(
                fmt_parser_err(
                    value,
                    slice,
                    f"use 'start{self.sep}stop[{self.sep}step]' with 1-3 parts",
                )
            )

        return slice(*nums)

    def _get_nums(self, value: str) -> list[int | None]:
        return [int(i) if i else None for i in value.split(self.sep)]


class RangeParser(ParserBase[range]):
    def __init__(self, sep: str = SLICE_SEP) -> None:
        self.sep = sep

    def parse(self, value: str | range) -> range:
        if isinstance(value, range):
            return value
        if not isinstance(value, str):
            raise TypeError(fmt_parser_err(value, range, "expected string or range"))

        nums = self._get_nums(value)
        if len(nums) not in (1, 2, 3):
            raise ValueError(
                fmt_parser_err(
                    value,
                    range,
                    f"use 'start{self.sep}stop[{self.sep}step]' with 1-3 parts",
                )
            )

        return range(*nums)

    def _get_nums(self, value: str) -> list[int]:
        return [int(i) for i in value.split(self.sep) if i]


class NumberParser(ParserBase[NumericType]):
    """Base class for numeric parsers."""

    CONSTANTS: ClassVar[dict[str, int] | dict[str, float]] = {}

    def __init__(self, allow_expressions: bool = True) -> None:
        self.allow_expressions = allow_expressions

    def parse(self, value: str) -> NumericType:
        """Parse a string into a numeric value. To be implemented by subclasses."""
        raise NotImplementedError

    def _basic_parse(self, value: str) -> NumericType | None:
        value = self.clean(value)

        if isinstance(value, str) and value in self.CONSTANTS:
            return self.CONSTANTS[value]  # type: ignore[return-value]

        try:
            return self._convert_value(value)
        except ValueError:
            pass

        return None

    def _convert_value(self, value: str) -> NumericType:
        """Convert value to the appropriate numeric type. To be implemented by subclasses."""
        raise NotImplementedError

    def _eval_node(self, node: ast.expr) -> NumericType:
        """Safely evaluate an AST node with limited operations."""
        match node:
            case ast.Constant():
                return self._eval_constant_node(node)
            case ast.Name():
                if node.id in self.CONSTANTS:
                    return self.CONSTANTS[node.id]  # type: ignore[return-value]

                raise NameError(f"undefined name: '{node.id}'")
            case ast.BinOp():
                left = self._eval_node(node.left)
                right = self._eval_node(node.right)
                return self._eval_binop(node.op, left, right)
            case ast.UnaryOp():
                return self._eval_unary_op(node)
            case _:
                raise TypeError(f"unsupported node type: {type(node)}")

    def _eval_constant_node(self, node: ast.Constant) -> NumericType:
        value = node.value
        if isinstance(value, (int, float)):
            return self._convert_constant(value)

        if isinstance(value, str):
            if value in self.CONSTANTS:
                return self.CONSTANTS[value]  # type: ignore[return-value]

            raise TypeError(f"unsupported constant: '{value}'")

        raise TypeError(f"unsupported constant type: {type(value)}")

    def _eval_unary_op(self, node: ast.UnaryOp) -> NumericType:
        operand = self._eval_node(node.operand)
        match node.op:
            case ast.UAdd():
                return +operand  # type: ignore[return-value]
            case ast.USub():
                return -operand  # type: ignore[return-value]
            case _:
                raise TypeError(f"unsupported unary operator: {type(node.op)}")

    def _convert_constant(self, value: float | int) -> NumericType:
        """Convert a constant value. To be implemented by subclasses."""
        raise NotImplementedError

    def _eval_binop(self, op: ast.operator, left: NumericType, right: NumericType) -> NumericType:
        """Evaluate a binary operation. To be implemented by subclasses."""
        raise NotImplementedError


class IntParser(NumberParser[int]):
    CONSTANTS: ClassVar[dict[str, int]] = {}

    def parse(self, value: str) -> int:
        result = self._basic_parse(value)
        if result is not None:
            return self._convert_result(result)

        if self.allow_expressions and isinstance(value, str):
            value = value.replace("^", "**")

            try:
                result = self._eval_node(self._parse_expression(value))
            except (SyntaxError, TypeError, NameError) as err:
                raise ValueError(fmt_parser_err(value, int, "invalid expression or name")) from err
            except ZeroDivisionError as err:
                raise ZeroDivisionError(fmt_parser_err(value, int, "division by zero")) from err

            return self._convert_result(result)

        raise ValueError(fmt_parser_err(value, int, "invalid integer value"))

    def _parse_expression(self, value: str) -> ast.expr:
        node = ast.parse(value, mode="eval")
        for constant in ast.walk(node):
            if isinstance(constant, ast.Constant) and isinstance(constant.value, float):
                literal = ast.get_source_segment(value, constant)
                if literal is None:
                    raise TypeError("numeric literal has no source location")

                constant.value = int(Decimal(literal))

        return node.body

    def _basic_parse(self, value: str) -> int | None:
        """Override to reject float-like strings for union parsing."""
        value = self.clean(value)

        if isinstance(value, int):
            return value
        if isinstance(value, float):
            raise TypeError(fmt_parser_err(value, int, "looks like a float"))
        if isinstance(value, str) and value in self.CONSTANTS:
            return self.CONSTANTS[value]
        if isinstance(value, str) and "." in value:
            raise ValueError(fmt_parser_err(value, int, "looks like a float"))

        try:
            return self._convert_value(value)
        except (ValueError, TypeError):
            pass

        return None

    def _convert_value(self, value: str) -> int:
        return int(value)

    def _convert_constant(self, value: float | int) -> int:
        return int(value)

    def _convert_result(self, result: float | int) -> int:
        if isinstance(result, (int, float)):
            return int(result)

        raise TypeError("expression does not evaluate to a number")

    def _eval_binop(self, op: ast.operator, left: int, right: int) -> int:
        result: int | float
        match op:
            case ast.Add():
                result = left + right
            case ast.Sub():
                result = left - right
            case ast.Mult():
                result = left * right
            case ast.Div() | ast.FloorDiv():
                result = left // right
            case ast.Mod():
                result = left % right
            case ast.Pow():
                result = left**right
            case _:
                raise TypeError(f"unsupported binary operator: {type(op)}")

        return result  # type: ignore[return-value]


class FloatParser(NumberParser[float]):
    CONSTANTS: ClassVar[dict[str, float]] = {
        "pi": math.pi,
        "e": math.e,
        "tau": math.tau,
        "phi": (1 + math.sqrt(5)) / 2,
        "sqrt2": math.sqrt(2),
        "sqrt3": math.sqrt(3),
    }

    def parse(self, value: str) -> float:
        result = self._basic_parse(value)
        if result is not None:
            return self._convert_result(result)

        if self.allow_expressions and isinstance(value, str):
            value = value.replace("^", "**")

            try:
                node = ast.parse(value, mode="eval")
                result = self._eval_node(node.body)
            except (SyntaxError, TypeError, NameError) as err:
                raise ValueError(
                    fmt_parser_err(value, float, "invalid expression or name")
                ) from err
            except ZeroDivisionError as err:
                raise ZeroDivisionError(fmt_parser_err(value, float, "division by zero")) from err

            return self._convert_result(result)

        raise ValueError(fmt_parser_err(value, float, "invalid float value"))

    def _convert_value(self, value: str) -> float:
        return float(value)

    def _convert_constant(self, value: float | int) -> float:
        return float(value)

    def _convert_result(self, result: float | int) -> float:
        if isinstance(result, (int, float)):
            return float(result)

        raise TypeError("expression does not evaluate to a number")

    def _eval_binop(self, op: ast.operator, left: float | int, right: float | int) -> float:
        result: float | int
        match op:
            case ast.Add():
                result = left + right
            case ast.Sub():
                result = left - right
            case ast.Mult():
                result = left * right
            case ast.Div():
                result = left / right
            case ast.FloorDiv():
                result = left // right
            case ast.Mod():
                result = left % right
            case ast.Pow():
                result = left**right
            case _:
                raise TypeError(f"unsupported binary operator: {type(op)}")

        return result  # type: ignore[return-value]


class BoolParser(ParserBase[bool]):
    def __init__(
        self,
        true_synonyms: set[str] | None = None,
        false_synonyms: set[str] | None = None,
        case_sensitive: bool = False,
    ) -> None:
        self._true_synonyms = true_synonyms or {"1", "true", "yes", "y", "on"}
        self._false_synonyms = false_synonyms or {"0", "false", "no", "n", "off"}
        self._case_sensitive = case_sensitive

        if not case_sensitive:
            self._true_synonyms = {s.lower() for s in self._true_synonyms}
            self._false_synonyms = {s.lower() for s in self._false_synonyms}

    def parse(self, value: str | int | bool) -> bool:
        if isinstance(value, bool):
            return value

        if isinstance(value, int):
            return bool(value)

        if isinstance(value, str):
            key = value if self._case_sensitive else value.lower()
            if key in self._true_synonyms:
                return True

            if key in self._false_synonyms:
                return False

            valid_choices = sorted(self._true_synonyms | self._false_synonyms)

            raise ValueError(
                fmt_parser_err(
                    value,
                    bool,
                    "valid choices: " + ", ".join(repr(c) for c in valid_choices),
                )
            )

        raise TypeError(fmt_parser_err(value, bool, "expected bool, int, or str"))


class LiteralParser(ParserBase[ParseResultType]):
    def __init__(
        self,
        choices: tuple[ParseResultType, ...],
        *,
        target_t: TypeAnnotation | None = None,
    ) -> None:
        self._choices: list[ParseResultType] = list(choices)
        self._target_t = target_t

    def parse(self, value: ParseInput) -> ParseResultType:
        target = self._target_t or "Literal"
        choices = self._choices

        if not choices:
            raise ValueError(fmt_parser_err(value, target, "no valid Literal choices"))

        if value in choices:
            return value

        present_types = {type(j) for j in choices}
        for t in (int, str, bytes, bool):
            if t not in present_types:
                continue

            try:
                if t is bool:
                    parsed = value.lower() == "true" if isinstance(value, str) else bool(value)
                else:
                    parsed = t(value)

                if parsed in choices:
                    return parsed  # type: ignore[return-value]
            except (TypeError, ValueError):
                continue

        raise ValueError(fmt_parser_err(value, target, f"valid choices: {choices}"))


__all__ = [
    "ITER_SEP",
    "ArrayParser",
    "BoolParser",
    "BytesParser",
    "Cast",
    "DateParser",
    "DatetimeParser",
    "ExactNumberParser",
    "FloatParser",
    "IntParser",
    "IterableParser",
    "LiteralParser",
    "MappingParser",
    "Parser",
    "ParserBase",
    "RangeParser",
    "SliceParser",
    "TimeParser",
    "TimedeltaParser",
    "load_data_from_file",
    "load_mapping_value",
]
