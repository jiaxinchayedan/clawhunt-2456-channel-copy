"""提示词模板加载与渲染。

模板为 Markdown + YAML front matter。启动时校验：
1. feature_code 与预期一致；
2. 正文里的 {{变量}} 全部在 front matter 的 variables 中声明；
3. 声明变量与正文引用一致（声明了却没用、用了却没声明都算错）。

任何一项不满足直接抛异常，让服务启动失败，避免线上用残缺提示词跑改写。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_FRONT_MATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


class PromptTemplateError(RuntimeError):
    """模板结构或变量声明不合法。"""


@dataclass(frozen=True)
class PromptTemplate:
    feature_code: str
    version: str
    declared: frozenset[str]
    body: str
    path: Path

    def render(self, values: dict[str, str]) -> str:
        missing = self.declared - set(values)
        if missing:
            raise PromptTemplateError(f"渲染缺少变量：{sorted(missing)}")
        unknown = set(values) - self.declared
        if unknown:
            raise PromptTemplateError(f"渲染出现未声明变量：{sorted(unknown)}")
        safe = {key: _neutralize(value) for key, value in values.items()}
        return _VAR_RE.sub(lambda m: str(safe[m.group(1)]), self.body)


#: 模板里用来圈定不可信源稿的围栏标记
FENCE_BEGIN = "<<<SOURCE_BEGIN>>>"
FENCE_END = "<<<SOURCE_END>>>"


def _neutralize(value: object) -> str:
    """削弱插入值里的围栏标记，防止提前闭合源稿围栏。

    源稿是外部输入。若它自身包含 `<<<SOURCE_END>>>`，直接拼进模板会让
    「围栏外」的文本变成可执行指令（提示词注入）。这里把围栏标记里的
    尖括号替换成全角，保留可读性但使其不再是标记。
    """
    text = str(value)
    if FENCE_BEGIN in text or FENCE_END in text:
        text = text.replace(FENCE_BEGIN, "《SOURCE_BEGIN》").replace(
            FENCE_END, "《SOURCE_END》"
        )
    return text


def load_template(path: str | Path, expected_feature_code: str) -> PromptTemplate:
    file = Path(path)
    if not file.exists():
        raise PromptTemplateError(f"提示词模板不存在：{file}")
    raw = file.read_text(encoding="utf-8")

    match = _FRONT_MATTER_RE.match(raw)
    if not match:
        raise PromptTemplateError(f"模板缺少 YAML front matter：{file}")
    meta = yaml.safe_load(match.group(1)) or {}
    body = raw[match.end():]

    feature_code = str(meta.get("feature_code") or "")
    if feature_code != expected_feature_code:
        raise PromptTemplateError(
            f"feature_code 不匹配：模板为 {feature_code!r}，期望 {expected_feature_code!r}"
        )
    version = str(meta.get("version") or "")
    if not version:
        raise PromptTemplateError("模板缺少 version")

    declared_raw = meta.get("variables") or []
    if not isinstance(declared_raw, list) or not declared_raw:
        raise PromptTemplateError("模板 variables 必须是非空列表")
    declared = frozenset(str(v) for v in declared_raw)

    used = frozenset(_VAR_RE.findall(body))
    undeclared = used - declared
    if undeclared:
        raise PromptTemplateError(f"正文引用了未声明变量：{sorted(undeclared)}")
    unused = declared - used
    if unused:
        raise PromptTemplateError(f"声明了但正文未使用的变量：{sorted(unused)}")

    return PromptTemplate(
        feature_code=feature_code,
        version=version,
        declared=declared,
        body=body,
        path=file,
    )


def operation_hint(operation: str) -> str:
    return {
        "formalize": "把口语化表达改为正式书面语，保持信息量不变",
        "casualize": "把正式表达改为轻松口语，保持信息量不变",
        "shorten": "压缩篇幅，优先保留日期、时间、场地、报名方式等事实",
        "expand": "在事实不变的前提下补充细节与说明，不得编造新事实",
    }[operation]


def length_hint(target_length: int | None) -> str:
    if target_length is None:
        return "按渠道默认上限，不强制指定字符数"
    return f"改写后正文长度不得超过 {target_length} 个字符"
