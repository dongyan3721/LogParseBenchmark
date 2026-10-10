"""
真实日志装配与金标对齐器模块 (Log & Ground-Truth Aligner)
将静态 Oracle 模板与动态合成参数组装为真实的日志内容（Content），
模拟真实日志框架 Header 渲染完整原始日志行，并计算精确的变量槽位字符偏移（Spans），
实现 100% 数学对齐的标准金标数据。
"""

import datetime
import random
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Tuple, Optional
from src.models import LogEntry


@dataclass
class SyntheticLogRecord:
    """
    合成的单条日志完整记录，包含原始日志、解析字段与金标对照。
    """
    line_id: int                    # 日志行号 (1, 2, ...)
    date: str                       # 日期字符串，格式 YYYY-MM-DD
    time: str                       # 时间字符串，格式 HH:MM:SS,mmm
    timestamp: str                  # 完整时间戳
    level: str                      # 日志级别 (INFO, WARN, ERROR, DEBUG)
    component: str                  # 产生日志的组件/类名 (如 ZooKeeperServer)
    content: str                    # 日志核心消息体 (Log Content)
    raw_log: str                    # 包含 Header 的完整原始日志单行
    event_id: str                   # 模板唯一事件 ID (如 E182)
    event_template: str             # 权威金标模板 (如 "Update <*> to <*>")
    parameter_list: List[str]       # 填充的参数列表
    parameter_spans: List[Dict[str, Any]] # 每个变量在 content 中的精确起始与结束字符偏移量
    source_log_id: str              # 关联的知识库 LogEntry ID
    repo: str = ""                  # 产生该模板的开源系统仓库名称 (Meta信息)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_loghub_row(self, include_repo: bool = True) -> Dict[str, Any]:
        """转换为 Loghub-2k / Loghub-large 标准 CSV 行格式"""
        row = {
            "LineId": self.line_id,
            "Date": self.date,
            "Time": self.time,
            "Level": self.level,
            "Component": self.component,
            "Content": self.content,
            "EventId": self.event_id,
            "EventTemplate": self.event_template,
            "ParameterList": str(self.parameter_list)
        }
        if include_repo:
            row["Repo"] = self.repo
        return row

    def to_detail_row(self) -> Dict[str, Any]:
        """转换为包含精确字符偏移与 Meta 信息的细粒度 CSV 行格式"""
        import json
        return {
            "LineId": self.line_id,
            "Repo": self.repo,
            "Date": self.date,
            "Time": self.time,
            "Level": self.level,
            "Component": self.component,
            "Content": self.content,
            "EventId": self.event_id,
            "EventTemplate": self.event_template,
            "ParameterList": str(self.parameter_list),
            "ParameterSpans": json.dumps(self.parameter_spans, ensure_ascii=False),
            "SourceLogId": self.source_log_id,
            "RawLog": self.raw_log
        }


class LogAligner:
    """
    日志合成与金标对齐处理器
    """

    SAMPLE_THREADS = [
        "main", "QuorumPeer[myid=1]", "SyncThread:1", "PrepRequestProcessor",
        "CommitProcessor", "SessionTracker", "WorkerReceiver[myid=1]", "NIOServerCxnFactory"
    ]

    def __init__(self, base_time: Optional[datetime.datetime] = None):
        self.current_time = base_time or datetime.datetime.now()

    def assemble_record(
        self,
        line_id: int,
        entry: LogEntry,
        params: List[Tuple[str, str]],
        event_id_prefix: str = "E"
    ) -> SyntheticLogRecord:
        """
        根据 LogEntry 与参数列表装配完整的合成日志记录并计算字符对齐。
        """
        template = entry.template
        param_values = [p[0] for p in params]
        param_types = [p[1] for p in params]

        # 1. 组装 Content 并计算变量精确 Span
        content, spans = self._render_content_with_spans(template, param_values, param_types)

        # 2. 模拟真实日志递增时间戳（递增 10~500 毫秒）
        self.current_time += datetime.timedelta(milliseconds=random.randint(10, 500))
        date_str = self.current_time.strftime("%Y-%m-%d")
        time_str = self.current_time.strftime("%H:%M:%S,%f")[:12] # 截取到毫秒 3 位
        full_ts = f"{date_str} {time_str}"

        # 3. 构造组件与线程信息
        thread_name = random.choice(self.SAMPLE_THREADS)
        component = entry.class_name

        # 4. 模拟不同开源系统的真实完整日志行格式:
        repo_lower = (entry.repo or "").lower()
        if repo_lower == "zookeeper":
            peer_id = random.randint(1, 3)
            raw_log = f"{full_ts} [myid:{peer_id}] - {entry.log_level:<5} [{thread_name}:{component}@{entry.line_number}] - {content}"
        elif repo_lower == "kafka":
            raw_log = f"[{full_ts}] {entry.log_level:<5} [{thread_name}] ({component}:{entry.line_number}) - {content}"
        elif repo_lower in ("kubernetes", "k8s"):
            ts_short = date_str.replace("-", "")[4:] + " " + time_str.replace(",", ".")
            raw_log = f"{entry.log_level[0]}{ts_short} {random.randint(1000, 9999)} {component}.go:{entry.line_number}] {content}"
        elif repo_lower == "minio":
            raw_log = f"{full_ts} [{entry.log_level}] ({component}:{entry.line_number}) {content}"
        else:
            raw_log = f"{full_ts} - {entry.log_level:<5} [{thread_name}:{component}@{entry.line_number}] - {content}"

        event_id = f"{event_id_prefix}{entry.line_number}"

        return SyntheticLogRecord(
            line_id=line_id,
            date=date_str,
            time=time_str,
            timestamp=full_ts,
            level=entry.log_level,
            component=component,
            content=content,
            raw_log=raw_log,
            event_id=event_id,
            event_template=template,
            parameter_list=param_values,
            parameter_spans=spans,
            source_log_id=entry.log_id,
            repo=entry.repo or ""
        )

    def _render_content_with_spans(
        self,
        template: str,
        param_values: List[str],
        param_types: List[str]
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """
        将 <*> 替换为具体值，并严格计算每个参数在生成的 content 中的 [start, end) 字符区间。
        """
        parts = template.split("<*>")
        if len(parts) - 1 != len(param_values):
            # 若槽位与参数数量不严格匹配，做安全填充或截断
            if len(param_values) < len(parts) - 1:
                param_values = param_values + ["param"] * (len(parts) - 1 - len(param_values))
                param_types = param_types + ["UNKNOWN"] * (len(parts) - 1 - len(param_types))
            else:
                param_values = param_values[:len(parts) - 1]
                param_types = param_types[:len(parts) - 1]

        content_chunks = []
        spans = []
        current_len = 0

        for i in range(len(parts)):
            # 追加静态文本块
            static_chunk = parts[i]
            content_chunks.append(static_chunk)
            current_len += len(static_chunk)

            # 追加动态参数（非最后一个 part）
            if i < len(param_values):
                val = param_values[i]
                val_type = param_types[i] if i < len(param_types) else "UNKNOWN"
                start = current_len
                end = current_len + len(val)

                spans.append({
                    "slot_index": i,
                    "start": start,
                    "end": end,
                    "value": val,
                    "type": val_type
                })

                content_chunks.append(val)
                current_len += len(val)

        rendered_content = "".join(content_chunks)
        return rendered_content, spans
