import dataclasses
import sys
import types
import typing
from typing import Any, TypeAlias

ParseInput: TypeAlias = Any
ParsedValue: TypeAlias = Any
TypeAnnotation: TypeAlias = Any

_NO_DEFAULT = object()
_TYPED_DICT_KEY_QUALIFIERS: tuple[Any, ...] = (typing.Required, typing.NotRequired)
if sys.version_info >= (3, 13):
    _TYPED_DICT_KEY_QUALIFIERS += (typing.ReadOnly,)
_TYPE_ALIAS_TYPES: tuple[type[Any], ...]
if sys.version_info >= (3, 12):
    from typing import TypeAliasType

    _TYPE_ALIAS_TYPES = (TypeAliasType,)
else:
    _TYPE_ALIAS_TYPES = ()


def _type_display(t: TypeAnnotation) -> str:
    try:
        name = t.__name__
    except AttributeError:
        return str(t)

    return name if isinstance(name, str) else str(name)


def fmt_parser_err(value: ParseInput, target: TypeAnnotation, hint: str | None = None) -> str:
    msg = f"could not parse {value!r} as {_type_display(target)}."
    if hint:
        msg += f" {hint}"

    return msg


def is_type_alias(t: TypeAnnotation) -> bool:
    return isinstance(t, _TYPE_ALIAS_TYPES)


def _param_default(param: TypeAnnotation) -> TypeAnnotation:
    has_default = getattr(param, "has_default", None)  # type parameter defaults need 3.13
    if has_default is None or not has_default():
        return _NO_DEFAULT

    return param.__default__


def unpacked_tuple_args(t: TypeAnnotation) -> tuple[Any, ...] | None:
    """Return the type arguments of an unpacked tuple (`*tuple[...]` or `Unpack[tuple[...]]`)."""
    if typing.get_origin(t) is typing.Unpack:
        t = typing.get_args(t)[0]
    elif not getattr(t, "__unpacked__", False):
        return None
    if typing.get_origin(t) is not tuple:
        return None

    return typing.get_args(t)


def _substitute(t: TypeAnnotation, bound: dict[Any, Any]) -> TypeAnnotation:
    if isinstance(t, typing.TypeVar):
        return bound[t]

    free_params: tuple[Any, ...] = getattr(t, "__parameters__", ())
    if not free_params:
        return t

    args: list[Any] = []
    for param in free_params:
        if isinstance(param, typing.TypeVarTuple):
            args.extend(bound[param])
        else:
            args.append(bound[param])

    return t[tuple(args)]


def _variadic_default(param: TypeAnnotation, bound: dict[Any, Any]) -> tuple[Any, ...]:
    default = _param_default(param)
    items = unpacked_tuple_args(default)
    if items is None:
        raise TypeError(f"unsupported default for {param}: {default}")

    items = tuple(item if item is Ellipsis else _substitute(item, bound) for item in items)
    if items[-1:] == (Ellipsis,):
        variable = types.GenericAlias(tuple, items)
        return (typing.Unpack[variable],)  # pyrefly: ignore[not-a-type]

    return items


def _bind_type_params(
    alias: TypeAnnotation,
    params: tuple[Any, ...],
    args: tuple[Any, ...],
) -> dict[Any, Any]:
    variadic = [i for i, param in enumerate(params) if isinstance(param, typing.TypeVarTuple)]
    if variadic:
        index = variadic[0]
        trailing = len(params) - index - 1
        if len(args) < len(params) - 1:
            raise TypeError(f"{alias} expects at least {len(params) - 1} type arguments")

        split = len(args) - trailing
        bound = {
            **dict(zip(params[:index], args[:index], strict=True)),
            **dict(zip(params[index + 1 :], args[split:], strict=True)),
        }
        if split == index and _param_default(params[index]) is not _NO_DEFAULT:
            bound[params[index]] = _variadic_default(params[index], bound)
        else:
            bound[params[index]] = args[index:split]

        return bound

    if len(args) > len(params):
        raise TypeError(f"{alias} expects {len(params)} type arguments, got {len(args)}")

    bound = dict(zip(params, args, strict=False))
    for param in params[len(args) :]:
        default = _param_default(param)
        if default is _NO_DEFAULT:
            raise TypeError(f"{alias} expects {len(params)} type arguments, got {len(args)}")

        bound[param] = _substitute(default, bound)

    return bound


def _substitute_generic_type_alias(alias: TypeAnnotation, args: tuple[Any, ...]) -> TypeAnnotation:
    return _substitute(alias.__value__, _bind_type_params(alias, alias.__type_params__, args))


def unwrap_type_once(t: TypeAnnotation) -> TypeAnnotation:
    """
    Remove one wrapper layer from a type annotation.

    Unwraps `Annotated[T, ...]`, `type` aliases (including subscripted generic aliases),
    `dataclasses.InitVar[T]` and `TypedDict` key qualifiers such as `NotRequired[T]`. Returns `t`
    itself when there is nothing to unwrap.
    """
    if is_type_alias(t):
        return t.__value__
    if isinstance(t, dataclasses.InitVar):
        return t.type

    origin: Any = typing.get_origin(t)
    if origin is typing.Annotated or origin in _TYPED_DICT_KEY_QUALIFIERS:
        return typing.get_args(t)[0]
    if is_type_alias(origin):
        return _substitute_generic_type_alias(origin, typing.get_args(t))

    return t


def unwrap_type(t: TypeAnnotation) -> TypeAnnotation:
    while (unwrapped := unwrap_type_once(t)) is not t:
        t = unwrapped

    return t
