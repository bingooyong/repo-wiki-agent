"""Wiki page-plan schema and navigation tree contracts.

This module defines the schema for wiki-plan.json and the navigation tree
contracts used across the Qoder-like wiki planning system.

Schema definition:
- page id: unique identifier (slug format: kebab-case)
- title: human-readable title (Chinese/English)
- category: taxonomy category (from WikiTaxonomy)
- parent: parent page id for hierarchy
- output_path: relative path for generated wiki page
- source_requirements: what data is needed to generate
- generation_mode: 'rule-first' | 'llm-assisted'
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

# Stable page IDs for pages with cross-module hard contracts.
INVENTORY_SERVICE_API_PAGE_ID = "inventory-service-api-reference"


class GenerationMode(str, Enum):
    RULE_FIRST = "rule-first"
    LLM_ASSISTED = "llm-assisted"


class WikiTaxonomyCategory(str, Enum):
    """Chinese taxonomy baseline for Qoder-like output."""

    PROJECT_OVERVIEW = "项目概述"
    ARCHITECTURE_DESIGN = "架构设计"
    CORE_SERVICES = "核心服务"
    PYTHON_SERVICES = "Python服务"
    FRONTEND_APPLICATIONS = "前端应用"
    DATA_MODELS = "数据模型"
    API_REFERENCE = "API参考"
    DEPLOYMENT_OPERATIONS = "部署运维"
    DEVELOPMENT_GUIDE = "开发指南"
    TESTING_QUALITY = "测试与质量"
    SECURITY_COMPLIANCE = "安全合规"
    TROUBLESHOOTING = "故障排除"


# Default Chinese taxonomy for Qoder-like output
DEFAULT_CHINESE_TAXONOMY = [
    WikiTaxonomyCategory.PROJECT_OVERVIEW,
    WikiTaxonomyCategory.ARCHITECTURE_DESIGN,
    WikiTaxonomyCategory.CORE_SERVICES,
    WikiTaxonomyCategory.PYTHON_SERVICES,
    WikiTaxonomyCategory.FRONTEND_APPLICATIONS,
    WikiTaxonomyCategory.DATA_MODELS,
    WikiTaxonomyCategory.API_REFERENCE,
    WikiTaxonomyCategory.DEPLOYMENT_OPERATIONS,
    WikiTaxonomyCategory.DEVELOPMENT_GUIDE,
    WikiTaxonomyCategory.TESTING_QUALITY,
    WikiTaxonomyCategory.SECURITY_COMPLIANCE,
    WikiTaxonomyCategory.TROUBLESHOOTING,
]

# Stable top-level information architecture roots. These IDs are consumed by
# the generator, verifier, viewer, and reading-path metadata.
STABLE_IA_ROOTS: tuple[tuple[str, str, WikiTaxonomyCategory], ...] = (
    ("project-overview", "项目概述", WikiTaxonomyCategory.PROJECT_OVERVIEW),
    ("architecture-overview", "架构设计", WikiTaxonomyCategory.ARCHITECTURE_DESIGN),
    ("core-services-index", "核心服务", WikiTaxonomyCategory.CORE_SERVICES),
    ("data-models-overview", "数据模型", WikiTaxonomyCategory.DATA_MODELS),
    ("api-overview", "API参考", WikiTaxonomyCategory.API_REFERENCE),
    ("deployment-overview", "部署运维", WikiTaxonomyCategory.DEPLOYMENT_OPERATIONS),
    ("development-guide", "开发指南", WikiTaxonomyCategory.DEVELOPMENT_GUIDE),
    ("testing-quality", "测试与质量", WikiTaxonomyCategory.TESTING_QUALITY),
    ("security-overview", "安全合规", WikiTaxonomyCategory.SECURITY_COMPLIANCE),
    ("troubleshooting-maintenance-overview", "故障排除与维护", WikiTaxonomyCategory.TROUBLESHOOTING),
)

DEFAULT_READING_PATHS: tuple[dict[str, object], ...] = (
    {"id": "five-minute-overview", "title": "5分钟了解项目", "description": "从项目概述、快速开始和架构总览建立基本心智模型。", "page_ids": ["project-overview", "quick-start", "architecture-overview"]},
    {"id": "thirty-minute-architecture", "title": "30分钟理解架构", "description": "沿架构总览、系统组件、模块关系、数据流和 API 参考阅读。", "page_ids": ["architecture-overview", "system-components", "module-relationships", "data-flow", "api-overview"]},
    {"id": "add-api", "title": "新增一个 API", "description": "从 API 设计指南进入路由、证据和验证约束。", "page_ids": ["api-development", "api-overview"]},
    {"id": "configure-llm", "title": "配置 LLM", "description": "查看配置指南中的 provider、模型、base URL 和密钥环境变量。", "page_ids": ["configuration"]},
    {"id": "generate-and-publish", "title": "生成并发布 Wiki", "description": "按 generate、strict verify、release-publish 顺序完成发布。", "page_ids": ["wiki-generation-publishing", "configuration"]},
)


class SourceRequirement(BaseModel):
    """Source requirements for a wiki page."""

    modules: list[str] = Field(default_factory=list)
    endpoints: list[str] = Field(default_factory=list)
    data_models: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)


class WikiPagePlan(BaseModel):
    """A single wiki page in the plan.

    Attributes:
        page_id: Unique identifier (slug format: kebab-case)
        title: Human-readable title
        category: Taxonomy category
        parent: Parent page id for hierarchy (None for root pages)
        output_path: Relative path for generated wiki page
        source_requirements: What data is needed to generate this page
        generation_mode: How this page should be generated
        sort_order: Ordering within siblings (lower = earlier)
    """

    page_id: str = Field(..., description="Unique identifier in kebab-case slug format")
    title: str = Field(..., description="Human-readable page title")
    category: WikiTaxonomyCategory = Field(..., description="Taxonomy category")
    parent: str | None = Field(None, description="Parent page ID for hierarchy")
    output_path: str = Field(..., description="Relative output path for wiki page")
    source_requirements: SourceRequirement = Field(
        default_factory=SourceRequirement, description="What data is needed to generate this page"
    )
    generation_mode: GenerationMode = Field(
        default=GenerationMode.RULE_FIRST, description="How this page should be generated"
    )
    sort_order: int = Field(default=0, description="Ordering within siblings")
    estimated_tokens: int = Field(default=0, description="Estimated token cost for generation")
    tags: list[str] = Field(default_factory=list, description="Tags for categorization")

    evidence_requirements: dict[str, object] = Field(
        default_factory=dict, description="Evidence requirements for this page contract"
    )
    diagram_requirements: dict[str, object] = Field(
        default_factory=dict, description="Diagram requirements for this page contract"
    )
    fallback_policy: dict[str, object] = Field(
        default_factory=dict, description="Fallback generation and readiness policy"
    )

    @model_validator(mode="after")
    def apply_contract_defaults(self) -> WikiPagePlan:
        """Materialize the page contract for every planner entry point."""
        category = self.category.value
        page_type = {
            "项目概述": "overview", "架构设计": "overview", "核心服务": "service",
            "Python服务": "service", "前端应用": "service", "数据模型": "data",
            "API参考": "api", "部署运维": "ops", "开发指南": "development",
            "安全合规": "service", "测试与质量": "development", "故障排除": "service",
        }.get(category, "service")
        contracts = {
            "overview": (8, "cite_block", True, True, 0.1),
            "service": (5, "cite_block", True, True, 0.15),
            "api": (10, "markdown_link", False, True, 0.1),
            "data": (8, "cite_block", True, True, 0.12),
            "ops": (5, "markdown_link", False, True, 0.18),
            "development": (4, "markdown_link", False, True, 0.2),
        }
        minimum, style, symbols, lines, hallucination = contracts[page_type]
        if not self.evidence_requirements:
            self.evidence_requirements = {
                "min_candidates": minimum, "citation_style": style,
                "require_symbol_refs": symbols, "require_file_line_refs": lines,
                "max_hallucination_ratio": hallucination,
            }
        if not self.diagram_requirements:
            self.diagram_requirements = {
                "required": category in {"架构设计", "数据模型", "API参考"},
                "source": "diagram_plan", "allow_unverified": False,
            }
        if not self.fallback_policy:
            self.fallback_policy = {
                "allowed": True, "requires_evidence": True,
                "readiness": "fallback_pages cannot make a run READY",
            }
        return self


class WikiPlanManifest(BaseModel):
    """Manifest containing the complete wiki page plan.

    This is the top-level schema for wiki-plan.json files.
    """

    version: str = Field(default="1.0.0", description="Schema version")
    generated_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat(),
        description="ISO timestamp of generation",
    )
    profile: str = Field(default="qoder-chinese", description="Taxonomy profile used")
    repository_identity: RepositoryIdentity | None = None
    pages: list[WikiPagePlan] = Field(default_factory=list, description="All planned pages")
    navigation_tree: list[NavNode] = Field(default_factory=list, description="Navigation hierarchy")

    reading_paths: list[dict[str, object]] = Field(
        default_factory=lambda: [dict(item) for item in DEFAULT_READING_PATHS],
        description="Stable reader journeys with page IDs",
    )

    def page_count(self) -> int:
        """Return the total number of pages in the plan."""
        return len(self.pages)

    def pages_by_category(self, category: WikiTaxonomyCategory) -> list[WikiPagePlan]:
        """Get all pages in a specific category."""
        return [p for p in self.pages if p.category == category]

    def page_by_id(self, page_id: str) -> WikiPagePlan | None:
        """Find a page by its ID."""
        for page in self.pages:
            if page.page_id == page_id:
                return page
        return None

    def children_of(self, parent_id: str | None) -> list[WikiPagePlan]:
        """Get all direct children of a parent (None = root level)."""
        return [p for p in self.pages if p.parent == parent_id]


class NavNode(BaseModel):
    """A navigation tree node for IDE/static viewer consumption.

    This represents a node in the navigation hierarchy that can be
    rendered by documentation viewers or IDE plugins.
    """

    node_id: str = Field(..., description="Unique node identifier")
    label: str = Field(..., description="Display label")
    node_type: Literal["category", "page", "separator"] = Field(
        default="page", description="Type of node"
    )
    path: str | None = Field(None, description="Path to the page (for page nodes)")
    icon: str | None = Field(None, description="Icon identifier for UI")
    children: list[NavNode] = Field(default_factory=list, description="Child nodes")
    sort_order: int = Field(default=0, description="Ordering within siblings")
    metadata: dict[str, str] = Field(default_factory=dict, description="Additional metadata")


class RepositoryIdentity(BaseModel):
    """Repository identity resolved from metadata.

    Resolved from: git root, README, pom.xml, package.json, pyproject.toml
    """

    name: str = Field(..., description="Repository name")
    display_name: str = Field(..., description="Human-readable display name")
    root_path: str = Field(..., description="Absolute root path")
    language: str = Field(default="unknown", description="Primary language")
    framework: str = Field(default="unknown", description="Primary framework")
    package_manager: str = Field(default="unknown", description="Primary package manager")
    version: str | None = Field(None, description="Project version")
    description: str | None = Field(None, description="Project description from README")
    entry_points: list[str] = Field(default_factory=list, description="Entry point commands")
    source_digest: str | None = Field(None, description="Hash of source state for change detection")


def current_schema_version() -> str:
    """Return the current wiki-plan schema version."""
    return "1.0.0"
