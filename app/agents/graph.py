"""LangGraph state machine that wires the agent nodes together."""

from __future__ import annotations

from collections.abc import Hashable
from functools import partial

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.nodes.executor import executor_node
from app.agents.nodes.faithfulness import faithfulness_node
from app.agents.nodes.generate import generate_node, refuse_node
from app.agents.nodes.guardrail import guardrail_node
from app.agents.nodes.intent import IntentClassifier
from app.agents.nodes.memory import memory_node
from app.agents.nodes.planner import Planner, planner_node
from app.agents.nodes.retrieval import retrieval_node
from app.agents.nodes.router import intent_node, router_node
from app.agents.state import AgentState
from app.config.settings import Settings
from app.core.enums import QueryComplexity, RetrievalStrategy
from app.core.exceptions import InvalidRequestError
from app.guardrails.hallucination import FaithfulnessChecker
from app.memory.summarizer import ConversationSummarizer
from app.providers.base import LLMProvider
from app.retrieval.adaptive import AdaptiveRouter
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.query_rewrite import QueryRewriter
from app.retrieval.reranker import DocumentReranker
from app.retrieval.self_rag import SelfRAGLoop
from app.schemas.agent import ComplexityResult
from app.tools.registry import ToolRegistry


def _route_after_complexity(state: AgentState) -> str:
    strategy = state.get("strategy") or RetrievalStrategy.SINGLE
    mapping = {
        RetrievalStrategy.DIRECT: "generate_answer",
        RetrievalStrategy.REFUSE: "refuse_answer",
        RetrievalStrategy.SINGLE: "retrieve_docs",
        RetrievalStrategy.MULTI: "retrieve_docs",
        RetrievalStrategy.AGENT: "plan_tasks",
    }
    return mapping[strategy]


def _route_policy(state: AgentState) -> str:
    """The recoverable graph cannot reach any business tool, even after replay."""
    strategy = state.get("strategy")
    if strategy in {RetrievalStrategy.SINGLE, RetrievalStrategy.MULTI}:
        return "retrieve_docs"
    if strategy == RetrievalStrategy.REFUSE:
        return "refuse_answer"
    raise InvalidRequestError("可恢复任务仅支持政策检索；订单、物流及写操作请使用原聊天接口。")


async def _fixed_policy_route(state: AgentState, *, strategy: RetrievalStrategy) -> dict:
    """Evaluation baseline: retain intent classification, skip adaptive routing cost."""
    complexity = ComplexityResult(
        complexity=(
            QueryComplexity.SINGLE_HOP
            if strategy == RetrievalStrategy.SINGLE
            else QueryComplexity.MULTI_HOP
        ),
        strategy=strategy,
        confidence=1.0,
        rationale="fixed_policy_evaluation",
    )
    return {
        "complexity": complexity,
        "strategy": strategy,
        "query_complexity": complexity.complexity,
    }


def build_graph(
    *,
    llm: LLMProvider,
    settings: Settings,
    retriever: HybridRetriever,
    reranker: DocumentReranker,
    registry: ToolRegistry,
    checkpointer: BaseCheckpointSaver | None = None,
    policy_only: bool = False,
    fixed_policy_strategy: RetrievalStrategy | None = None,
) -> CompiledStateGraph:
    if fixed_policy_strategy is not None and (
        not policy_only
        or fixed_policy_strategy not in {RetrievalStrategy.SINGLE, RetrievalStrategy.MULTI}
    ):
        raise ValueError("Fixed strategies are restricted to SINGLE/MULTI policy-only evaluation")
    classifier = IntentClassifier(llm)
    adaptive = AdaptiveRouter(llm)
    rewriter = QueryRewriter(llm)
    self_rag = SelfRAGLoop(retriever, reranker, rewriter, llm, settings)
    planner = Planner(llm, registry)
    checker = FaithfulnessChecker(llm)
    summarizer = ConversationSummarizer(llm)

    graph = StateGraph(AgentState)
    graph.add_node("apply_guardrail", guardrail_node)
    graph.add_node("classify_intent", partial(intent_node, classifier=classifier))
    graph.add_node(
        "route_complexity",
        partial(_fixed_policy_route, strategy=fixed_policy_strategy)
        if fixed_policy_strategy is not None
        else partial(router_node, router=adaptive),
    )
    graph.add_node(
        "retrieve_docs",
        partial(
            retrieval_node,
            retriever=retriever,
            reranker=reranker,
            rewriter=rewriter,
            self_rag=self_rag,
            settings=settings,
        ),
    )
    if not policy_only:
        graph.add_node("plan_tasks", partial(planner_node, planner=planner))
        graph.add_node(
            "execute_tools", partial(executor_node, registry=registry, settings=settings)
        )
    graph.add_node("generate_answer", partial(generate_node, llm=llm))
    graph.add_node("refuse_answer", refuse_node)
    graph.add_node("check_faithfulness", partial(faithfulness_node, checker=checker, llm=llm))
    graph.add_node("compact_memory", partial(memory_node, settings=settings, summarizer=summarizer))

    def _after_guardrail(state: AgentState) -> str:
        return "refuse_answer" if state.get("refused") else "classify_intent"

    graph.add_edge(START, "apply_guardrail")
    graph.add_conditional_edges(
        "apply_guardrail",
        _after_guardrail,
        {"refuse_answer": "refuse_answer", "classify_intent": "classify_intent"},
    )
    graph.add_edge("classify_intent", "route_complexity")
    destinations: dict[Hashable, str] = {
        "retrieve_docs": "retrieve_docs",
        "refuse_answer": "refuse_answer",
    }
    if not policy_only:
        destinations.update(
            {
                "generate_answer": "generate_answer",
                "plan_tasks": "plan_tasks",
            }
        )
    graph.add_conditional_edges(
        "route_complexity", _route_policy if policy_only else _route_after_complexity, destinations
    )
    graph.add_edge("retrieve_docs", "generate_answer")
    if not policy_only:
        graph.add_edge("plan_tasks", "execute_tools")
        graph.add_edge("execute_tools", "generate_answer")
    graph.add_edge("generate_answer", "check_faithfulness")
    graph.add_edge("refuse_answer", "compact_memory")
    graph.add_edge("check_faithfulness", "compact_memory")
    graph.add_edge("compact_memory", END)
    return graph.compile(checkpointer=checkpointer)
