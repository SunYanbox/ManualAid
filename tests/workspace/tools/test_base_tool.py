import pytest

from src.workspace.tools.base_tool import BaseTool, convert_param_type
from src.workspace.tools.exact_search_tool import ExactSearchTool
from src.workspace.tools.regex_search_tool import RegexSearchTool
from src.workspace.tools.symbol_ref_tool import SymbolRefTool
from src.workspace.workspace import Workspace


def test_extract_params():
    """测试参数提取功能"""

    def func_with_defaults(a: int, b: str = "default", c: bool = False) -> str:
        """带默认值的函数"""
        return f"{a}_{b}_{c}"

    params = BaseTool.extract_params(func_with_defaults)

    assert "a" in params
    assert "b" in params
    assert "c" in params

    assert params["a"]["required"] is True
    assert params["b"]["required"] is False
    assert params["c"]["required"] is False

    assert params["b"]["default"] == "'default'"
    assert params["c"]["default"] == "False"


def test_extract_params_no_self_cls():
    """测试参数提取忽略self和cls"""

    # noinspection PyUnusedLocal
    def instance_method(self, a: int) -> int:
        return a * 2

    # noinspection PyUnusedLocal
    def class_method(cls, b: str) -> str:
        return b.upper()

    params1 = BaseTool.extract_params(instance_method)
    params2 = BaseTool.extract_params(class_method)

    assert "self" not in params1
    assert "cls" not in params2
    assert "a" in params1
    assert "b" in params2


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(Workspace, "_instance", None)
    return Workspace(str(tmp_path))


@pytest.mark.parametrize("tool_class", [ExactSearchTool, RegexSearchTool, SymbolRefTool])
def test_search_ignore_patterns_are_not_split_into_characters(tool_class, workspace):
    tool = tool_class(workspace)

    args = tool.convert_args({"ignore": ".git\r\n\n^cache[0-9]{1,3}", "limit": "5"})
    assert args == {"ignore": [".git", "^cache[0-9]{1,3}"], "limit": 5}

    patterns = workspace.exclusion_manager.merge_ignore_regexes(args["ignore"])
    assert any(pattern.search("cache12/example.py") for pattern in patterns)
    assert not any(pattern.search("src/example.py") for pattern in patterns)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('  ["cache{1,2}", "build"]\n', ["cache{1,2}", "build"]),
        ("[a,b]", ["[a,b]"]),
        ("[123]", ["[123]"]),
        ("  \n", []),
        ("[]", []),
        ([r"\.tmp$", "a,b"], [r"\.tmp$", "a,b"]),
        (None, None),
    ],
)
def test_convert_search_ignore(workspace, value, expected):
    assert ExactSearchTool(workspace).convert_args({"ignore": value}) == {"ignore": expected}


@pytest.mark.parametrize("annotation", ["list[str]", "None | list[str]", "typing.Optional[list[str]]"])
def test_convert_string_list_annotations(annotation):
    assert convert_param_type("a\nb", annotation) == ["a", "b"]
