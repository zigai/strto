import array
import ast
import datetime
import json
import math
import re
import shlex
import sys
import warnings
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar, Generic, Literal, Protocol, TypeAlias, TypeVar, overload

from objinspect.typing import is_mapping_type, type_args

from strto.utils import ParseInput, TypeAnnotation, fmt_parser_err, unwrap_type

ParseResultType = TypeVar("ParseResultType")
ParseResultType_co = TypeVar("ParseResultType_co", covariant=True)
IterableType = TypeVar("IterableType", bound="Iterable")
MappingType = TypeVar("MappingType", bound="Mapping")
NumericType = TypeVar("NumericType", int, float)
BytesType = TypeVar("BytesType", bytes, bytearray)
ExactNumberType = TypeVar("ExactNumberType", Decimal, Fraction)
KVMapping: TypeAlias = dict[str, "str | KVMapping"]

ITER_SEP = ","
SLICE_SEP = ":"
FROM_FILE_PREFIX = "@"
_KV_WHITESPACE = " \t\r\n"
_BRACKET_DEPTH = {"[": 1, "{": 1, "]": -1, "}": -1}


def _starts_kv_json_value(buf: list[str], ch: str) -> bool:
    return ch in "[{" and bool(buf) and buf[-1] == "=" and buf.index("=") == len(buf) - 1


def _split_unquoted(text: str, separators: str, *, group_json_values: bool = False) -> list[str]:
    """
    Split `text` on separator characters that are outside shell quotes and not escaped.

    With `group_json_values`, a `key=` value that starts with `[` or `{` is not split until its
    brackets are closed, so JSON text may contain whitespace.
    """
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escape = False
    depth = 0
    for ch in text:
        if escape:
            escape = False
        elif ch == "\\" and quote != "'":
            escape = True
        elif quote is not None:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif depth or (group_json_values and _starts_kv_json_value(buf, ch)):
            depth += _BRACKET_DEPTH.get(ch, 0)
        elif ch in separators:
            parts.append("".join(buf))
            buf = []
            continue

        buf.append(ch)

    parts.append("".join(buf))

    return parts


def _split_kv_chunks(value: str) -> list[str]:
    return [chunk.strip() for chunk in _split_unquoted(value, ";") if chunk.strip()]


def _split_kv_tokens(chunk: str) -> list[str]:
    """Split on unquoted whitespace like `shlex.split`, but keep each token's quoting intact."""
    tokens = _split_unquoted(chunk, _KV_WHITESPACE, group_json_values=True)
    return [token for token in tokens if token]


def _set_nested_value(target: KVMapping, key: str, value: str, token: str) -> None:
    parts = key.split(".")
    if not all(parts):
        raise ValueError(fmt_parser_err(token, "mapping", "expected non-empty key segments"))

    current = target
    for depth, part in enumerate(parts[:-1], start=1):
        existing = current.setdefault(part, {})
        if not isinstance(existing, dict):
            path = ".".join(parts[:depth])
            raise ValueError(  # noqa: TRY004
                fmt_parser_err(token, "mapping", f"key {path!r} already has a value")
            )

        current = existing

    if isinstance(current.get(parts[-1]), dict):
        raise ValueError(  # noqa: TRY004
            fmt_parser_err(token, "mapping", f"key {key!r} already has nested keys")
        )

    current[parts[-1]] = value


def parse_kv_mapping(value: str) -> KVMapping:
    """
    Parse `key=value` text into a nested mapping of strings.

    Tokens follow shell quoting rules and can be separated by whitespace or `;`. Dotted keys
    create nested mappings. An unquoted value that starts with `{` or `[` must be valid JSON
    and is kept verbatim, so the target type decides how to decode it.
    """
    mapping: KVMapping = {}
    for chunk in _split_kv_chunks(value):
        for raw_token in _split_kv_tokens(chunk):
            token = "".join(shlex.split(raw_token))
            if "=" not in token:
                raise ValueError(fmt_parser_err(token, "mapping", "expected key=value"))

            key, text = token.split("=", 1)
            if not key:
                raise ValueError(fmt_parser_err(token, "mapping", "expected non-empty key"))

            raw_key, _, raw_text = raw_token.partition("=")
            if raw_key == key and raw_text.startswith(("{", "[")):
                try:
                    json.loads(raw_text)
                except ValueError as e:
                    raise ValueError(
                        fmt_parser_err(raw_text, "mapping", f"invalid JSON value for key {key!r}")
                    ) from e

                text = raw_text

            _set_nested_value(mapping, key, text, token)

    return mapping


def _load_json(text: str, target: TypeAnnotation) -> ParseInput:
    item_types = type_args(target)
    if is_mapping_type(target):
        item_types = item_types[1:]  # JSON object keys are always strings.

    # Keep the original digits until the exact number parser converts each value.
    if item_types and all(unwrap_type(t) in (Decimal, Fraction, Ellipsis) for t in item_types):
        return json.loads(text, parse_float=str)

    return json.loads(text)


def load_data_from_file(path: str, target: TypeAnnotation = None) -> ParseInput:
    """Load YAML or JSON, keeping JSON decimals as text for exact numeric collections."""
    from stdl.fs import yaml_load

    if path.endswith((".yaml", ".yml")):
        return yaml_load(path)

    return _load_json(Path(path).read_text(encoding="utf-8"), target)


def _decode_text(value: bytes | bytearray | memoryview, target: TypeAnnotation) -> str:
    try:
        return bytes(value).decode()
    except UnicodeDecodeError as e:
        raise ValueError(fmt_parser_err(value, target, "expected UTF-8 text")) from e


def _existing_file_path(text: str, value: ParseInput, target: TypeAnnotation) -> str:
    path = text[len(FROM_FILE_PREFIX) :]
    if not Path(path).is_file():
        raise FileNotFoundError(fmt_parser_err(value, target, "file not found"))

    return path


def _load_json_array(text: str, target: TypeAnnotation) -> list[ParseInput] | None:
    if not text.startswith("["):
        return None

    try:
        loaded = _load_json(text, target)
    except ValueError:
        return None

    return loaded if isinstance(loaded, list) else None


def _split_items(text: str, sep: str) -> list[ParseInput]:
    if not text:
        return []

    return [item.strip() for item in text.split(sep)]


def _read_iterable_file(
    path: str,
    value: ParseInput,
    target: TypeAnnotation,
    sep: str,
) -> list[ParseInput]:
    if path.endswith((".json", ".yaml", ".yml")):
        data = load_data_from_file(path, target)
        if not isinstance(data, list):
            raise TypeError(fmt_parser_err(value, target, "expected list in file"))

        return data

    text = Path(path).read_text(encoding="utf-8").strip()
    loaded = _load_json_array(text, target)
    if loaded is not None:
        return loaded

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) == 1:
        return _split_items(lines[0], sep)

    return lines


def load_iterable_items(
    value: ParseInput,
    target: TypeAnnotation = "iterable",
    *,
    sep: str = ITER_SEP,
    from_file: bool = False,
) -> list[ParseInput]:
    """
    Load the items of an iterable value.

    Text is decoded as a JSON array when it is one, otherwise split on `sep`. With `from_file`,
    `@path` reads a JSON or YAML list, or a text file with one item per line. `bytes` are decoded
    as UTF-8 text, and other non-mapping iterables are taken item by item.
    """
    if isinstance(value, (bytes, bytearray)):
        value = _decode_text(value, target)

    if isinstance(value, str):
        text = value.strip()
        if from_file and text.startswith(FROM_FILE_PREFIX):
            path = _existing_file_path(text, value, target)
            return _read_iterable_file(path, value, target, sep)

        loaded = _load_json_array(text, target)
        if loaded is not None:
            return loaded

        return _split_items(text, sep)

    if isinstance(value, Mapping) or not isinstance(value, Iterable):
        raise TypeError(fmt_parser_err(value, target, "expected string or iterable"))

    return list(value)


def load_mapping_value(
    value: ParseInput,
    target: TypeAnnotation = "mapping",
    *,
    from_file: bool = False,
) -> Mapping[ParseInput, ParseInput]:
    """
    Load a mapping value.

    Text is decoded as a JSON object, or parsed as `key=value` pairs when it is not JSON. With
    `from_file`, `@path` reads a JSON or YAML mapping.
    """
    if isinstance(value, Mapping):
        return value

    if isinstance(value, (bytes, bytearray)):
        value = _decode_text(value, target)

    if not isinstance(value, str):
        raise TypeError(fmt_parser_err(value, target, "expected string or mapping"))

    text = value.strip()
    if from_file and text.startswith(FROM_FILE_PREFIX):
        data = load_data_from_file(_existing_file_path(text, value, target), target)
        if not isinstance(data, Mapping):
            raise TypeError(fmt_parser_err(value, target, "expected mapping in file"))

        return data

    try:
        parsed = _load_json(text, target)
    except ValueError as e:
        if text.startswith("{"):
            raise ValueError(fmt_parser_err(value, target, "invalid JSON object")) from e

        return parse_kv_mapping(text)

    if not isinstance(parsed, Mapping):
        raise TypeError(fmt_parser_err(value, target, "expected JSON object"))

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
        if self.t is str and isinstance(value, (bytes, bytearray, memoryview)):
            decoded: Any = _decode_text(value, self.t)
            return decoded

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

    def parse(self, value: ParseInput) -> IterableType:
        parts = load_iterable_items(
            value,
            self.t or "iterable",
            sep=self.sep,
            from_file=self.from_file,
        )
        if self.t is not None:
            return self.t(parts)  # type: ignore[return-value]

        return parts  # type: ignore[return-value]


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

    def parse(self, value: ParseInput) -> MappingType:
        mapping = load_mapping_value(value, self.t or "mapping", from_file=self.from_file)
        if self.t is not None:
            if self.mode == "cast":
                return self.t(mapping)  # type: ignore[return-value]
            if self.mode == "unpack":
                return self.t(**mapping)  # type: ignore[return-value]

            raise ValueError(f"Invalid mode: {self.mode}")

        return mapping  # type: ignore[return-value]


_DATE_FIELDS = ("year", "month", "day")
_TIME_FIELDS = ("hour", "minute", "second", "microsecond")
_DATE_HINT = "use common date formats like YYYY-MM-DD"
_TIME_HINT = "use common time formats like HH:MM:SS"
_TIMEDELTA_HINT = "use formats like HH:MM:SS or seconds"
# Two defaults that differ in every field reveal which fields the input left out. Their days
# are a week or more apart, so a weekday in the input cannot move both onto the same day. They
# stay naive so that input without an offset parses to a naive value.
_DATETIME_DEFAULTS = (
    datetime.datetime(1904, 1, 1),  # noqa: DTZ001
    datetime.datetime(1908, 2, 15, 1, 1, 1, 1),  # noqa: DTZ001
)
_NAMED_TIMEZONES: dict[str, int] = {
    "UT": 0,
    "UTC": 0,
    "GMT": 0,
    "Z": 0,
    "WET": 0,
    "WEST": 3600,
    "BST": 3600,
    "CET": 3600,
    "CEST": 7200,
    "EET": 7200,
    "EEST": 10800,
    "MSK": 10800,
    "WAT": 3600,
    "CAT": 7200,
    "SAST": 7200,
    "EAT": 10800,
    "IDT": 10800,
    "IRST": 12600,
    "GST": 14400,
    "PKT": 18000,
    "IST": 19800,
    "ICT": 25200,
    "WIB": 25200,
    "SGT": 28800,
    "HKT": 28800,
    "WITA": 28800,
    "AWST": 28800,
    "JST": 32400,
    "KST": 32400,
    "WIT": 32400,
    "ACST": 34200,
    "ACDT": 37800,
    "AEST": 36000,
    "AEDT": 39600,
    "NZST": 43200,
    "NZDT": 46800,
    "SST": -39600,
    "HST": -36000,
    "HDT": -32400,
    "AKST": -32400,
    "AKDT": -28800,
    "PST": -28800,
    "PDT": -25200,
    "MST": -25200,
    "MDT": -21600,
    "CST": -21600,
    "CDT": -18000,
    "EST": -18000,
    "EDT": -14400,
    "AST": -14400,
    "ADT": -10800,
    "NST": -12600,
    "NDT": -9000,
    "ART": -10800,
    "BRT": -10800,
    "BRST": -7200,
}
_ISO_DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P"
    r"(?=\d|T\d)"
    r"(?:(?P<years>\d+(?:\.\d+)?)Y)?"
    r"(?:(?P<months>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<weeks>\d+(?:\.\d+)?)W)?"
    r"(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?=\d)"
    r"(?:(?P<hours>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)S)?"
    r")?$"
)


def _resolve_tzinfo(tzname: str | None, tzoffset: int | None) -> datetime.tzinfo | None:
    if tzoffset is not None:
        if tzoffset == 0 and tzname in (None, "UTC", "Z"):
            return datetime.UTC

        delta = datetime.timedelta(seconds=tzoffset)

        return datetime.timezone(delta) if tzname is None else datetime.timezone(delta, tzname)

    if tzname is None:
        return None
    if tzname in _NAMED_TIMEZONES:
        return datetime.timezone(datetime.timedelta(seconds=_NAMED_TIMEZONES[tzname]), tzname)

    raise ValueError(f"unknown timezone: {tzname!r}")


def _parse_datetime_fields(
    value: ParseInput,
    target: type,
    hint: str,
) -> tuple[datetime.datetime, set[str]]:
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"datetime\.datetime\.utcfromtimestamp\(\) is deprecated.*",
            category=DeprecationWarning,
            module=r"dateutil\.tz\.tz",
        )
        from dateutil.parser import parse

    if not isinstance(value, str):
        raise TypeError(fmt_parser_err(value, target, hint))

    try:
        first, second = (
            parse(value, default=default, tzinfos=_resolve_tzinfo) for default in _DATETIME_DEFAULTS
        )
    except (ValueError, OverflowError) as e:
        raise ValueError(fmt_parser_err(value, target, hint)) from e

    supplied = {
        field
        for field in (*_DATE_FIELDS, *_TIME_FIELDS)
        if getattr(first, field) == getattr(second, field)
    }

    return first, supplied


def _require_date_fields(
    supplied: set[str],
    value: ParseInput,
    target: type,
) -> None:
    missing = [field for field in _DATE_FIELDS if field not in supplied]
    if missing:
        raise ValueError(fmt_parser_err(value, target, f"missing {', '.join(missing)}"))


class DatetimeParser(ParserBase[datetime.datetime]):
    """Parse a date with an optional time. Missing time fields are zero."""

    def parse(self, value: ParseInput) -> datetime.datetime:
        if isinstance(value, datetime.datetime):
            return value

        parsed, supplied = _parse_datetime_fields(value, datetime.datetime, _DATE_HINT)
        _require_date_fields(supplied, value, datetime.datetime)

        return parsed


class DateParser(ParserBase[datetime.date]):
    """Parse a date that names its year, month and day."""

    def parse(self, value: ParseInput) -> datetime.date:
        if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
            return value

        parsed, supplied = _parse_datetime_fields(value, datetime.date, _DATE_HINT)
        _require_date_fields(supplied, value, datetime.date)

        return parsed.date()


class TimeParser(ParserBase[datetime.time]):
    """Parse a time of day, keeping its UTC offset. Input that names a date is rejected."""

    def parse(self, value: ParseInput) -> datetime.time:
        if isinstance(value, datetime.time):
            return value

        parsed, supplied = _parse_datetime_fields(value, datetime.time, _TIME_HINT)
        if "hour" not in supplied or not supplied.isdisjoint(_DATE_FIELDS):
            raise ValueError(fmt_parser_err(value, datetime.time, _TIME_HINT))

        return parsed.timetz()


def _parse_iso_duration(value: str) -> datetime.timedelta | None:
    match = _ISO_DURATION_RE.match(value)
    if match is None:
        return None

    groups = match.groupdict()
    days = (
        float(groups["years"] or 0) * 365
        + float(groups["months"] or 0) * 30
        + float(groups["days"] or 0)
    )
    delta = datetime.timedelta(
        weeks=float(groups["weeks"] or 0),
        days=days,
        hours=float(groups["hours"] or 0),
        minutes=float(groups["minutes"] or 0),
        seconds=float(groups["seconds"] or 0),
    )
    return -delta if groups["sign"] == "-" else delta


class TimedeltaParser(ParserBase[datetime.timedelta]):
    def parse(self, value: ParseInput) -> datetime.timedelta:
        if isinstance(value, datetime.timedelta):
            return value
        if isinstance(value, (int, float)):
            return self._build_timedelta(value, value)
        if not isinstance(value, str):
            raise TypeError(fmt_parser_err(value, datetime.timedelta, _TIMEDELTA_HINT))

        try:
            iso_delta = _parse_iso_duration(value)
        except (ValueError, OverflowError) as e:
            raise ValueError(fmt_parser_err(value, datetime.timedelta, _TIMEDELTA_HINT)) from e

        if iso_delta is not None:
            return iso_delta

        from stdl.dt import hms_to_seconds

        negative = value.startswith("-")
        text = value.removeprefix("-")
        try:
            seconds = None if text.startswith(("-", "+")) else hms_to_seconds(text)
        except (ValueError, TypeError) as e:
            raise ValueError(fmt_parser_err(value, datetime.timedelta, _TIMEDELTA_HINT)) from e

        if seconds is None:
            raise ValueError(fmt_parser_err(value, datetime.timedelta, _TIMEDELTA_HINT))

        return self._build_timedelta(-seconds if negative else seconds, value)

    def _build_timedelta(self, seconds: float, original: ParseInput) -> datetime.timedelta:
        try:
            return datetime.timedelta(seconds=seconds)
        except (ValueError, OverflowError) as e:
            raise ValueError(fmt_parser_err(original, datetime.timedelta, _TIMEDELTA_HINT)) from e


_FLOAT_TYPE_CODES = ("f", "d")
_CHAR_TYPE_CODES = ("u", "w")
_WCHAR_TYPE_CODE = "w" if sys.version_info >= (3, 13) else "u"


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

    def parse(self, value: ParseInput) -> array.array:  # type: ignore[type-arg]
        if isinstance(value, array.array):
            return value

        parts = load_iterable_items(value, array.array, sep=self.sep)
        code = self.type_code
        if code is None:
            code = self._infer_type_code(parts)

        try:
            return array.array(code, [self._convert_item(item, code) for item in parts])
        except (ValueError, TypeError, OverflowError) as e:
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
                ctypes.c_wchar: _WCHAR_TYPE_CODE,  # unicode character
            }

        return cls._CTYPES_MAP

    def _infer_type_code(self, parts: list[ParseInput]) -> str:
        for item in parts:
            if isinstance(item, float) or (isinstance(item, str) and "." in item):
                return "d"
            if isinstance(item, (Decimal, Fraction)) and item != int(item):
                return "d"

        return "l"

    def _convert_item(self, item: ParseInput, code: str) -> str | float | int:
        if code in _CHAR_TYPE_CODES:
            if not isinstance(item, str):
                raise TypeError(f"expected a character, got {item!r}")

            return item

        if code in _FLOAT_TYPE_CODES:
            return float(item)
        if isinstance(item, float) or (isinstance(item, (Decimal, Fraction)) and item != int(item)):
            raise TypeError(f"expected an integer, got {item!r}")

        return int(item)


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

        parts = [part.strip() for part in value.split(self.sep)]
        if len(parts) not in (1, 2, 3):
            raise ValueError(
                fmt_parser_err(
                    value,
                    range,
                    f"use 'start{self.sep}stop[{self.sep}step]' with 1-3 parts",
                )
            )

        try:
            nums = [int(part) if part else None for part in parts]
        except ValueError as e:
            raise ValueError(fmt_parser_err(value, range, "expected integers")) from e

        start, stop, step = self._get_bounds(nums)
        if stop is None:
            raise ValueError(fmt_parser_err(value, range, "a stop value is required"))
        if step == 0:
            raise ValueError(fmt_parser_err(value, range, "step must not be zero"))

        return range(0 if start is None else start, stop, 1 if step is None else step)

    def _get_bounds(self, nums: list[int | None]) -> tuple[int | None, int | None, int | None]:
        if len(nums) == 1:
            return None, nums[0], None
        if len(nums) == 2:
            start, stop = nums
            # "5:" is read like "5", as a stop value.
            return (None, start, None) if stop is None else (start, stop, None)

        start, stop, step = nums

        return start, stop, step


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

    def _eval_expression(self, value: str, target: type) -> int | float:
        try:
            result = self._eval_node(self._parse_expression(value))
        except (SyntaxError, TypeError, NameError) as e:
            raise ValueError(fmt_parser_err(value, target, "invalid expression or name")) from e
        except ZeroDivisionError as e:
            raise ValueError(fmt_parser_err(value, target, "division by zero")) from e
        except OverflowError as e:
            raise ValueError(fmt_parser_err(value, target, "numeric result out of range")) from e

        if isinstance(result, bool) or not isinstance(result, (int, float)):
            raise ValueError(  # noqa: TRY004
                fmt_parser_err(value, target, "expression does not evaluate to a real number")
            )

        return result

    def _parse_expression(self, value: str) -> ast.expr:
        return ast.parse(value, mode="eval").body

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
        if not isinstance(value, bool) and isinstance(value, (int, float)):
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
            result = self._eval_expression(value, int)
            if isinstance(result, float) and not float(result).is_integer():
                raise ValueError(fmt_parser_err(value, int, "expression is not a whole number"))

            return self._convert_result(result)

        raise ValueError(fmt_parser_err(value, int, "invalid integer value"))

    def _parse_expression(self, value: str) -> ast.expr:
        node = ast.parse(value, mode="eval")
        for constant in ast.walk(node):
            if isinstance(constant, ast.Constant) and isinstance(constant.value, float):
                literal = ast.get_source_segment(value, constant)
                if literal is None:
                    raise TypeError("numeric literal has no source location")

                try:
                    number = Decimal(literal)
                except InvalidOperation as e:
                    raise ValueError(
                        fmt_parser_err(value, int, "numeric result out of range")
                    ) from e

                if number != number.to_integral_value():
                    raise ValueError(
                        fmt_parser_err(value, int, f"{literal!r} is not a whole number")
                    )

                constant.value = int(number)

        return node.body

    def _basic_parse(self, value: str) -> int | None:
        """Override to reject float-like strings for union parsing."""
        value = self.clean(value)

        if isinstance(value, int):
            return value
        if isinstance(value, float):
            raise TypeError(fmt_parser_err(value, int, "looks like a float"))
        if isinstance(value, Decimal) and (
            not value.is_finite() or value != value.to_integral_value()
        ):
            raise TypeError(fmt_parser_err(value, int, "looks like a float"))
        if isinstance(value, Fraction) and value.denominator != 1:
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
        try:
            result = self._basic_parse(value)
        except OverflowError as e:
            raise ValueError(fmt_parser_err(value, float, "numeric result out of range")) from e

        if result is not None:
            return self._convert_result(result)

        if self.allow_expressions and isinstance(value, str):
            value = value.replace("^", "**")
            return self._convert_result(self._eval_expression(value, float))

        raise ValueError(fmt_parser_err(value, float, "invalid float value"))

    def _convert_value(self, value: str) -> float:
        return float(value)

    def _convert_constant(self, value: float | int) -> float:
        return float(value)

    def _convert_result(self, result: float | int) -> float:
        if isinstance(result, (int, float)):
            try:
                return float(result)
            except OverflowError as e:
                raise ValueError(
                    fmt_parser_err(result, float, "numeric result out of range")
                ) from e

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


_LITERAL_TEXT_CONVERTERS: dict[type, Callable[[str], ParseInput]] = {
    bool: lambda text: {"true": True, "false": False}.get(text.lower()),
    int: int,
    bytes: str.encode,
}


class LiteralParser(ParserBase[ParseResultType]):
    """
    Parse one of the choices of a `Literal` type.

    A value matches a choice only when it has the choice's type and value, either as given or
    after converting text: `"true"`/`"false"` for bools, integer text for ints and UTF-8 text for
    bytes. A choice matched as given wins over one matched after conversion.
    """

    CHOICE_TYPES: ClassVar[tuple[type, ...]] = (int, str, bytes, bool, type(None))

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

        for choice in choices:
            if type(value) is type(choice) and value == choice:
                return choice

        for choice in choices:
            if self._matches_converted(value, choice):
                return choice

        raise ValueError(fmt_parser_err(value, target, f"valid choices: {choices}"))

    def _matches_converted(self, value: ParseInput, choice: ParseResultType) -> bool:
        convert = _LITERAL_TEXT_CONVERTERS.get(type(choice))
        if convert is None or not isinstance(value, str):
            return False

        try:
            return convert(value) == choice
        except ValueError:
            return False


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
    "load_iterable_items",
    "load_mapping_value",
]
