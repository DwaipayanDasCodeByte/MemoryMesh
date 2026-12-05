"""Compatibility helpers allowing MemoryMesh to run with full packages or bare Python stdlib."""

import os
import re
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, get_type_hints

# 1. python-dotenv fallback
try:
    from dotenv import load_dotenv as _real_load_dotenv
except ImportError:
    _real_load_dotenv = None


def load_dotenv(dotenv_path: Optional[str | Path] = None) -> bool:
    """Load .env variables via python-dotenv if installed, else simple stdlib parser."""
    if _real_load_dotenv is not None:
        if dotenv_path is not None:
            return bool(_real_load_dotenv(dotenv_path))
        loaded = bool(_real_load_dotenv())
        root_env = Path(__file__).resolve().parent.parent.parent / ".env"
        if root_env.is_file():
            loaded = bool(_real_load_dotenv(root_env)) or loaded
        return loaded

    candidates = (
        [Path(dotenv_path)]
        if dotenv_path
        else [
            Path.cwd() / ".env",
            Path(__file__).resolve().parent.parent / ".env",
            Path(__file__).resolve().parent.parent.parent / ".env",
        ]
    )
    loaded_any = False
    for env_file in candidates:
        if not env_file.is_file():
            continue
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        loaded_any = True
    return loaded_any


# 2. python-dateutil fallback
try:
    from dateutil import parser as _dateutil_parser
except ImportError:
    _dateutil_parser = None

_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_date(value: str) -> datetime:
    """Parse ISO or common natural date strings via dateutil or stdlib fallback."""
    if _dateutil_parser is not None:
        return _dateutil_parser.parse(value)

    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Empty date string")

    iso_candidate = cleaned.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_candidate)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%B %d, %Y",
        "%b %d, %Y",
        "%B %d %Y",
        "%b %d %Y",
    ):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue

    m = re.fullmatch(r"([A-Za-z]+)(?:\s+(\d{1,2}))?(?:\s+(\d{4}))?", cleaned)
    if m and m.group(1).lower() in _MONTH_MAP:
        month = _MONTH_MAP[m.group(1).lower()]
        day = int(m.group(2) or 15)
        year = int(m.group(3) or datetime.now(timezone.utc).year)
        return datetime(year, month, day)

    raise ValueError(f"Unknown string format: {value}")


# 3. Pydantic v2 fallback
try:
    from pydantic import BaseModel, Field  # type: ignore[no-redef]
except ImportError:
    class _FieldInfo:
        def __init__(
            self,
            default: Any = ...,
            default_factory: Optional[Callable[[], Any]] = None,
            ge: Optional[float] = None,
            le: Optional[float] = None,
        ) -> None:
            self.default = default
            self.default_factory = default_factory
            self.ge = ge
            self.le = le

    def Field(  # type: ignore[no-redef]
        default: Any = ...,
        *,
        default_factory: Optional[Callable[[], Any]] = None,
        ge: Optional[float] = None,
        le: Optional[float] = None,
        **_kwargs: Any,
    ) -> Any:
        return _FieldInfo(default=default, default_factory=default_factory, ge=ge, le=le)

    class BaseModel:  # type: ignore[no-redef]
        """Lightweight Pydantic-compatible BaseModel fallback for stdlib-only runtimes."""

        def __init__(self, **kwargs: Any) -> None:
            annotations: dict[str, Any] = {}
            for cls in reversed(type(self).__mro__):
                annotations.update(getattr(cls, "__annotations__", {}))

            for name in annotations:
                cls_val = getattr(type(self), name, ...)
                if name in kwargs:
                    val = kwargs[name]
                elif isinstance(cls_val, _FieldInfo):
                    if cls_val.default_factory is not None:
                        val = cls_val.default_factory()
                    elif cls_val.default is not ...:
                        val = cls_val.default
                    else:
                        raise ValueError(f"Missing required field: {name}")
                elif cls_val is not ...:
                    val = cls_val
                else:
                    raise ValueError(f"Missing required field: {name}")

                if isinstance(cls_val, _FieldInfo) and isinstance(val, (int, float)):
                    if cls_val.ge is not None and val < cls_val.ge:
                        raise ValueError(f"{name} must be >= {cls_val.ge}")
                    if cls_val.le is not None and val > cls_val.le:
                        raise ValueError(f"{name} must be <= {cls_val.le}")

                setattr(self, name, val)

        def model_dump(self) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for k, v in self.__dict__.items():
                if isinstance(v, BaseModel):
                    result[k] = v.model_dump()
                elif isinstance(v, list):
                    result[k] = [i.model_dump() if isinstance(i, BaseModel) else i for i in v]
                else:
                    result[k] = v
            return result

        def model_copy(self, *, update: Optional[dict[str, Any]] = None) -> Any:
            data = dict(self.__dict__)
            if update:
                data.update(update)
            return type(self)(**data)

        @classmethod
        def model_validate(cls, data: dict[str, Any]) -> Any:
            if isinstance(data, cls):
                return data
            hints = get_type_hints(cls)
            processed = dict(data)
            for field_name, field_type in hints.items():
                origin = getattr(field_type, "__origin__", None)
                args = getattr(field_type, "__args__", ())
                if origin is list and args and isinstance(args[0], type) and issubclass(args[0], BaseModel):
                    if field_name in processed and isinstance(processed[field_name], list):
                        processed[field_name] = [args[0].model_validate(item) for item in processed[field_name]]
            return cls(**processed)


# 4. NetworkX minimal DiGraph fallback
try:
    import networkx as nx  # type: ignore[no-redef]
except ImportError:
    class _EdgeView:
        def __init__(self, adj: dict[str, dict[str, dict[str, Any]]]) -> None:
            self._adj = adj

        def __call__(self, data: bool = False):
            edges = []
            for u, targets in self._adj.items():
                for v, attrs in targets.items():
                    edges.append((u, v, attrs) if data else (u, v))
            return edges

        def __getitem__(self, key: tuple[str, str]) -> dict[str, Any]:
            return self._adj[key[0]][key[1]]

    class _NodeView(dict):
        def __call__(self):
            return list(self.keys())

    class _FallbackDiGraph:
        def __init__(self) -> None:
            self.nodes = _NodeView()
            self._adj: dict[str, dict[str, dict[str, Any]]] = {}
            self._pred: dict[str, set[str]] = {}
            self.edges = _EdgeView(self._adj)

        def add_node(self, node: str, **attrs: Any) -> None:
            self.nodes.setdefault(node, {}).update(attrs)
            self._adj.setdefault(node, {})
            self._pred.setdefault(node, set())

        def add_edge(self, u: str, v: str, **attrs: Any) -> None:
            self.add_node(u)
            self.add_node(v)
            self._adj[u][v] = dict(attrs)
            self._pred[v].add(u)

        def has_edge(self, u: str, v: str) -> bool:
            return u in self._adj and v in self._adj[u]

        def number_of_nodes(self) -> int:
            return len(self.nodes)

        def number_of_edges(self) -> int:
            return sum(len(targets) for targets in self._adj.values())

    class _FallbackNX:
        DiGraph = _FallbackDiGraph

        @staticmethod
        def ancestors(graph: _FallbackDiGraph, target: str) -> set[str]:
            visited: set[str] = set()
            queue = deque(graph._pred.get(target, set()))
            while queue:
                curr = queue.popleft()
                if curr not in visited:
                    visited.add(curr)
                    queue.extend(graph._pred.get(curr, set()))
            return visited

    nx = _FallbackNX()  # type: ignore[assignment]
