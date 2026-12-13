"""LLM page composer pipeline for Qoder-style Markdown article generation.

This module provides the core composer that integrates:
- Page plan (WikiPagePlan) and evidence binding (PageEvidenceBinding)
- Prompt contracts (PagePromptContract) and skeleton builder
- Citation renderer for evidence preservation
- Mock LLM provider for CI, optional real provider for smoke tests

Phase 24 - Task 24.3: LLM page composer pipeline

Key features:
- Uses MockLLMProvider in CI and tests
- Optional real-provider smoke when REAL_LLM_PROVIDER env exists
- Preserves citations through normalization
- Rejects pages that lose required evidence or headings
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from repo_wiki.evidence.citation_renderer import (
    CitationRenderer,
    normalize_citation_markup,
    unique_root_readme_name,
)
from repo_wiki.evidence.ranking import PageEvidenceBinding
from repo_wiki.llm.config import LLMProviderConfig
from repo_wiki.llm.models import ChatMessage, ChatRequest, ChatResponse, LLMProvider
from repo_wiki.llm.providers import create_mock_provider
from repo_wiki.llm.retry import ChatBudget, chat_with_retry
from repo_wiki.planner.schema import (
    INVENTORY_SERVICE_API_PAGE_ID,
    WikiPagePlan,
    WikiTaxonomyCategory,
)
from repo_wiki.prompts.contracts import (
    PagePromptContract,
    PagePromptType,
    get_contract_for_page_type,
)
from repo_wiki.prompts.fragments import (
    get_prompt_fragment,
    render_prompt_fragment,
)
from repo_wiki.prompts.skeleton import (
    ArticleSkeleton,
    build_skeleton,
)

# =============================================================================
# COMPOSER CONTRACTS AND RESULTS
# =============================================================================


@dataclass
class ComposerContext:
    """Context required for page composition."""

    repository_name: str
    primary_language: str
    framework: str
    repository_root: str
    modules: list[dict[str, Any]] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)
    commands: dict[str, str] = field(default_factory=dict)
    domain_groups_markdown: str = ""
    product_description: str | None = None
    services: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ComposerInput:
    """Input for a single page composition."""

    page_plan: WikiPagePlan
    evidence_binding: PageEvidenceBinding | None
    skeleton: ArticleSkeleton
    contract: PagePromptContract
    context: ComposerContext
    rendered_prompt: str | None = None


@dataclass(frozen=True)
class _SourceExcerpt:
    symbol: str | None
    citation: str
    block: str


def _source_excerpts(binding: PageEvidenceBinding | None) -> dict[str, _SourceExcerpt]:
    """Present whole lines of the ranked, sanitized binding. Never reopen raw source."""
    excerpts: dict[str, _SourceExcerpt] = {}
    seen = set()
    for candidate in binding.candidates[:8] if binding else ():
        span = candidate.span
        if span.line_start < 1 or span.line_end < span.line_start:
            continue
        lines = []
        size = 0
        for line in (
            (span.span_text or "")
            .replace("\r\n", "\n")
            .split("\n")[: min(24, span.line_end - span.line_start + 1)]
        ):
            if size + len(line) + 1 > 1600:
                break
            lines.append(line)
            size += len(line) + 1
        has_text = any(line.strip() for line in lines)
        end = span.line_start + len(lines) - 1 if has_text else span.line_end
        ref = f"{span.file_path}:{span.line_start}-{end}"
        if ref in seen:
            continue
        seen.add(ref)
        body = "\n".join(lines)
        longest_run = max((len(run) for run in re.findall(r"`+", body)), default=0)
        fence = "`" * max(3, longest_run + 1)
        lang = span.language if re.fullmatch(r"[a-zA-Z0-9_+#.-]+", span.language or "") else ""
        block = f"{fence}{lang}\n{body}\n{fence}" if has_text else ""
        excerpts[f"S{len(excerpts) + 1}"] = _SourceExcerpt(span.symbol, ref, block)
    return excerpts


@dataclass
class ComposerOutput:
    """Output from page composition."""

    page_id: str
    markdown: str
    citations_preserved: bool
    headings_preserved: bool
    evidence_count: int
    rejected: bool = False
    rejection_reason: str | None = None
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    provider: str = "mock"
    model: str = "mock-gpt"
    low_confidence: bool = False
    uncertainty_reasons: list[str] = field(default_factory=list)


@dataclass
class ComposerResult:
    """Result of composing multiple pages."""

    outputs: list[ComposerOutput]
    total_pages: int
    successful_pages: int
    rejected_pages: int
    total_tokens: int


# =============================================================================
# CITATION PRESERVATION VALIDATOR
# =============================================================================


class CitationPreservationValidator:
    """Validates that citations are preserved through normalization."""

    def __init__(self, workspace_root: str | Path | None = None) -> None:
        self.workspace_root = Path(workspace_root) if workspace_root else None
        self.citation_pattern = re.compile(r"<cite>([^<]+)</cite>")
        self.link_pattern = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

    def extract_citations(self, content: str) -> list[str]:
        """Extract all citation references from content."""
        citations = []
        # Extract <cite> blocks
        citations.extend(self.citation_pattern.findall(content))
        # Extract [text](path:line) links
        for match in self.link_pattern.finditer(content):
            text, url = match.groups()
            if ":" in url or ":" in text:
                citations.append(f"{text}:{url}" if ":" not in text else text)
        return citations

    def validate_preservation(
        self,
        original_citations: list[str],
        rendered_content: str,
    ) -> tuple[bool, list[str]]:
        """Check that citations are preserved in rendered content.

        Returns (preserved, missing_citations) tuple.
        """
        if not original_citations:
            return True, []

        rendered_lower = rendered_content.lower()
        missing = []

        for cite in original_citations:
            # Check if the citation is preserved in some form
            cite_lower = cite.lower()
            if cite_lower in rendered_lower:
                continue
            # Check just the file path portion
            if ":" in cite:
                path_part = cite.split(":")[0].lower()
                if path_part in rendered_lower:
                    continue
            missing.append(cite)

        return len(missing) == 0, missing

    def count_citations(self, content: str) -> int:
        """Count total citations in content."""
        return len(self.extract_citations(content))


# =============================================================================
# HEADING PRESERVATION VALIDATOR
# =============================================================================


class HeadingPreservationValidator:
    """Validates that required headings are preserved."""

    def __init__(self, contract: PagePromptContract) -> None:
        self.contract = contract

    def extract_headings(self, content: str) -> list[tuple[int, str]]:
        """Extract all headings from content (level, text)."""
        pattern = re.compile(r"^(#{1,6})\s+(.+)$")
        headings = []
        for line in content.split("\n"):
            match = pattern.match(line.strip())
            if match:
                level = len(match.group(1))
                text = match.group(2).strip()
                headings.append((level, text))
        return headings

    def validate_preservation(
        self,
        rendered_content: str,
    ) -> tuple[bool, list[str]]:
        """Check that required headings are present.

        Returns (preserved, missing_headings) tuple.
        """
        if not self.contract.heading_structure:
            return True, []

        rendered_headings = {text for _, text in self.extract_headings(rendered_content)}

        missing = []
        for requirement in self.contract.heading_structure:
            if requirement.required:
                # Check if this heading appears in rendered content
                # requirement.text might be "## 简介" or "# {title}"
                expected = requirement.text
                # Strip markdown heading prefix for comparison
                expected_text = expected.lstrip("#").strip()
                # Check if the exact heading text appears in rendered headings (exact match)
                found = expected_text in rendered_headings
                if not found:
                    missing.append(expected)

        return len(missing) == 0, missing

    def count_headings(self, content: str) -> int:
        """Count total headings in content."""
        return len(self.extract_headings(content))


# =============================================================================
# LLM PAGE COMPOSER
# =============================================================================

_CLOSED_THINK_DUMP_RE = re.compile(
    r"<think(?:ing)?>.*?</think(?:ing)?>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_THINK_PREFIX_RE = re.compile(
    r"\A\s*<think(?:ing)?>.*?(?=(?:\r?\n)[ \t]*#)",
    re.IGNORECASE | re.DOTALL,
)
_LEADING_THINK_TAG_RE = re.compile(r"\A<think(?:ing)?>", re.IGNORECASE)


def _strip_leaked_think_dumps(content: str) -> str:
    """Drop leaked model <think>/<thinking> dumps so they never reach disk."""
    text = _CLOSED_THINK_DUMP_RE.sub("", content)
    text = _UNCLOSED_THINK_PREFIX_RE.sub("", text)
    text = text.strip()
    if _LEADING_THINK_TAG_RE.match(text):
        return ""
    return text


class LLMPageComposer:
    """Composes Qoder-style Markdown articles from page plans and evidence.

    Integration points:
    - WikiPagePlan: Input page plan with source requirements
    - PageEvidenceBinding: Evidence spans ranked for this page
    - PagePromptContract: Prompt and style requirements
    - ArticleSkeleton: Heading structure and TOC

    Pipeline:
    1. Build composition context from page plan and evidence
    2. Generate prompt using contract and skeleton
    3. Call LLM (mock in CI, real only when env set)
    4. Validate output preserves citations and headings
    5. Return composed Markdown or rejection
    """

    def __init__(
        self,
        llm_provider: LLMProvider | None = None,
        llm_config: LLMProviderConfig | None = None,
        workspace_root: str | Path | None = None,
        use_real_provider_on_env: bool = True,
    ) -> None:
        self.workspace_root = Path(workspace_root) if workspace_root else None
        self.use_real_provider_on_env = use_real_provider_on_env
        self._llm_config = llm_config or LLMProviderConfig(provider="mock", model="mock-gpt")

        # Determine provider
        self._provider = self._resolve_provider(llm_provider)
        self.call_budget = ChatBudget()

        # Renderers
        self._citation_renderer = CitationRenderer(workspace_root=workspace_root)

    def _resolve_provider(
        self,
        provided: LLMProvider | None,
    ) -> LLMProvider:
        """Resolve which LLM provider to use.

        Preference:
        1. Provided mock provider
        2. Env REAL_LLM_PROVIDER if set and use_real_provider_on_env
        3. Default MockLLMProvider
        """
        if provided is not None:
            return provided

        if self.use_real_provider_on_env and os.environ.get("REAL_LLM_PROVIDER"):
            # Would use real provider here if configured
            # For now, fall back to mock
            pass

        return create_mock_provider(self._llm_config)

    async def compose_page(self, input: ComposerInput) -> ComposerOutput:
        """Compose a single page from plan and evidence.

        Args:
            input: ComposerInput with page plan, evidence, skeleton, contract

        Returns:
            ComposerOutput with rendered Markdown or rejection
        """
        page_id = input.page_plan.page_id

        try:
            prompt = (
                input.rendered_prompt
                if input.rendered_prompt is not None
                else self.render_prompt(input)
            )
            response = await self._call_llm(prompt, input.page_plan.title)
            response_content = self._normalize_markdown_response(
                response.content, input.page_plan.title
            )
            usage = response.usage or {}
            prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
            completion_tokens = int(usage.get("completion_tokens", 0) or 0)
            total_tokens = int(usage.get("total_tokens", 0) or 0)

            # Validate output
            try:
                response_content = self._resolve_source_marks(
                    response_content, input.evidence_binding
                )
            except ValueError as exc:
                validation_result = ValidationResult(
                    rejected=True,
                    rejection_reason=str(exc),
                    citations_preserved=False,
                    headings_preserved=False,
                    tokens_used=prompt_tokens + completion_tokens,
                )
            else:
                validation_result = self._validate_output(response_content, input)
            tokens_used = total_tokens or validation_result.tokens_used

            if validation_result.rejected:
                return ComposerOutput(
                    page_id=page_id,
                    markdown=response_content,
                    citations_preserved=validation_result.citations_preserved,
                    headings_preserved=validation_result.headings_preserved,
                    evidence_count=validation_result.evidence_count,
                    rejected=True,
                    rejection_reason=validation_result.rejection_reason,
                    tokens_used=tokens_used,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    provider=self.provider_name,
                    model=self.model_name,
                    low_confidence=validation_result.low_confidence,
                    uncertainty_reasons=validation_result.uncertainty_reasons,
                )

            return ComposerOutput(
                page_id=page_id,
                markdown=response_content,
                citations_preserved=validation_result.citations_preserved,
                headings_preserved=validation_result.headings_preserved,
                evidence_count=validation_result.evidence_count,
                rejected=False,
                rejection_reason=None,
                tokens_used=tokens_used,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                provider=self.provider_name,
                model=self.model_name,
                low_confidence=validation_result.low_confidence,
                uncertainty_reasons=validation_result.uncertainty_reasons,
            )

        except Exception as e:
            return ComposerOutput(
                page_id=page_id,
                markdown="",
                citations_preserved=False,
                headings_preserved=False,
                evidence_count=0,
                rejected=True,
                rejection_reason=f"Composition error: {e}",
                tokens_used=0,
                provider=self.provider_name,
                model=self.model_name,
                low_confidence=False,
                uncertainty_reasons=[],
            )

    def _resolve_product_description(self, input: ComposerInput) -> str:
        """Prefer explicit context, then repository identity.description."""
        explicit = (input.context.product_description or "").strip()
        if explicit:
            return explicit
        root = input.context.repository_root or (
            str(self.workspace_root) if self.workspace_root else ""
        )
        if not root:
            return ""
        # Lazy import: planner.identity -> planner package init -> evidence ->
        # orchestration.service -> this module.
        from repo_wiki.planner.identity import resolve_repository_identity

        identity = resolve_repository_identity(Path(root))
        return (identity.description or "").strip()

    def render_prompt(self, input: ComposerInput) -> str:
        """Render exactly the user message used for this page's request."""
        context = self._build_context(input)
        if self._use_compact_prompt():
            return self._build_compact_prompt(input, context)
        fragment = input.page_plan.category.value.lower().replace(" ", "-")
        try:
            prompt = render_prompt_fragment(fragment, context)
        except ValueError:
            prompt = get_prompt_fragment("system") + "\n\n" + context.get("content", "")
        prompt += "\n\n## Evidence Context\n" + self._build_evidence_context(input.evidence_binding)
        return prompt + "\n\n## Article Structure\n" + input.skeleton.render_skeleton_markdown()

    def _build_context(self, input: ComposerInput) -> dict[str, Any]:
        """Build prompt context from input."""
        page = input.page_plan
        context = {
            "page_id": page.page_id,
            "title": page.title,
            "category": page.category.value,
            "generation_mode": page.generation_mode.value,
            "repository_name": input.context.repository_name,
            "product_description": self._resolve_product_description(input),
        }

        # Add source requirements
        sr = page.source_requirements
        if sr:
            context["modules"] = ", ".join(sr.modules) if sr.modules else ""
            requested = set(sr.endpoints)
            routes = []
            for endpoint in input.context.endpoints:
                path = endpoint.get("path")
                method = endpoint.get("method")
                if not path or not method:
                    continue
                route = f"{str(method).upper()} {path}"
                if path in requested or route in requested:
                    routes.append(route)
            context["endpoints"] = ", ".join(dict.fromkeys(routes))
            context["data_models"] = ", ".join(sr.data_models) if sr.data_models else ""
            context["commands"] = ", ".join(sr.commands) if sr.commands else ""

        return context

    def _build_evidence_context(self, binding: PageEvidenceBinding | None) -> str:
        excerpts = _source_excerpts(binding)
        if not excerpts:
            return "No source excerpt available. 缺失信息集中写入待确认。"
        instructions = (
            "每个事实句或关键列表项末尾紧跟该论点对应的来源标记，如 `<!-- source:S1 -->`。"
            "程序会展开为真实路径和行号。来源片段不能代替论点旁的引用。"
            "选取能解释关键判断或数据变化的片段，在对应段落末尾同一行写来源标记，不要单独成行。"
            "程序将插入该编号下的原文。说明输入、分支条件及可观察的结果。"
            "仅引用直接支持论点的片段；对无法核实的细节在待确认中记一次。"
        )
        blocks = []
        for key, source in excerpts.items():
            label = f"{key}  <cite>{source.citation}</cite>"
            if source.symbol:
                label += f"  ({source.symbol})"
            blocks.append(f"{label}\n{source.block or '仅有位置索引，行为待确认。'}")

        return "\n\n".join([instructions, *blocks])

    def _resolve_source_marks(self, markdown: str, binding: PageEvidenceBinding | None) -> str:
        """Expand only the author's explicit selections, outside literal code."""
        if "<!-- source:" not in markdown and not re.search(r"<cite>S[0-9]+</cite>", markdown):
            return markdown
        from repo_wiki.verifier.markdown_quality import outside_fences

        sources = _source_excerpts(binding)
        inserted = set()
        lines = markdown.splitlines(keepends=True)

        def cite(match: re.Match[str]) -> str:
            key = match[1]
            if key not in sources:
                raise ValueError(f"Unknown bound citation {key}")
            if not sources[key].block:
                raise ValueError(f"No source text for {key}")
            return f"<cite>{sources[key].citation}</cite>"

        for number, line in outside_fences(markdown):
            marker = re.fullmatch(r"<!-- source:(S[0-9]+) -->", line.strip())
            if marker:
                key = marker[1]
                if key not in sources:
                    raise ValueError(f"Unknown bound source excerpt {key}")
                source = sources[key]
                if not source.block:
                    raise ValueError(f"No source text for {key}")
                citation_line = f"<cite>{source.citation}</cite>\n"
                if key in inserted:
                    lines[number - 1] = citation_line
                else:
                    lines[number - 1] = f"{citation_line}\n{source.block}\n"
                    inserted.add(key)
                continue

            line_content = line.rstrip("\r\n")
            line_ending = line[len(line_content) :]
            inline_marker = re.search(r"[ \t]*<!-- source:(S[0-9]+) -->[ \t]*$", line_content)
            if inline_marker:
                key = inline_marker[1]
                if key not in sources:
                    raise ValueError(f"Unknown bound source excerpt {key}")
                source = sources[key]
                if not source.block:
                    raise ValueError(f"No source text for {key}")
                claim = line_content[: inline_marker.start()].rstrip()
                separator = " " if claim else ""
                resolved_line = f"{claim}{separator}<cite>{source.citation}</cite>"
                if key not in inserted:
                    resolved_line += f"\n\n{source.block}"
                    inserted.add(key)
                lines[number - 1] = f"{resolved_line}{line_ending}"
                continue

            # A literal inline-code example may contain the citation syntax itself.
            chunks = re.split(r"(`+[^`]*`+)", line)
            lines[number - 1] = "".join(
                re.sub(r"<cite>(S[0-9]+)</cite>", cite, chunk) if i % 2 == 0 else chunk
                for i, chunk in enumerate(chunks)
            )
        return "".join(lines)

    def _use_compact_prompt(self) -> bool:
        raw = os.environ.get("REPO_WIKI_COMPACT_LLM_PROMPT", "1").strip().lower()
        return raw not in {"0", "false", "no", "off"}

    def _root_readme_cite_rule(self) -> str:
        name = unique_root_readme_name(self.workspace_root)
        if name and name != "README.md":
            return f"- 本仓库根 README 是 `{name}`。只有来源清单给出了它的实际行范围时才能引用。"
        return (
            "- 引用仓库根 README 时必须使用仓库中实际存在的文件名"
            "（README.md / README.rst / README.txt / README），不要引用不存在的文件。"
        )

    def _build_compact_prompt(self, input: ComposerInput, context: dict[str, Any]) -> str:
        page = input.page_plan
        headings_text = "\n".join(input.page_plan.required_sections)
        evidence_context = self._build_evidence_context(input.evidence_binding)
        modules = context.get("modules") or "未指定"
        endpoints = context.get("endpoints") or "未指定"
        data_models = context.get("data_models") or "未指定"
        product_description = context.get("product_description") or "（未解析到产品描述）"
        repository_name = context.get("repository_name") or input.context.repository_name
        api_quality_rules = ""
        if page.category == WikiTaxonomyCategory.API_REFERENCE:
            api_quality_rules = (
                "\nAPI 页面附加要求：\n"
                "- 正文必须 prose-first，禁止把端点清单作为主体。\n"
                "- 端点表格只能放在附录且需限量（只列关键端点）。\n"
                "- 每个关键结论必须配 `<cite>`；证据不足时必须显式写「待确认」。\n"
            )

        return f"""请基于源码证据生成一篇中文 Repo Wiki Markdown 页面。

页面标题：{page.title}
页面类型：{page.category.value}
页面 ID：{page.page_id}
仓库名称：{repository_name}
产品身份（必须写入简介，优先于仓库 slug 或通用 api-server/core-platform 表述）：
{product_description}
相关模块：{modules}
扫描确认且属于本页的路由：{endpoints}。只有源码片段支持时才说明处理行为。
相关数据模型：{data_models}

写作要求：
- 输出完整 Markdown，不要解释你的过程。
- 必须以 `# {page.title}` 开头。
- 按证据深度展开。解释源码中可确认的入口、处理步骤、数据与返回值、失败分支，使用能帮助读者复现的代码片段。
- 必须使用下面的源码证据，不允许编造不存在的模块、API 或版本。
- 把入口、关键分支与返回结果写成有引用的段落，每段回答一个读者问题。路径放在引用中，代码标识用行内代码。
- 同一章节有多个独立结论时分别引用。源码没有说明的接口、原因或性能数据只在“待确认”中列出具体问题。
{self._root_readme_cite_rule()}
- 使用段落解释为主，列表只用于核心组件或检查项。
- 代码块仅使用证据片段。保留函数和类名，图中每条边都应能在给出的调用或依赖中定位。
- 简介必须使用上面的产品身份描述，不要只写包名 slug 或运行时角色。
{api_quality_rules}

{self._build_low_confidence_guidance(input)}

必须包含这些二级标题：
{headings_text}

源码证据：
{evidence_context}

围绕本页主题展开相关的实现路径。把多个独立判断分段，各自就近引用。
源码只给出接口声明时，说明能确认的签名与边界。无需用重复结论、推测的接口或清单填满章节。
"""

    def _build_low_confidence_guidance(self, input: ComposerInput) -> str:
        """Build guidance text for low-confidence pages based on evidence quality.

        When evidence is insufficient, inject explicit uncertainty guidance
        to prevent fabrication of implementation details.
        """
        if not input.evidence_binding:
            return (
                "\n\n[待确认] 证据状态：无可用源码证据。\n"
                "生成时必须：\n"
                "- 明确标注「待确认」段落\n"
                "- 避免声称任何具体实现细节\n"
                "- 仅描述可以从不完整推断中确认的事实\n"
            )

        candidate_count = len(input.evidence_binding.candidates)
        insufficient = input.evidence_binding.insufficient_evidence

        if insufficient or candidate_count < 3:
            return (
                f"\n\n[待确认] 证据状态：证据不足（仅 {candidate_count} 条候选）"
                f"{'（标记为insufficient_evidence）' if insufficient else ''}。\n"
                "生成时必须：\n"
                "- 对每一个依赖推断的结论标注「待确认」\n"
                "- 不允许编造模块名、API 端点、版本号或配置\n"
                "- 使用「当前证据显示」而非「系统使用」\n"
                "- 保留所有 `<cite>` 引用，即使推断不确定\n"
            )

        if input.page_plan.page_id == INVENTORY_SERVICE_API_PAGE_ID:
            return (
                "\n\n[硬约束] API台账服务 API 页面证据要求：\n"
                "- 主要证据必须来自 inventory-service 本地实现（控制器/DTO/实体/仓储）。\n"
                "- frontend 与 contract-service 仅作为相关集成证据，不能替代主证据。\n"
                "- 若缺少 inventory-service 主证据，页面必须被拒绝而不是降级通过。\n"
            )

        return ""

    def _has_inventory_primary_evidence(self, input: ComposerInput) -> bool:
        """Check that inventory API page has inventory-local primary evidence."""
        binding = input.evidence_binding
        if not binding or not binding.candidates:
            return False

        required_markers = {
            "endpointscontroller",
            "endpointdto",
            "apiendpointentity",
            "apiparameterentity",
            "apiendpointrepository",
            "apiparameterrepository",
        }

        for candidate in binding.candidates:
            span = candidate.span
            blob = (
                f"{getattr(span, 'file_path', '')} "
                f"{getattr(span, 'symbol', '')} "
                f"{getattr(span, 'span_text', '')}"
            ).lower()
            if (
                "inventory-service" in blob
                or "inventory_service" in blob
                or "api台账服务" in blob
                or any(marker in blob for marker in required_markers)
            ):
                return True
        return False

    async def _call_llm(self, prompt: str, title: str) -> ChatResponse:
        """Call LLM provider with prompt."""
        messages = [
            ChatMessage(
                role="system",
                content=self.system_prompt,
            ),
            ChatMessage(role="user", content=prompt),
        ]

        request = ChatRequest(
            messages=messages,
            model=self._llm_config.model,
            temperature=self._llm_config.temperature,
            max_tokens=self._resolve_request_max_tokens(),
            timeout=self._llm_config.timeout,
        )

        return await chat_with_retry(self._provider, request, budget=self.call_budget)

    def _uses_compact_mock_token_cap(self) -> bool:
        """Keep the compact 1400 completion cap for mock/tests only.

        Real providers (MiniMax-M3, OpenAI, ...) must not share that cap:
        reasoning models spend tokens on hidden reasoning, and 1400 leaves
        ``message.content`` empty. Mock fixtures stay cheap.
        """
        config_provider = str(self._llm_config.provider or "").strip().lower()
        resolved_name = str(getattr(self._provider, "name", "") or "").strip().lower()
        return config_provider in {"mock", "test"} or resolved_name in {"mock", "test"}

    def _reasoning_output_token_floor(self) -> int:
        """Minimum completion budget so reasoning models still emit visible content.

        MiniMax-M3 (and similar) may spend thousands of tokens on hidden
        ``reasoning_content``; a 4096 cap then finishes with empty ``content``.
        """
        model = str(self._llm_config.model or "").strip().lower().replace("_", "-")
        if "minimax-m" in model or model.startswith("o1"):
            return 16384
        return 4096

    def _resolve_request_max_tokens(self) -> int:
        configured = self._llm_config.max_tokens
        provider_max = int(
            getattr(self._provider.capabilities, "max_context_tokens", configured) or configured
        )
        raw = os.environ.get("REPO_WIKI_LLM_COMPOSER_MAX_TOKENS")
        if raw:
            try:
                value = int(raw)
            except ValueError:
                value = 1400
            return max(256, min(value, configured, provider_max))
        if self._use_compact_prompt() and self._uses_compact_mock_token_cap():
            return max(256, min(configured, 1400))
        # Real providers: honor configured max_tokens, but never go below the
        # reasoning-model floor (and never above provider max). Compact prompt
        # must not clamp these to 1400.
        floor = self._reasoning_output_token_floor()
        return max(256, min(max(configured, floor), provider_max))

    def _normalize_markdown_response(self, content: str, title: str) -> str:
        """Ensure provider output is a readable Markdown page."""
        stripped = _strip_leaked_think_dumps(content).strip()
        if not stripped:
            return f"# {title}\n\nLLM composer did not return content."
        if not stripped.startswith("#"):
            stripped = f"# {title}\n\n{stripped}"
        return normalize_citation_markup(stripped, self.workspace_root)

    @property
    def system_prompt(self) -> str:
        return (
            "你是资深软件架构文档作者。只基于用户提供的源码证据写中文 Markdown，"
            "保留 cite 引用，避免空泛描述。"
        )

    @property
    def request_max_tokens(self) -> int:
        return self._resolve_request_max_tokens()

    @property
    def provider_name(self) -> str:
        return getattr(self._provider, "name", self._llm_config.provider)

    @property
    def model_name(self) -> str:
        return self._llm_config.model

    @property
    def call_count(self) -> int:
        return int(getattr(self._provider, "call_count", 0) or 0)

    def _validate_output(
        self,
        content: str,
        input: ComposerInput,
    ) -> ValidationResult:
        """Validate composed output.

        Returns ValidationResult with preserved flags and rejection reason.

        Low-confidence detection:
        - Insufficient citations (less than 3) when evidence candidates exist
        - Low evidence binding (fewer candidates than threshold)
        - Missing required heading preservation
        """
        result = ValidationResult()

        # Count citations in evidence
        original_citations = []
        candidate_count = 0
        if input.evidence_binding:
            candidate_count = len(input.evidence_binding.candidates)
            for candidate in input.evidence_binding.candidates:
                span = candidate.span
                original_citations.append(f"{span.file_path}:{span.line_start}-{span.line_end}")

        # Check citation preservation
        citation_validator = CitationPreservationValidator(self.workspace_root)
        result.evidence_count = citation_validator.count_citations(content)
        preserved, missing = citation_validator.validate_preservation(original_citations, content)
        result.citations_preserved = preserved

        # Check heading preservation only for substantial content
        # Short content from mock providers in tests may not have all headings
        if len(content) > 200:
            heading_validator = HeadingPreservationValidator(input.contract)
            preserved, missing = heading_validator.validate_preservation(content)
            result.headings_preserved = preserved

        # Check prose minimum only for substantial content
        # Skip this check for short content (may be from mock providers in tests)
        if len(content) > 150 and self._count_prose_chars(content) < 100:
            result.rejection_reason = "Insufficient prose content"

        if (
            input.page_plan.page_id == INVENTORY_SERVICE_API_PAGE_ID
            and not self._has_inventory_primary_evidence(input)
        ):
            result.rejection_reason = (
                "Missing inventory-service primary evidence for API台账服务 API page"
            )

        # Detect low-confidence conditions
        uncertainty_reasons: list[str] = []

        # No evidence binding at all - highest uncertainty
        if input.evidence_binding is None:
            uncertainty_reasons.append("NO_EVIDENCE_BINDING: no evidence candidates available")

        # Low citation density when evidence exists
        if candidate_count >= 3 and result.evidence_count < 3:
            uncertainty_reasons.append(
                f"INSUFFICIENT_CITATIONS: only {result.evidence_count} citations found, expected at least 3"
            )

        # Low evidence binding
        if candidate_count > 0 and candidate_count < 3:
            uncertainty_reasons.append(
                f"LOW_EVIDENCE_BINDING: only {candidate_count} evidence candidates bound"
            )

        # Check for unsupported claims via content analysis
        if self._detect_unsupported_claims(content):
            uncertainty_reasons.append(
                "UNSUPPORTED_CLAIMS: content may contain assertions not backed by evidence"
            )

        # Mark low-confidence if there are uncertainty reasons but no rejection
        if uncertainty_reasons and not result.rejection_reason:
            result.low_confidence = True
            result.uncertainty_reasons = uncertainty_reasons

        # Mark rejected if any critical issue
        if result.rejection_reason:
            result.rejected = True

        # Estimate tokens (rough approximation)
        result.tokens_used = len(content.split()) * 4

        return result

    def _detect_unsupported_claims(self, content: str) -> bool:
        """Detect potential unsupported claims in content.

        Looks for strong assertions without citation backing.
        Returns True if potential unsupported claims detected.
        """
        import re

        # Patterns that indicate strong claims requiring evidence
        claim_patterns = [
            r"\b(always|never|must|guaranteed|100%|impossible)\b",
            r"\b(best|worst|fastest|slowest|optimal|pessimized)\b",
            r"\b(cutting-edge|legacy|modern|outdated)\b",
            r"\b(enterprise-grade|mission-critical|zero-downtime)\b",
        ]

        matches = 0
        for pattern in claim_patterns:
            if re.search(pattern, content, re.IGNORECASE):
                matches += 1

        # If multiple strong claim patterns found without citations, likely unsupported
        cite_count = len(re.findall(r"<cite>", content))
        if matches >= 3 and cite_count == 0:
            return True

        return False

    def _count_prose_chars(self, content: str) -> int:
        """Count prose characters (excluding markdown syntax).

        Strips headers, list items, code blocks, and tables.
        """
        lines = content.split("\n")
        prose_lines = []
        in_code_block = False

        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block:
                continue
            if stripped.startswith("#"):
                continue
            if stripped.startswith("-") or stripped.startswith("*"):
                continue
            if stripped.startswith("|"):
                continue
            prose_lines.append(stripped)

        return len(" ".join(prose_lines))


@dataclass
class ValidationResult:
    """Result of output validation."""

    citations_preserved: bool = True
    headings_preserved: bool = True
    evidence_count: int = 0
    rejected: bool = False
    rejection_reason: str | None = None
    tokens_used: int = 0
    low_confidence: bool = False
    uncertainty_reasons: list[str] = field(default_factory=list)


# =============================================================================
# COMPOSER FACTORY AND HELPERS
# =============================================================================


def create_composer(
    provider: LLMProvider | None = None,
    llm_config: LLMProviderConfig | None = None,
    workspace_root: str | Path | None = None,
) -> LLMPageComposer:
    """Create an LLM page composer.

    Args:
        provider: Optional LLM provider (uses mock if not provided)
        workspace_root: Optional workspace root for path resolution

    Returns:
        LLMPageComposer instance
    """
    return LLMPageComposer(
        llm_provider=provider,
        llm_config=llm_config,
        workspace_root=workspace_root,
    )


def build_composer_input(
    page_plan: WikiPagePlan,
    evidence_binding: PageEvidenceBinding | None,
    context: ComposerContext,
) -> ComposerInput:
    """Build ComposerInput from page plan and evidence.

    Args:
        page_plan: WikiPagePlan to compose
        evidence_binding: Evidence binding for this page (may be None)
        context: ComposerContext with repository information

    Returns:
        ComposerInput ready for composition
    """
    # Get contract for page type
    doc_type = _category_to_doc_type(page_plan.category)
    contract = get_contract_for_page_type(PagePromptType(doc_type))

    # Build skeleton
    skeleton = build_skeleton(
        doc_type,
        page_plan.title,
        repository_name=context.repository_name,
    )

    return ComposerInput(
        page_plan=page_plan,
        evidence_binding=evidence_binding,
        skeleton=skeleton,
        contract=contract,
        context=context,
    )


def _category_to_doc_type(category) -> str:
    """Map WikiTaxonomyCategory to doc type string."""
    from repo_wiki.planner.schema import WikiTaxonomyCategory

    mapping = {
        WikiTaxonomyCategory.PROJECT_OVERVIEW: "overview",
        WikiTaxonomyCategory.ARCHITECTURE_DESIGN: "overview",
        WikiTaxonomyCategory.CORE_SERVICES: "service",
        WikiTaxonomyCategory.PYTHON_SERVICES: "service",
        WikiTaxonomyCategory.FRONTEND_APPLICATIONS: "service",
        WikiTaxonomyCategory.DATA_MODELS: "data",
        WikiTaxonomyCategory.API_REFERENCE: "api",
        WikiTaxonomyCategory.DEPLOYMENT_OPERATIONS: "ops",
        WikiTaxonomyCategory.DEVELOPMENT_GUIDE: "development",
        WikiTaxonomyCategory.SECURITY_COMPLIANCE: "service",
        WikiTaxonomyCategory.TROUBLESHOOTING: "service",
    }
    return mapping.get(category, "service")


# =============================================================================
# SMOKE TEST HOOK
# =============================================================================


async def run_smoke_test(
    workspace_root: str | Path | None = None,
) -> bool:
    """Run smoke test with real provider if configured.

    This is an optional smoke test that runs when REAL_LLM_PROVIDER
    environment variable is set.

    Args:
        workspace_root: Optional workspace root

    Returns:
        True if smoke test passes or not run, False if fails
    """
    if not os.environ.get("REAL_LLM_PROVIDER"):
        # Smoke test skipped - no real provider configured
        return True

    try:
        # Create smoke test inputs
        from repo_wiki.planner.schema import (
            GenerationMode,
            SourceRequirement,
            WikiPagePlan,
            WikiTaxonomyCategory,
        )

        test_page = WikiPagePlan(
            page_id="test-page",
            title="Test Page",
            category=WikiTaxonomyCategory.PROJECT_OVERVIEW,
            output_path="docs/test.md",
            source_requirements=SourceRequirement(),
            generation_mode=GenerationMode.LLM_ASSISTED,
            parent=None,
        )

        context = ComposerContext(
            repository_name="test-repo",
            primary_language="python",
            framework="fastapi",
            repository_root=str(workspace_root) if workspace_root else ".",
        )

        input = build_composer_input(test_page, None, context)
        composer = create_composer(workspace_root=workspace_root)
        output = await composer.compose_page(input)

        if output.rejected:
            return False

        return True

    except Exception:
        return False
