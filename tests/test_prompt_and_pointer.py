"""提示词模板加载校验与 JSON Pointer 单元测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import json_pointer
from app.services.prompt_loader import PromptTemplateError, load_template

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = REPO_ROOT / "prompts" / "ops" / "copy_rewrite" / "v1.md"


def test_template_loads_and_declares_all_vars():
    tpl = load_template(TEMPLATE, "ops.copy.rewrite")
    assert tpl.feature_code == "ops.copy.rewrite"
    assert tpl.version == "v1"
    assert tpl.declared == {
        "operation",
        "operation_hint",
        "target_length_hint",
        "source_text",
        "facts_block",
    }


def test_template_render_replaces_all_vars():
    tpl = load_template(TEMPLATE, "ops.copy.rewrite")
    rendered = tpl.render(
        {
            "operation": "shorten",
            "operation_hint": "压缩篇幅",
            "target_length_hint": "不超过 300 字符",
            "source_text": "源稿正文",
            "facts_block": "- 日期：2026-03-18",
        }
    )
    assert "{{" not in rendered
    assert "shorten" in rendered
    assert "源稿正文" in rendered


def test_feature_code_mismatch_rejected():
    with pytest.raises(PromptTemplateError, match="feature_code"):
        load_template(TEMPLATE, "ops.copy.other")


def test_undeclared_variable_detected(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text(
        "---\nfeature_code: ops.copy.rewrite\nversion: v1\nvariables: [operation]\n---\n"
        "正文 {{operation}} 与未声明 {{ghost}}\n",
        encoding="utf-8",
    )
    with pytest.raises(PromptTemplateError, match="未声明变量"):
        load_template(bad, "ops.copy.rewrite")


def test_declared_but_unused_detected(tmp_path):
    bad = tmp_path / "bad2.md"
    bad.write_text(
        "---\nfeature_code: ops.copy.rewrite\nversion: v1\nvariables: [operation, unused]\n---\n"
        "正文 {{operation}}\n",
        encoding="utf-8",
    )
    with pytest.raises(PromptTemplateError, match="未使用"):
        load_template(bad, "ops.copy.rewrite")


def test_missing_front_matter(tmp_path):
    bad = tmp_path / "bad3.md"
    bad.write_text("没有 front matter 的模板\n", encoding="utf-8")
    with pytest.raises(PromptTemplateError, match="front matter"):
        load_template(bad, "ops.copy.rewrite")


def test_pointer_resolve_and_set():
    doc = {"variants": {"medium": "原文", "short": "短"}}
    assert json_pointer.resolve(doc, "/variants/medium") == "原文"
    json_pointer.set_value(doc, "/variants/medium", "改写后")
    assert doc["variants"]["medium"] == "改写后"
    assert doc["variants"]["short"] == "短"


def test_pointer_errors():
    doc = {"variants": {"medium": "原文"}}
    with pytest.raises(json_pointer.PointerError):
        json_pointer.resolve(doc, "variants/medium")  # 缺少前导 /
    with pytest.raises(json_pointer.PointerError):
        json_pointer.resolve(doc, "/variants/missing")
    with pytest.raises(json_pointer.PointerError):
        json_pointer.set_value(doc, "/variants/new_field", "x")


def test_pointer_escape():
    doc = {"a/b": {"c~d": "值"}}
    assert json_pointer.resolve(doc, "/a~1b/c~0d") == "值"
