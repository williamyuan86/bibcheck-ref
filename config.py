"""BibCheck 配置管理。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import yaml


@dataclass
class BibCheckConfig:
    """验证工具配置。"""

    # API 配置
    # 默认组合: OpenAlex + CrossRef + Semantic Scholar（覆盖 90%+ 学术论文）
    # 可选: dblp, arxiv, opencitations, serpapi
    apis: List[str] = field(default_factory=lambda: ["openalex", "crossref", "semanticscholar"])
    serpapi_key: Optional[str] = None
    crossref_mailto: Optional[str] = None
    openalex_mailto: Optional[str] = None  # OpenAlex polite pool (100 req/s)

    # 速率限制 (requests/second)
    # Semantic Scholar 无认证限制: 5000 req / 5 min ≈ 16/s，但实际建议 1/s
    # CrossRef polite pool: 50/s（但建议保守）
    # DBLP: 未公开限制，建议 1/s
    rate_limits: dict = field(default_factory=lambda: {
        "crossref": 5.0,
        "dblp": 1.0,
        "semanticscholar": 1.0,  # 保守，避免 429
        "serpapi": 1.0,
        "openalex": 10.0,  # 无认证 10/s，polite pool 100/s
        "arxiv": 0.33,  # 每 3 秒 1 请求
        "opencitations": 10.0,
    })

    # 查询策略
    # "cascade": 按优先级逐个 API 查询，命中即停（省请求配额）
    # "parallel": 同时查所有 API（更快但消耗更多配额）
    search_strategy: str = "cascade"

    # 缓存
    cache_enabled: bool = True
    cache_path: str = str(Path.home() / ".bibcheck" / "cache.db")
    cache_ttl_days: int = 30

    # 输出
    output_dir: str = "output/bibcheck"
    output_format: str = "both"  # "md" | "html" | "both"

    # 并发
    concurrency: int = 3

    # 匹配阈值
    verified_threshold: float = 0.80
    possible_threshold: float = 0.50

    @classmethod
    def from_env(cls) -> BibCheckConfig:
        """从环境变量创建配置。"""
        config = cls()
        config.serpapi_key = os.environ.get("SERPAPI_KEY")
        config.crossref_mailto = os.environ.get("BIBCHECK_MAILTO")
        config.openalex_mailto = os.environ.get("OPENALEX_MAILTO") or config.crossref_mailto

        if config.serpapi_key and "serpapi" not in config.apis:
            config.apis.append("serpapi")

        return config

    @classmethod
    def from_yaml(cls, path: str) -> BibCheckConfig:
        """从 YAML 配置文件加载。"""
        config = cls.from_env()
        p = Path(path)
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            for key, val in data.items():
                if hasattr(config, key):
                    setattr(config, key, val)
        return config

    @classmethod
    def load(cls, yaml_path: Optional[str] = None) -> BibCheckConfig:
        """加载配置：优先 YAML，否则环境变量。"""
        if yaml_path:
            return cls.from_yaml(yaml_path)
        # 检查默认位置
        for candidate in ["bibcheck.yaml", "bibcheck.yml"]:
            if Path(candidate).exists():
                return cls.from_yaml(candidate)
        return cls.from_env()
