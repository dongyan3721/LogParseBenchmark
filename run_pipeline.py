"""
意图驱动日志基准生成流水线 (Intent-Driven Log Benchmark Pipeline)
根据用户输入的自然语言场景意图（如“分布式选举与会话管理”），在知识库中进行 FTS5 全文与语义检索，
进行生产工作负载比例抽样（70% 稳态 / 15% 告警 / 15% 异常），并通过持久化函数钩子/大模型生成金标数据集并执行评测。

支持单条与批量双模式：
- single: 单个模板逐条请求大模型 (默认)
- batch:  将未收录模板合并为单次批量数组请求给到大模型，总 Token 上限 64k，大幅减少网络与请求开销

用法示例：
    # 基础意图检索生成 50 条日志并执行 Drain 评测 (默认单条模式)
    /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --eval

    # 启用 64k Token 批量合并请求模式 (--mode batch 或 --batch)
    /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "ZNode权限与配额管理" --count 30 --batch --eval

    # 纯离线模式 (仅复用已入库钩子)
    /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --no_llm --eval
"""

import os
import sys
import argparse
import time
import datetime

# 将当前根目录添加到 Python 搜索路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.benchmark.builder import BenchmarkBuilder
from src.evaluator.runner import EvaluationRunner
from src.config import get_config


def main():
    cfg = get_config()
    parser = argparse.ArgumentParser(description="LogParseBenchmark: 意图语义检索驱动的日志金标生成流水线")
    parser.add_argument("--query", type=str, default="分布式选举与会话管理", help="自然语言场景意图检索词")
    parser.add_argument("--count", type=int, default=cfg.get("benchmark.default_count", 50), help=f"生成日志条目数 (默认: {cfg.get('benchmark.default_count', 50)})")
    parser.add_argument("--repo", type=str, default=None, help="目标系统代码仓库 (默认: None，从全库所有开源项目中检索)")

    # 批量与单个模式控制 (默认单个)
    parser.add_argument("--mode", type=str, default="single", choices=["single", "batch"], help="大模型生成模式: single (默认，逐条处理) 或 batch (批量合并)")
    parser.add_argument("--batch", dest="mode", action="store_const", const="batch", help="快捷开关: 启用批量大模型请求模式 (等同于 --mode batch)")
    parser.add_argument("--max_tokens", type=int, default=cfg.get("llm.batch_prompt_token_limit", 64000), help=f"批量模式下单个 Prompt 的 Token 上限 (默认: {cfg.get('llm.batch_prompt_token_limit', 64000)})")

    # 可选参数
    parser.add_argument("--use_llm", dest="use_llm", action="store_true", default=True, help="启用大模型自动分析未收录模板的槽位钩子 (默认开启)")
    parser.add_argument("--no_llm", dest="use_llm", action="store_false", help="禁用大模型分析，仅使用已持久化入库的钩子")
    parser.add_argument("--show-prompt", dest="show_prompt", action="store_true", help="是否将本次运行产生的所有 Prompt 保存为文件留档")
    parser.add_argument("--eval", action="store_true", help="是否在生成基准后立即启动 Drain 解析器进行精度评测")
    parser.add_argument("--dataset_name", type=str, default="", help="导出数据集文件名前缀 (默认自动生成)")
    parser.add_argument("--output_dir", type=str, default=cfg.get("storage.output_dir", "output"), help=f"产物输出目录 (默认: {cfg.get('storage.output_dir', 'output')})")
    parser.add_argument("--config", type=str, default=None, help="自定义 YAML 配置文件路径")
    args = parser.parse_args()

    t_start = time.time()
    run_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    prompt_run_dir = os.path.join("prompt", f"run-intent-{run_ts}") if args.show_prompt else None

    print("=" * 65)
    print("      🚀 LogParseBenchmark: 意图驱动日志基准生成流水线     ")
    print("=" * 65)
    print(f"[*] 运行模式      : 意图语义检索驱动 (Intent Retrieval)")
    print(f"[*] 场景意图      : {args.query}")
    print(f"[*] 来源仓库      : {args.repo if args.repo else "全库多源混合 (All Repos)"}")
    print(f"[*] 目标生成行数  : {args.count}")
    print(f"[*] 请求驱动模式  : {'批量合并模式 (--mode batch, Token上限: ' + str(args.max_tokens) + ')' if args.mode == 'batch' else '单个模板逐条请求 (--mode single, 默认)'}")
    print(f"[*] 大模型自动构建: {'已开启 (默认按需学习新模板入库)' if args.use_llm else '已禁用 (--no_llm 离线模式)'}")
    print(f"[*] Prompt 留档   : {'已开启 -> ' + prompt_run_dir if args.show_prompt else '未开启'}")
    print("-" * 65)

    # 1. 确定数据集命名
    if not args.dataset_name:
        repo_prefix = args.repo if args.repo else "hybrid"
        dataset_name = f"{repo_prefix}_intent_{run_ts}"
    else:
        dataset_name = args.dataset_name

    # 2. 初始化构建引擎并生成金标数据
    builder = BenchmarkBuilder(config_path=args.config)
    records = builder.build(
        query=args.query,
        count=args.count,
        repo=args.repo,
        use_llm=args.use_llm,
        show_prompt=args.show_prompt,
        prompt_dir=prompt_run_dir,
        mode=args.mode,
        max_tokens_limit=args.max_tokens
    )

    # 3. 导出符合 LogHub 标准的交付物
    export_files = builder.export(
        records=records,
        dataset_name=dataset_name,
        output_dir=args.output_dir
    )

    # 4. 可选：自动执行 Drain 基准评测
    if args.eval:
        print("\n" + "-" * 65)
        print("[*] 正在执行闭环基准评测 (Baseline: Drain)...")
        runner = EvaluationRunner(config_path=args.config)
        metrics = runner.evaluate_csv(export_files["csv_path"])

    t_cost = time.time() - t_start
    print("-" * 65)
    print(f"[✔] 意图驱动流水线执行完毕！总耗时: {t_cost:.2f} 秒")
    print(f"[✔] 交付文件清单:")
    print(f"    • 标准金标 CSV : {export_files['csv_path']}")
    print(f"    • 原始日志 Log : {export_files['log_path']}")
    print(f"    • 细粒度 Span  : {export_files['json_path']}")
    if args.show_prompt and prompt_run_dir:
        print(f"    • Prompt 留档库 : {prompt_run_dir}/ (含 index.md)")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
