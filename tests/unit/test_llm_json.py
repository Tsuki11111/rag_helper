"""LLM JSON 解析：围栏剥离只有一份，解析保持严格。"""
import pytest

from app.core.llm_json import (
    parse_json_object,
    parse_json_object_or_empty,
    strip_json_fence,
)


def test_strip_fence_variants():
    assert strip_json_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_json_fence('```JSON\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_json_fence('```\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_json_fence('  {"a": 1}  ') == '{"a": 1}'


def test_parse_requires_object():
    assert parse_json_object('{"a": 1}') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json_object("[1, 2]")
    with pytest.raises(ValueError):
        parse_json_object("不是 JSON")


def test_or_empty_swallows_failures():
    assert parse_json_object_or_empty('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object_or_empty("不是 JSON") == {}
    assert parse_json_object_or_empty("[1]") == {}
