"""JSON Pointer（RFC 6901）最小实现。

只支持本单需要的能力：解析、读取、写入字符串叶子节点。
不引入第三方依赖，避免为一个小工具加供应链风险。
"""

from __future__ import annotations

from typing import Any, MutableMapping


class PointerError(ValueError):
    """JSON Pointer 语法错误或路径不存在。"""


def parse(pointer: str) -> list[str]:
    """把 `/variants/medium` 解析为 ['variants', 'medium']。"""
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise PointerError(f"JSON Pointer 必须以 / 开头：{pointer!r}")
    parts: list[str] = []
    for token in pointer.split("/")[1:]:
        parts.append(token.replace("~1", "/").replace("~0", "~"))
    return parts


def escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def resolve(document: Any, pointer: str) -> Any:
    current = document
    for token in parse(pointer):
        if isinstance(current, dict):
            if token not in current:
                raise PointerError(f"路径不存在：{pointer!r}（缺少 {token!r}）")
            current = current[token]
        elif isinstance(current, list):
            if not token.isdigit():
                raise PointerError(f"数组下标必须是数字：{token!r}")
            index = int(token)
            if index >= len(current):
                raise PointerError(f"数组下标越界：{index} >= {len(current)}")
            current = current[index]
        else:
            raise PointerError(f"路径穿过非容器节点：{pointer!r}")
    return current


def set_value(document: MutableMapping, pointer: str, value: Any) -> None:
    """写入指针位置。要求父路径已存在，避免静默新建分支。"""
    parts = parse(pointer)
    if not parts:
        raise PointerError("不支持写入根节点，请指定 target_path")
    parent = document
    for token in parts[:-1]:
        if not isinstance(parent, dict) or token not in parent:
            raise PointerError(f"父路径不存在：{pointer!r}")
        parent = parent[token]
    if not isinstance(parent, dict):
        raise PointerError(f"父路径不是对象：{pointer!r}")
    last = parts[-1]
    if last not in parent:
        raise PointerError(f"目标字段不存在：{pointer!r}")
    parent[last] = value


def join(base: str, token: str) -> str:
    return f"{base}/{escape(token)}"
