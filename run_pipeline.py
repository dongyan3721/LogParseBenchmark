"""
LogParseBenchmark 统一端到端流水线运行入口
支持一键完成：“用户意图检索 -> LLM/规则参数合成 -> 金标对齐生成 -> 导出 LogHub 标准数据集 -> Drain 标杆评测”全闭环。

支持 --show-prompt 参数，将运行过程中产生的所有 Prompt 自动留档保存至 prompt/run-{timestamp}/ 目录。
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


def main():
    parser = argparse.ArgumentParser(description="LogParseBenchmark 全自动日志解析金标体系构建与评测流水线")
    parser.add_argument("--query", type=str, default="分布式选举与会话管理", help="自然语言场景意图检索词")
    parser.add_argument("--repo", type=str, default="zookeeper", help="目标系统代码仓库 (默认: zookeeper)")
    parser.add_argument("--count", type=int, default=50, help="生成的基准日志条目数 (默认: 50)")
    parser.add_argument("--use_llm", action="store_true", help="是否启用 .env 中的 DeepSeek 大模型进行上下文语义参数合成")
    parser.add_argument("--show-prompt", dest="show_prompt", action="store_true", help="是否将本次运行产生的所有 Prompt 保存为文件留档")
    parser.add_argument("--eval", action="store_true", help="是否在生成基准后立即启动 Drain 解析器进行精度评测")
    parser.add_argument("--dataset_name", type=str, default="", help="导出数据集文件名前缀 (默认自动生成)")
    parser.add_argument("--output_dir", type=str, default="output", help="产物输出目录 (默认: output)")
    args = parser.parse_args()

    t_start = time.time()
    run_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    prompt_run_dir = os.path.join("prompt", f"run-{run_ts}") if args.show_prompt else None

    print("=" * 65)
    print("      🚀 LogParseBenchmark: 全自动代码驱动日志金标生成系统     ")
    print("=" * 65)
    print(f"[*] 场景意图      : {args.query}")
    print(f"[*] 来源仓库      : {args.repo}")
    print(f"[*] 目标生成行数  : {args.count}")
    print(f"[*] 大模型语义合成: {'已启用 (DeepSeek)' if args.use_llm else '规则与启发式仿真模式'}")
    print(f"[*] Prompt 留档   : {'已开启 -> ' + prompt_run_dir if args.show_prompt else '未开启'}")
    print("-" * 65)

    # 1. 确定数据集命名
    if not args.dataset_name:
        dataset_name = f"{args.repo}_benchmark_{run_ts}"
    else:
        dataset_name = args.dataset_name

    # 2. 初始化构建引擎并生成金标数据
    builder = BenchmarkBuilder()
    records = builder.build(
        query=args.query,
        repo=args.repo,
        count=args.count,
        use_llm=args.use_llm,
        enable_workload_balance=True,
        show_prompt=args.show_prompt,
        prompt_dir=prompt_run_dir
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
        runner = EvaluationRunner()
        metrics = runner.evaluate_csv(export_files["csv_path"])

    t_cost = time.time() - t_start
    print("-" * 65)
    print(f"[✔] 全流程闭环执行完毕！总耗时: {t_cost:.2f} 秒")
    print(f"[✔] 交付文件清单:")
    print(f"    • 标准金标 CSV : {export_files['csv_path']}")
    print(f"    • 原始日志 Log : {export_files['log_path']}")
    print(f"    • 细粒度 Span  : {export_files['json_path']}")
    if args.show_prompt and prompt_run_dir:
        print(f"    • Prompt 留档库 : {prompt_run_dir}/ (含 index.md)")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
