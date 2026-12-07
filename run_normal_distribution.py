"""
正态分布日志基准生成流水线 (Normal Distributed Log Benchmark Pipeline)
根据用户输入的两个必须入参：
1. --n_templates: 随机从知识库中筛选的模板条数 (必填)
2. --n_generated: 拟生成的总日志行数 (必填)

生成逻辑：
各模板生成的日志行数满足离散高斯正态分布（均值在 n_generated / n_templates 附近，部分模板偏多，部分偏少，总和严格等于 n_generated）。
优先复用已持久化的槽位函数钩子；若模板槽位缺失钩子则调用大模型分析并写入数据库，实现知识积累。

支持单条与批量双模式：
- single: 单个模板逐条请求大模型 (默认)
- batch:  将未收录模板合并为单次批量数组请求给到大模型，总 Token 上限 64k，大幅减少网络与请求开销

用法示例：
    # 随机抽取 8 个模板，按正态分布生成 40 行日志并执行 Drain 评测 (默认: single 模式)
    /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --eval

    # 启用 64k Token 批量合并请求模式 (--mode batch 或 --batch)
    /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 15 --n_generated 60 --batch --eval

    # 开启 Prompt 详细留档
    /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 10 --n_generated 100 --batch --show-prompt --eval

    # 纯离线模式 (仅复用已入库钩子)
    /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --no_llm --eval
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
    parser = argparse.ArgumentParser(
        description="LogParseBenchmark: 基于模板量与行数正态分布仿真的独立基准生成流水线"
    )
    # 两个必须入参
    parser.add_argument("--n_templates", type=int, required=True, help="随机从知识库中筛选的模板条数 (必填)")
    parser.add_argument("--n_generated", type=int, required=True, help="准备生成的总日志行数 (必填，按正态分布分配给各模板)")

    # 批量与单个模式控制 (默认单个)
    parser.add_argument("--mode", type=str, default="single", choices=["single", "batch"], help="大模型生成模式: single (默认，逐条处理) 或 batch (批量合并)")
    parser.add_argument("--batch", dest="mode", action="store_const", const="batch", help="快捷开关: 启用批量大模型请求模式 (等同于 --mode batch)")
    parser.add_argument("--max_tokens", type=int, default=cfg.get("llm.batch_prompt_token_limit", 64000), help=f"批量模式下单个 Prompt 的 Token 上限 (默认: {cfg.get('llm.batch_prompt_token_limit', 64000)})")

    # 可选参数
    parser.add_argument("--repo", type=str, default=None, help="目标系统代码仓库 (默认: None，从全库所有开源项目中抽样)")
    parser.add_argument("--repo-name", dest="repo_name", type=str, default=None, help="模板来源仓库的 SQL LIKE 模糊匹配 (即 repo LIKE '%%repo-name%%')")
    parser.add_argument("--unset", action="store_true", help="仅选择所有槽位钩子均未填充 (即必须LLM学习学习) 的模板，默认 False")
    parser.add_argument("--use_llm", dest="use_llm", action="store_true", default=True, help="启用大模型分析并持久化入库 (默认开启)")
    parser.add_argument("--no_llm", dest="use_llm", action="store_false", help="禁用大模型分析，仅使用已持久化入库的钩子")
    parser.add_argument("--show-prompt", dest="show_prompt", action="store_true", help="是否将本次运行产生的所有 Prompt 保存为文件留档")
    parser.add_argument("--eval", action="store_true", help="是否在生成基准后立即启动 Drain 解析器进行精度评测")
    parser.add_argument("--dataset_name", type=str, default="", help="导出数据集文件名前缀 (默认自动生成)")
    parser.add_argument("--output_dir", type=str, default=cfg.get("storage.output_dir", "output"), help=f"产物输出目录 (默认: {cfg.get('storage.output_dir', 'output')})")
    parser.add_argument("--sigma_ratio", type=float, default=cfg.get("benchmark.normal_distribution.sigma_ratio", 0.3), help="正态分布标准差比例系数 (默认: 0.3)")
    parser.add_argument("--config", type=str, default=None, help="自定义 YAML 配置文件路径")
    args = parser.parse_args()

    t_start = time.time()
    run_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    prompt_run_dir = os.path.join("prompt", f"run-normal-{run_ts}") if args.show_prompt else None

    print("=" * 65)
    print("      🚀 LogParseBenchmark: 正态分布日志基准生成流水线     ")
    print("=" * 65)
    print(f"[*] 运行模式      : 正态分布随机采样生成 (Normal Distributed)")
    print(f"[*] 抽样模板数    : {args.n_templates} 个 (必填入参: --n_templates)")
    print(f"[*] 拟生成总行数  : {args.n_generated} 行 (必填入参: --n_generated)")
    print(f"[*] 期望均值行数  : {args.n_generated / args.n_templates:.2f} 行/模板")
    print(f"[*] 请求驱动模式  : {'批量合并模式 (--mode batch, Token上限: ' + str(args.max_tokens) + ')' if args.mode == 'batch' else '单个模板逐条请求 (--mode single, 默认)'}")
    print(f"[*] 来源仓库      : {args.repo if args.repo else "全库多源混合 (All Repos)"}")
    print(f"[*] 仓库模糊匹配  : {args.repo_name if args.repo_name else '(关闭)'}")
    print(f"[*] 仅未填充槽位  : {'开启 (--unset)' if args.unset else '关闭'}")
    print(f"[*] 大模型自动构建: {'已开启 (默认按需学习新模板入库)' if args.use_llm else '已禁用 (--no_llm 离线模式)'}")
    print(f"[*] Prompt 留档   : {'已开启 -> ' + prompt_run_dir if args.show_prompt else '未开启'}")
    print("-" * 65)

    # 1. 确定数据集命名
    if not args.dataset_name:
        repo_prefix = args.repo if args.repo else "hybrid"
        dataset_name = f"{repo_prefix}_normal_T{args.n_templates}_G{args.n_generated}_{run_ts}"
    else:
        dataset_name = args.dataset_name

    # 2. 初始化构建引擎并按正态分布生成金标数据
    builder = BenchmarkBuilder(config_path=args.config)
    records = builder.build_normal_distributed(
        n_templates=args.n_templates,
        n_generated=args.n_generated,
        sigma_ratio=args.sigma_ratio,
        repo=args.repo,
        use_llm=args.use_llm,
        show_prompt=args.show_prompt,
        prompt_dir=prompt_run_dir,
        mode=args.mode,
        max_tokens_limit=args.max_tokens,
        repo_name=args.repo_name,
        unset_only=args.unset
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
    print(f"[✔] 正态分布流水线执行完毕！总耗时: {t_cost:.2f} 秒")
    print(f"[✔] 交付文件清单:")
    print(f"    • 标准金标 CSV : {export_files['csv_path']}")
    print(f"    • 原始日志 Log : {export_files['log_path']}")
    print(f"    • 细粒度 Span  : {export_files['json_path']}")
    if args.show_prompt and prompt_run_dir:
        print(f"    • Prompt 留档库 : {prompt_run_dir}/ (含 index.md)")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
