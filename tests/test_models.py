from __future__ import annotations

import datetime
import pathlib
import uuid
from dataclasses import InitVar, dataclass, field
from typing import NamedTuple, NotRequired, Required, TypedDict

import pydantic
import pytest

from strto import get_parser


@dataclass
class DatabaseConfig:
    host: str = "localhost"
    port: int = 5432
    username: str | None = None
    password: str | None = None


@dataclass
class ApplicationConfig:
    debug: bool = False
    log_level: str = "INFO"
    database: DatabaseConfig | None = None
    allowed_hosts: list[str] = field(default_factory=list)


def test_dataclass_json() -> None:
    parser = get_parser()
    config = parser.parse(
        '{"host":"db","port":5433,"username":"u","password":"p"}',
        DatabaseConfig,
    )
    assert config == DatabaseConfig(host="db", port=5433, username="u", password="p")


def test_dataclass_kv() -> None:
    parser = get_parser()
    config = parser.parse("host=db port=5433 username=u password=p", DatabaseConfig)
    assert config == DatabaseConfig(host="db", port=5433, username="u", password="p")


def test_dataclass_nested_kv() -> None:
    parser = get_parser()
    config = parser.parse(
        "debug=true log_level=WARNING database.host=db database.port=5433 "
        "allowed_hosts=example.com,localhost",
        ApplicationConfig,
    )
    assert config.debug is True
    assert config.log_level == "WARNING"
    assert config.database == DatabaseConfig(host="db", port=5433)
    assert config.allowed_hosts == ["example.com", "localhost"]


def test_dataclass_list_json() -> None:
    parser = get_parser()
    result = parser.parse(
        '[{"host":"a","port":1},{"host":"b","port":2}]',
        list[DatabaseConfig],
    )
    assert result == [DatabaseConfig(host="a", port=1), DatabaseConfig(host="b", port=2)]


def test_dataclass_file(tmp_path: pathlib.Path) -> None:
    parser = get_parser()
    path = tmp_path / "db.json"
    path.write_text('{"host":"file","port":6000}')
    config = parser.parse(f"@{path}", DatabaseConfig)
    assert config == DatabaseConfig(host="file", port=6000)


def test_pydantic_v2_json() -> None:
    pydantic = pytest.importorskip("pydantic")
    if not hasattr(pydantic.BaseModel, "model_validate"):
        pytest.skip("pydantic v2 required")

    class PDatabase(pydantic.BaseModel):
        host: str = "localhost"
        port: int = 5432
        username: str | None = None
        password: str | None = None

    parser = get_parser()
    config = parser.parse('{"host":"db","port":5433}', PDatabase)
    assert config.host == "db"
    assert config.port == 5433


def test_pydantic_v2_nested_kv() -> None:
    pydantic = pytest.importorskip("pydantic")
    if not hasattr(pydantic.BaseModel, "model_validate"):
        pytest.skip("pydantic v2 required")

    class PDatabase(pydantic.BaseModel):
        host: str = "localhost"
        port: int = 5432

    class PApplication(pydantic.BaseModel):
        debug: bool = False
        database: PDatabase
        allowed_hosts: list[str] = []

    parser = get_parser()
    config = parser.parse(
        "debug=true database.host=db database.port=5433 allowed_hosts=example.com,localhost",
        PApplication,
    )
    assert config.debug is True
    assert config.database.host == "db"
    assert config.database.port == 5433
    assert config.allowed_hosts == ["example.com", "localhost"]


def test_pydantic_v2_extra_fields_ignored() -> None:
    pydantic = pytest.importorskip("pydantic")
    if not hasattr(pydantic.BaseModel, "model_validate"):
        pytest.skip("pydantic v2 required")

    class PConfig(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="ignore")
        host: str
        port: int

    parser = get_parser()
    config = parser.parse('{"host":"db","port":5432,"extra":"ignored"}', PConfig)
    assert config.host == "db"
    assert config.port == 5432


def test_dataclass_bare_list_dict_json() -> None:
    @dataclass
    class PayloadConfig:
        payload: dict
        tags: list

    parser = get_parser()
    config = parser.parse('{"payload":{"a":1},"tags":["a","b"]}', PayloadConfig)
    assert config.payload == {"a": 1}
    assert config.tags == ["a", "b"]


class PlainConfig:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port


class PlainAppConfig:
    def __init__(self, debug: bool, database: PlainConfig) -> None:
        self.debug = debug
        self.database = database


def test_plain_class_parsing_disabled_by_default() -> None:
    parser = get_parser()
    with pytest.raises(TypeError):
        parser.parse("host=localhost port=5432", PlainConfig)


def test_plain_class_parsing_enabled() -> None:
    parser = get_parser(allow_class_init=True)
    config = parser.parse(
        "debug=true database.host=db database.port=5433",
        PlainAppConfig,
    )
    assert config.debug is True
    assert isinstance(config.database, PlainConfig)
    assert config.database.host == "db"
    assert config.database.port == 5433


@dataclass
class Event:
    at: datetime.date


@dataclass
class Release:
    date: str


@dataclass
class Post:
    tags: list[str]


@dataclass
class Output:
    pattern: str


@dataclass
class Profile:
    nickname: str | None


@dataclass
class Row:
    id: uuid.UUID


@dataclass
class Job:
    name: str
    copies: InitVar[int]
    received_copies: object = field(init=False, default=None)

    def __post_init__(self, copies: int) -> None:
        self.received_copies = copies


@dataclass
class Unparsable:
    z: complex


@dataclass
class TreeNode:
    name: str
    children: list[TreeNode] = field(default_factory=list)


@dataclass
class OnlyX:
    x: int


@dataclass
class WithY:
    x: int
    y: int


@dataclass
class Placement:
    at: OnlyX | WithY


class PPoint(pydantic.BaseModel):
    x: int


class PPoint2(pydantic.BaseModel):
    x: int
    y: int


class PShape(pydantic.BaseModel):
    at: PPoint | PPoint2


class PQuery(pydantic.BaseModel):
    item_ids: list[int] = pydantic.Field(alias="itemIds")
    page: int = pydantic.Field(default=1, validation_alias=pydantic.AliasChoices("p", "page"))


class PAccount(pydantic.BaseModel):
    token: pydantic.SecretStr


class PLooseToken(pydantic.BaseModel):
    token: int | pydantic.SecretStr


class PNested(pydantic.BaseModel):
    ids: list[int] = pydantic.Field(validation_alias=pydantic.AliasPath("data", "ids"))
    tags: list[str] = pydantic.Field(
        default=[],
        validation_alias=pydantic.AliasChoices("tags", pydantic.AliasPath("meta", 0, "tags")),
    )


class PFirstChoice(pydantic.BaseModel):
    value: int = pydantic.Field(
        validation_alias=pydantic.AliasChoices("a", pydantic.AliasPath("b", 0), "c")
    )


class PFirstItem(pydantic.BaseModel):
    ids: list[int] = pydantic.Field(validation_alias=pydantic.AliasPath("data", 0))


class PSmallData(pydantic.BaseModel):
    data: PPoint


class PLargeData(pydantic.BaseModel):
    data: PPoint2


@dataclass
class SmallData:
    data: OnlyX


@dataclass
class LargeData:
    data: WithY


@dataclass
class SmallIndex:
    points: dict[str, OnlyX]


@dataclass
class LargeIndex:
    points: dict[str, WithY]


@dataclass
class SmallRoute:
    route: tuple[str, OnlyX]


@dataclass
class LargeRoute:
    route: tuple[str, WithY]


@dataclass
class SmallBatch:
    data: tuple[str, *tuple[OnlyX, ...], int]


@dataclass
class LargeBatch:
    data: tuple[str, *tuple[WithY, ...], int]


class PSmallIndex(pydantic.BaseModel):
    groups: dict[str, list[PPoint]]


class PLargeIndex(pydantic.BaseModel):
    groups: dict[str, list[PPoint2]]


Ids = pydantic.RootModel[list[int]]


class Batch:
    def __init__(self, sizes: list[int]) -> None:
        self.sizes = sizes


class Size(TypedDict):
    width: int


class Window(TypedDict):
    width: int
    height: NotRequired[int]


class SparseWindow(TypedDict, total=False):
    width: Required[int]
    height: int


class Pair(NamedTuple):  # rattle: ignore[no-named-tuple]
    left: int
    right: int = 0


class PositionalOnly:
    def __init__(self, x: int, /, y: int = 0) -> None:
        self.x = x
        self.y = y


class PositionalDefaults:
    def __init__(self, x: int = 10, y: int = 20, /) -> None:
        self.x = x
        self.y = y


class CollectsKwargs:
    def __init__(self, **kwargs: int) -> None:
        self.kwargs = kwargs


class Limit:
    def __init__(self, value: int | None) -> None:
        self.value = value


def test_dataclass_instance_values_pass_through() -> None:
    parser = get_parser()
    day = datetime.date(2024, 1, 2)
    event = Event(at=day)
    assert parser.parse({"at": day}, Event) == event
    assert parser.parse(event, Event) is event


def test_dataclass_yaml_file_with_date_value(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "release.yaml"
    path.write_text("date: 2024-01-02\n")
    assert get_parser().parse(f"@{path}", Release) == Release(date="2024-01-02")


def test_kv_json_array_value() -> None:
    assert get_parser().parse('tags=["a","b"]', Post) == Post(tags=["a", "b"])
    assert get_parser().parse('tags=["a", "b"]', Post) == Post(tags=["a", "b"])


def test_kv_str_field_keeps_bracket_text() -> None:
    parser = get_parser()
    assert parser.parse("pattern='{name}.txt'", Output) == Output(pattern="{name}.txt")
    assert parser.parse("pattern=[1,2]", Output) == Output(pattern="[1,2]")


def test_optional_str_field_from_null() -> None:
    assert get_parser().parse('{"nickname": null}', Profile) == Profile(nickname=None)


def test_dataclass_uuid_field() -> None:
    value = "12345678-1234-5678-1234-567812345678"
    assert get_parser().parse(f'{{"id": "{value}"}}', Row) == Row(id=uuid.UUID(value))


def test_dataclass_init_var_field() -> None:
    job = get_parser().parse('{"name": "x", "copies": "2"}', Job)
    assert job.name == "x"
    assert job.received_copies == 2


def test_is_supported_checks_dataclass_fields() -> None:
    parser = get_parser()
    assert parser.is_supported(Unparsable) is False
    assert parser.is_supported(TreeNode) is True
    assert parser.is_supported(Unparsable | list[Unparsable]) is False
    assert parser.is_supported(list[Unparsable] | Unparsable) is False


def test_dataclass_union_prefers_member_that_accepts_all_keys() -> None:
    parsed = get_parser().parse('{"at": {"x": 1, "y": 2}}', Placement)
    assert parsed == Placement(at=WithY(x=1, y=2))


def test_model_union_prefers_member_that_accepts_most_keys() -> None:
    parser = get_parser()
    data = {"x": 1, "y": 2, "extra": 3}
    assert parser.parse(data, OnlyX | WithY) == WithY(x=1, y=2)
    assert parser.parse(data, PPoint | PPoint2) == PPoint2(x=1, y=2)


def test_model_union_from_text_prefers_member_that_accepts_all_keys() -> None:
    parser = get_parser()
    assert parser.parse('{"x": 1, "y": 2}', OnlyX | WithY) == WithY(x=1, y=2)
    assert parser.parse("x=1 y=2", PPoint | PPoint2) == PPoint2(x=1, y=2)
    assert parser.parse('{"x": 1}', OnlyX | WithY) == OnlyX(x=1)


def test_model_union_prefers_member_that_accepts_nested_keys() -> None:
    parser = get_parser()
    data = {"data": {"x": 1, "y": 2}}
    assert parser.parse(data, PSmallData | PLargeData) == PLargeData.model_validate(data)
    assert parser.parse('{"data": {"x": 1, "y": 2}}', SmallData | LargeData) == LargeData(
        data=WithY(x=1, y=2)
    )
    assert parser.parse('{"data": {"x": 1}}', SmallData | LargeData) == SmallData(data=OnlyX(x=1))


@pytest.mark.parametrize(
    "value",
    [
        {"points": {"a": {"x": 1, "y": 2}}},
        '{"points": {"a": {"x": 1, "y": 2}}}',
        "points.a.x=1 points.a.y=2",
        'points={"a": {"x": 1, "y": 2}}',
    ],
)
def test_union_counts_model_keys_in_mapping_values(value: object) -> None:
    assert get_parser().parse(value, SmallIndex | LargeIndex) == LargeIndex(
        points={"a": WithY(1, 2)}
    )


def test_union_mapping_ties_and_failed_members_keep_first_success() -> None:
    parser = get_parser()
    assert parser.parse({"points": {}}, SmallIndex | LargeIndex) == SmallIndex({})
    points = {"a": {"x": 1, "y": "oops"}}
    assert parser.parse({"points": points}, SmallIndex | LargeIndex) == SmallIndex({"a": OnlyX(1)})
    assert points == {"a": {"x": 1, "y": "oops"}}


def test_union_counts_models_across_mapping_values_and_lists() -> None:
    data = {"groups": {"first": [], "second": [{"x": 1, "y": 2, "extra": 3}]}}
    assert get_parser().parse(data, PSmallIndex | PLargeIndex) == PLargeIndex.model_validate(data)


def test_union_counts_keys_at_each_tuple_position() -> None:
    data = {"route": ("west", {"x": 1, "y": 2})}
    assert get_parser().parse(data, SmallRoute | LargeRoute) == LargeRoute(("west", WithY(1, 2)))


def test_union_counts_keys_in_unpacked_tuple() -> None:
    parser = get_parser()
    data = {"data": ["east", {"x": 1, "y": 2}, {"x": 3, "y": 4}, 5]}
    assert parser.parse(data, SmallBatch | LargeBatch) == LargeBatch(
        ("east", WithY(1, 2), WithY(3, 4), 5)
    )
    assert parser.parse({"data": ["east", 5]}, SmallBatch | LargeBatch) == SmallBatch(("east", 5))


def test_union_counts_keys_in_inline_json_model() -> None:
    assert get_parser().parse('data={"x":1,"y":2}', SmallData | LargeData) == LargeData(WithY(1, 2))


def test_union_does_not_reinterpret_a_custom_parser_input() -> None:
    calls: list[str] = []

    def read_point(value: str) -> OnlyX:
        calls.append(value)
        return OnlyX(42)

    parser = get_parser()
    parser.add(OnlyX, read_point)
    text = '{"x":1,"y":2}'
    assert parser.parse({"points": {"a": text}}, SmallIndex | LargeIndex) == SmallIndex(
        {"a": OnlyX(42)}
    )
    assert calls == [text]


def test_union_counts_inline_json_array_models() -> None:
    data = 'groups={"a": [{"x": 1, "y": 2}]}'
    assert get_parser().parse(data, PSmallIndex | PLargeIndex) == PLargeIndex(
        groups={"a": [PPoint2(x=1, y=2)]}
    )


def test_pydantic_union_field_matches_model_validate() -> None:
    shape = get_parser().parse('{"at": {"x": 1, "y": 2}}', PShape)
    assert shape == PShape.model_validate({"at": {"x": 1, "y": 2}})


def test_pydantic_alias_keys_are_parsed() -> None:
    parser = get_parser()
    query = parser.parse("itemIds=1,2 p=3", PQuery)
    assert query.item_ids == [1, 2]
    assert query.page == 3


def test_pydantic_field_without_strto_parser_goes_to_pydantic() -> None:
    account = get_parser().parse('{"token": "s3cret"}', PAccount)
    assert account.token.get_secret_value() == "s3cret"


def test_pydantic_union_with_unparsable_member_goes_to_pydantic() -> None:
    parser = get_parser()
    assert parser.parse('{"token": "text"}', PLooseToken).token.get_secret_value() == "text"
    assert parser.parse('{"token": "5"}', PLooseToken).token == 5


def test_pydantic_alias_path_values_are_parsed() -> None:
    parsed = get_parser().parse('{"data": {"ids": "1,2"}, "meta": [{"tags": "a,b"}]}', PNested)
    assert parsed.ids == [1, 2]
    assert parsed.tags == ["a", "b"]


def test_pydantic_alias_choices_parse_only_the_first_present_choice() -> None:
    parser = get_parser()
    assert parser.parse({"a": "1", "b": ["junk"], "c": "junk"}, PFirstChoice).value == 1
    assert parser.parse({"b": ["2"], "c": "junk"}, PFirstChoice).value == 2
    assert parser.parse({"b": [], "c": "3"}, PFirstChoice).value == 3


def test_pydantic_alias_path_indexes_tuples() -> None:
    assert get_parser().parse({"data": ("1,2",)}, PFirstItem).ids == [1, 2]


def test_pydantic_root_model() -> None:
    assert get_parser().parse("[1, 2]", Ids).root == [1, 2]
    assert get_parser().parse("1,2", Ids).root == [1, 2]


def test_pydantic_instance_passes_through() -> None:
    point = PPoint(x=1)
    assert get_parser().parse(point, PPoint) is point


def test_class_init_postponed_generic_annotation() -> None:
    parser = get_parser(allow_class_init=True)
    assert parser.parse('{"sizes": ["1", "2"]}', Batch).sizes == [1, 2]


def test_class_init_typed_dict_and_named_tuple() -> None:
    parser = get_parser(allow_class_init=True)
    assert parser.parse('{"width": "3"}', Size) == {"width": 3}
    assert parser.parse('{"left": "3"}', Pair) == Pair(3)

    with pytest.raises(ValueError, match="missing required fields: left"):
        parser.parse('{"right": "3"}', Pair)


def test_class_init_positional_only_parameter() -> None:
    parser = get_parser(allow_class_init=True)
    parsed = parser.parse('{"x": "1", "y": "2"}', PositionalOnly)
    assert (parsed.x, parsed.y) == (1, 2)


def test_class_init_typed_dict_required_markers() -> None:
    parser = get_parser(allow_class_init=True)
    assert parser.parse('{"width": "3"}', Window) == {"width": 3}
    assert parser.parse('{"width": "3", "height": "4"}', Window) == {"width": 3, "height": 4}
    assert parser.parse('{"width": "3"}', SparseWindow) == {"width": 3}

    with pytest.raises(ValueError, match="missing required fields: width"):
        parser.parse('{"height": "4"}', SparseWindow)


def test_class_init_positional_only_defaults_fill_omitted_arguments() -> None:
    parser = get_parser(allow_class_init=True)
    parsed = parser.parse('{"y": "3"}', PositionalDefaults)
    assert (parsed.x, parsed.y) == (10, 3)


def test_class_init_kwargs_values_are_parsed() -> None:
    parser = get_parser(allow_class_init=True)
    assert parser.parse('{"a": "5"}', CollectsKwargs).kwargs == {"a": 5}


def test_class_init_optional_parameter_from_null() -> None:
    parser = get_parser(allow_class_init=True)
    assert parser.parse('{"value": null}', Limit).value is None
    assert parser.parse(None, int | None) is None


class PJob(pydantic.BaseModel):
    name: str
    timeout: datetime.timedelta


@pytest.mark.parametrize(
    "timeout",
    [
        datetime.timedelta(0),
        datetime.timedelta(seconds=5),
        datetime.timedelta(days=-1, seconds=3),
        datetime.timedelta(days=2, hours=3, minutes=4, seconds=5, microseconds=678900),
        datetime.timedelta(days=30),
        datetime.timedelta(days=365),
        datetime.timedelta(days=-365),
        datetime.timedelta(days=-396, hours=2, seconds=5, microseconds=123),
        datetime.timedelta.max,
    ],
)
def test_pydantic_timedelta_json_round_trip(timeout: datetime.timedelta) -> None:
    job = PJob(name="sync", timeout=timeout)
    exported = job.model_dump_json()
    assert get_parser(from_file=False).parse(exported, PJob) == job
