# strto

[![tests](https://img.shields.io/github/actions/workflow/status/zigai/strto/tests.yml?branch=master&label=tests&labelColor=30363d)](https://github.com/zigai/strto/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/strto?label=PyPI&color=blue&logo=pypi&logoColor=white&labelColor=30363d)](https://pypi.org/project/strto/)
[![Python](https://img.shields.io/badge/Python-3.11+-blue?logo=python&logoColor=white&labelColor=30363d)](pyproject.toml)
[![downloads](https://img.shields.io/pypi/dm/strto?label=downloads&color=blue&labelColor=30363d)](https://pepy.tech/projects/strto)
[![downloads](https://img.shields.io/pepy/dt/strto?label=downloads&color=blue&labelColor=30363d)](https://pepy.tech/projects/strto)
[![license](https://img.shields.io/github/license/zigai/strto?label=license&labelColor=30363d)](LICENSE)

`strto` is a Python library for parsing strings into Python objects based on types and type annotations.

## Installation

#### From PyPi

```sh
pip install strto
```

#### From source

```sh
pip install git+https://github.com/zigai/strto.git
```

## Examples

```python
>>> from strto import get_parser
>>> parser = get_parser()

>>> parser.parse("5", int)
5
>>> parser.parse("1.5", int | float)
1.5
>>> parser.parse("1,2,3,4,5", list[int])
[1, 2, 3, 4, 5]
>>> parser.parse('{"a":1,"b":2,"c":3}', dict[str, int])
{'a': 1, 'b': 2, 'c': 3}

import datetime
>>> parser.parse("2022.07.19", datetime.date)
datetime.date(2022, 7, 19)

>>> parser.parse("0:5:1", range)
range(0, 5, 1)

>>> import enum
>>> class Color(enum.Enum):
...     RED = 1
...     GREEN = 2
...     BLUE = 3
>>> parser.parse("RED", Color)
Color.RED

```

### Automatic model parsing (dataclasses and pydantic v2)

`strto` can parse dataclasses and pydantic v2 models from JSON, files, or key/value strings:

```python
from dataclasses import dataclass
from strto import get_parser


@dataclass
class NetworkAddress:
    host: str
    port: int


parser = get_parser()

parser.parse('{"host":"localhost","port":5432}', NetworkAddress)
parser.parse("host=localhost port=5432", NetworkAddress)
parser.parse("@addr.yaml", NetworkAddress)
```

Nested models via dotted keys (or nested JSON):

```python
from dataclasses import dataclass


@dataclass
class NetworkAddress:
    host: str
    port: int


@dataclass
class ApplicationConfig:
    debug: bool = False
    network: NetworkAddress | None = None


parser.parse(
    "debug=true network.host=db network.port=5433",
    ApplicationConfig,
)
```

Notes:

- Key/value parsing supports dotted keys for nested objects.
- Use JSON arrays/objects for complex values (e.g., lists of objects).
- Pydantic support requires pydantic v2 to be installed.

When several models in a union can parse the same mapping, the first one that
reads every key wins. Otherwise, the parser prefers the model that ignores the
fewest keys and then the one that reads the most. This includes nested model
fields inside lists, tuples and dictionary values. For example, given
`points.home.x=1 points.home.y=2`, a model with `points: dict[str, Point2D]`
can retain both coordinates even if an earlier model only reads `x`. Ties keep
the original union order.

Optional: enable parsing for any class by inspecting `__init__` with `objinspect`:

```python
from strto import get_parser

parser = get_parser(allow_class_init=True)
```

### Custom parser for alternative string formats

If you want a non-standard string format (e.g., `host:port`), register a custom parser
to override the default model parsing for that type.

```python
from dataclasses import dataclass
from strto import ParserBase, get_parser


@dataclass
class NetworkAddress:
    host: str
    port: int


class NetworkAddressParser(ParserBase):
    def parse(self, value: str) -> NetworkAddress:
        host, port = value.rsplit(":")
        return NetworkAddress(host=host, port=int(port))


parser = get_parser()
parser.add(NetworkAddress, NetworkAddressParser())
result = parser.parse("example.com:8080", NetworkAddress)
print(result)  # NetworkAddress(host='example.com', port=8080)


# You can also use a function
def parse_network_address(value: str) -> NetworkAddress:
    host, port = value.rsplit(":")
    return NetworkAddress(host=host, port=int(port))


parser = get_parser()
parser.add(NetworkAddress, parse_network_address)
result = parser.parse("example.com:8080", NetworkAddress)
print(result)  # NetworkAddress(host='example.com', port=8080)
```

## License

[MIT License](https://github.com/zigai/strto/blob/master/LICENSE)
