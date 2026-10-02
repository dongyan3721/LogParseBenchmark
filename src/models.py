"""
数据模型定义模块
定义日志知识库核心条目 LogEntry 以及相关数据结构。
"""

from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Optional
import json


@dataclass
class LogEntry:
    """
    单个日志打印语句的数据模型，包含 AST 提取得到的元数据、模板与代码上下文。
    """
    # 唯一标识符：格式为 {repo}_{class}_{line}_{idx}
    log_id: str
    
    # 源码来源信息
    repo: str               # 仓库名称，例如 'zookeeper'、'kafka'
    file_path: str          # 相对代码路径
    class_name: str         # 所在类名
    method_name: str        # 所在方法或函数名
    line_number: int        # 代码行号
    
    # 日志调用特征
    log_level: str          # 日志级别：INFO, WARN, ERROR, DEBUG, TRACE
    logger_name: str        # 日志器变量名：LOG, logger, log 等
    
    # 金标模板与参数
    template: str           # 归一化后的金标模板，例如 "Update <*> to <*>"
    raw_pattern: str        # 原始格式化串（若为占位符形式），如 "Update {} to {}"
    param_count: int        # 动态参数槽位数量
    parameters: List[str] = field(default_factory=list)  # 参数表达式列表，如 ['ENABLE_EAGER_ACL_CHECK', 'enabled']
    
    # 上下文增强字段（供检索与大模型理解）
    code_context: str = ""  # 所在方法的代码段或前后上下文行
    docstring: str = ""     # 对应方法的 JavaDoc 或行前注释
    domain_tags: List[str] = field(default_factory=list) # 领域标签列表（如 acl, election 等）

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典表示，便于 JSON 序列化"""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LogEntry":
        """从字典构建 LogEntry 实例"""
        return cls(
            log_id=data["log_id"],
            repo=data["repo"],
            file_path=data["file_path"],
            class_name=data["class_name"],
            method_name=data["method_name"],
            line_number=data["line_number"],
            log_level=data["log_level"],
            logger_name=data["logger_name"],
            template=data["template"],
            raw_pattern=data.get("raw_pattern", ""),
            param_count=data["param_count"],
            parameters=data.get("parameters", []),
            code_context=data.get("code_context", ""),
            docstring=data.get("docstring", ""),
            domain_tags=data.get("domain_tags", [])
        )

    def to_json(self) -> str:
        """转换为 JSON 字符串"""
        return json.dumps(self.to_dict(), ensure_ascii=False)
