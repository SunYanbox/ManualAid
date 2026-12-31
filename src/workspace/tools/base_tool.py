import inspect
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.core.file_tracker import FileTracker
from src.models.tools.tool_result import ToolResult
from src.workspace.workspace import Workspace


def build_param_list_item(name: str, params: dict[str, Any], description: str = "") -> str:
    """Generate a Markdown list item describing a parameter."""
    from src.constants.prompts import clean_type_annotation

    type_str = clean_type_annotation(params.get("annotation", "Any"))

    if params.get("required", False):
        req_str = "required"
    else:
        default_val = params.get("default", "")
        req_str = f"optional, default=`{default_val}`"

    desc_suffix = f": {description}" if description else ""

    return f"- **{name}** ({type_str}, {req_str}){desc_suffix}"


def convert_param_type(value: str, expected_type: str) -> Any:
    """
    根据期望的类型注解转换参数值

    Args:
        value: 原始字符串值
        expected_type: 期望的类型注解字符串(如 '<class 'int'>' 或 'int')

    Returns:
        转换后的值
    """
    # 提取类型名称
    type_name = expected_type.lower()
    if "<class " in type_name:
        # 提取 <class 'int'> 中的 int
        import re

        match = re.search(r"'(\w+)'", expected_type)
        if match:
            type_name = match.group(1).lower()

    # 字符串列表接受 JSON 数组或每行一项. 正则表达式中的逗号和方括号应保留.
    normalized_type = type_name.replace("typing.", "").replace(" ", "")
    if normalized_type in ("list[str]", "list[str]|none", "none|list[str]", "optional[list[str]]"):
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            try:
                items = json.loads(value)
            except json.JSONDecodeError:
                pass
            else:
                if all(isinstance(item, str) for item in items):
                    return items
        return [line.strip() for line in value.splitlines() if line.strip()]

    # 类型转换
    if type_name in ("int", "integer"):
        try:
            return int(value)
        except ValueError:
            return value
    elif type_name in ("float", "double"):
        try:
            return float(value)
        except ValueError:
            return value
    elif type_name in ("bool", "boolean"):
        return value.lower() in ("true", "1", "yes", "on")
    elif type_name in ("list", "tuple"):
        # 简单列表解析 [1,2,3] 或 ["a","b"]
        if value.startswith("[") and value.endswith("]"):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                # 简单分割
                inner = value[1:-1].strip()
                if inner:
                    return [item.strip().strip("\"'") for item in inner.split(",")]
                return []
        return value
    elif type_name in ("dict", "dictionary"):
        # 简单字典解析 {"key":"value"}
        if value.startswith("{") and value.endswith("}"):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return value
        return value
    else:
        # 字符串或其他类型
        return value


class BaseTool:
    def __init__(
        self,
        workspace: Workspace,
        name: str = "",
        doc: str = "",
        read_permission: bool = True,
        write_permission: bool = False,
    ):
        self.workspace = workspace
        # 排除无效工具
        if name is None or len(name) == 0:
            raise ValueError(f"注册工具时{self.__class__.__name__}的名称没有有效值")
        if doc is None or len(doc) == 0:
            raise ValueError(f"注册工具时{self.__class__.__name__}的文档没有有效值")
        # 读取权限
        self.read_permission: bool = read_permission
        # 写入权限
        self.write_permission: bool = write_permission
        self.name: str = name
        self.doc: str = doc
        self.func: Callable[..., ToolResult] | None = None
        self.params: dict[str, Any] | None = None
        self.param_descriptions: dict[str, str] = {}

    def to_doc(self) -> str:
        """转换为模型可读文档格式"""
        lines = [f'<func_name="{self.name}">', f"    <description>{self.doc}</description>"]
        if self.params and len(self.params) > 0:
            lines.append("    <params>")
            for name, param in self.params.items():
                desc = self.param_descriptions.get(name, "")
                lines.append(f"        {build_param_list_item(name, param, desc)}")
            lines.append("    </params>")
        else:
            lines.append("    <params><!-- 此工具不需要参数 --></params>")
        lines.append("</func_name>")
        return "\n".join(lines)

    def to_func_call(self) -> str:
        """将工具转换为标准格式"""
        func_call: str = f'<func_call name="{self.name}">\n'
        for name, params in self.params.items():
            func_call += f'    <param name="{name}">' + ("" if "default" not in params else str(params.get("default"))) + "</param>\n"
        func_call += "</func_call>"
        return func_call

    @staticmethod
    def extract_params(func: Callable[..., ToolResult]) -> dict[str, Any]:
        """提取函数参数信息"""
        sig = inspect.signature(func)
        params = {}
        for param_name, param in sig.parameters.items():
            if param_name not in ("self", "cls"):
                param_info = {
                    "required": param.default == inspect.Parameter.empty,
                    "annotation": str(param.annotation) if param.annotation != inspect.Parameter.empty else "Any",
                }
                if param.default != inspect.Parameter.empty:
                    param_info["default"] = repr(param.default)
                params[param_name] = param_info
        return params

    def convert_args(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """
        根据参数类型注解转换参数值

        Args:
            kwargs: 原始参数字典(值可能都是字符串)

        Returns:
            转换类型后的参数字典
        """
        if not self.params:
            return kwargs

        converted = {}
        for param_name, param_value in kwargs.items():
            if param_name in self.params and isinstance(param_value, str):
                expected_type = self.params[param_name].get("annotation", "Any")
                converted[param_name] = convert_param_type(param_value, expected_type)
            else:
                converted[param_name] = param_value

        return converted

    def _record_read_meta(self, resolved_path: Path) -> None:
        try:
            meta = FileTracker.get_file_meta(resolved_path)
            if meta:
                session_id = self.workspace.session_id
                if session_id is not None:
                    rel_path = str(resolved_path.relative_to(self.workspace.root_path))
                    self.workspace.db.record_file_read(session_id, rel_path, meta["mtime"], meta["size"], meta["checksum"])
        except Exception:
            pass

    def _validate_mtime(self, resolved_path: Path) -> str | None:
        """校验文件自上次读取后是否被外部修改."""
        if not resolved_path.exists():
            return None

        session_id = self.workspace.session_id
        if session_id is None:
            return None

        rel_path = str(resolved_path.relative_to(self.workspace.root_path))
        record = self.workspace.db.get_file_read_record(session_id, rel_path)
        if record is None:
            return None

        stored_mtime = record[3]
        current_mtime = resolved_path.stat().st_mtime

        if abs(current_mtime - stored_mtime) > 0.001:
            return f'ERROR: FILE_MODIFIED_EXTERNALLY - The file "{rel_path}" was modified externally since last read. Please re-read the file with the "read" tool before editing it.'
        return None

    @staticmethod
    def _generate_diff(old_content: str, new_content: str, file_path: str) -> str:
        import difflib

        old_lines = old_content.splitlines(keepends=True)
        new_lines = new_content.splitlines(keepends=True)
        diff = difflib.unified_diff(old_lines, new_lines, fromfile=f"a/{file_path}", tofile=f"b/{file_path}")
        return "".join(diff)

    @classmethod
    def make_tool_result_response(cls, success: bool, kwargs: dict, data: Any = None, error: str | None = None) -> ToolResult:
        return ToolResult(success=success, func_name=cls.__name__, func_kwargs=kwargs, data=data, error=error)

    @classmethod
    def make_success_response(cls, kwargs: dict, data: Any = None, error: str | None = None) -> ToolResult:
        return cls.make_tool_result_response(success=True, kwargs=kwargs, data=data, error=error)

    @classmethod
    def make_failed_response(cls, kwargs: dict, data: Any = None, error: str | None = None) -> ToolResult:
        return cls.make_tool_result_response(success=False, kwargs=kwargs, data=data, error=error)

    @staticmethod
    def handle_tool_exceptions(func) -> Callable[..., ToolResult]:
        """工具方法异常处理装饰器 —— 将异常转换为 ToolResult 失败结果"""
        from functools import wraps

        from src.workspace.path_validator import PathNotFoundError, SensitiveFileError, WorkspaceBoundaryError

        @wraps(func)
        def wrapper(self, *args, **kwargs):
            try:
                raw = func(self, *args, **kwargs)
                # 如果工具内部已返回 ToolResult, 直接透传
                if isinstance(raw, ToolResult):
                    return raw
                # 否则包装为成功结果
                return ToolResult(success=True, func_name=func.__name__, func_kwargs=kwargs, data=raw)
            except PathNotFoundError as err1:
                return ToolResult(
                    success=False,
                    func_name=func.__name__,
                    func_kwargs=kwargs,
                    error=f"{err1.__class__.__name__}: {err1}",
                )
            except WorkspaceBoundaryError as err2:
                return ToolResult(
                    success=False,
                    func_name=func.__name__,
                    func_kwargs=kwargs,
                    error=f"{err2.__class__.__name__}: {err2}",
                )
            except SensitiveFileError as err3:
                return ToolResult(
                    success=False,
                    func_name=func.__name__,
                    func_kwargs=kwargs,
                    error=f"{err3.__class__.__name__}: {err3}",
                )
            except PermissionError as err4:
                return ToolResult(
                    success=False,
                    func_name=func.__name__,
                    func_kwargs=kwargs,
                    error=f"{err4.__class__.__name__}: {err4}",
                )
            except Exception as err:
                return ToolResult(success=False, func_name=func.__name__, func_kwargs=kwargs, error=f"{err.__class__.__name__}: {err}")

        return wrapper
