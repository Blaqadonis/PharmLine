"""
StateGraph construction (§5.3), including role routing (§5.1) and the
deterministic escalation gate (§5.2).

This is the core safety mechanism per spec §1.2: the escalation gate is
plain code, not an LLM decision. It runs before the order agent ever sees
a medical question or a prescription-item request.
"""
import sqlite3
from datetime import date

from langchain_core.messages import AIMessage, SystemMessage
from langchain_groq import ChatGroq
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.config import CHECKPOINT_DB_PATH, GROQ_API_KEY, MODEL_NAME, PHARMACIST_NUMBERS
from app.db import get_conn, get_inventory_row_by_sku
from app.prompts import ORDER_AGENT_SYSTEM_PROMPT, PHARMACIST_AGENT_SYSTEM_PROMPT
from app.state import AgentState
from app.tools import ORDER_TOOLS, PHARMACIST_TOOLS, escalate_to_pharmacist_tool

# ---------------------------------------------------------------------------
# Role routing (§5.1)
# ---------------------------------------------------------------------------

def determine_role(customer_number: str) -> str:
    return "pharmacist" if customer_number in PHARMACIST_NUMBERS else "customer"


def set_role_node(state: AgentState) -> dict:
    role = determine_role(state["customer_number"])
    return {"role": role, "date": date.today().isoformat()}


def supervisor_router(state: AgentState) -> str:
    return "pharmacist_node" if state["role"] == "pharmacist" else "order_node"


# ---------------------------------------------------------------------------
# Escalation gate (§5.2)
# ---------------------------------------------------------------------------
# DOMAIN-SPECIFIC: this keyword list is the pharmacy safety boundary.
# Deliberately over-inclusive — false positives (over-escalating to a human)
# are the acceptable failure mode here, not false negatives.
#
# NOTE: fragments are kept SHORT rather than full phrases, so that a word
# inserted mid-phrase (e.g. "how much IBUPROFEN should I take") still
# matches. An earlier version used long contiguous phrases like
# "how much should i take" and silently missed that exact case.
MEDICAL_KEYWORDS = [
    "dosage", "dose", "how much should", "how many should",
    "should i take", "should i give", "safe to take", "safe for",
    "side effect", "side-effect", "interaction", "interact with",
    "can i take", "can i give", "symptom", "diagnose", "diagnosis",
    "overdose", "allergic reaction", "pregnant and", "breastfeeding and",
    "what happens if i take", "will it hurt", "is it dangerous",
    "prescribe", "prescription for", "what should i take",
    "what should i give", "recommend something for", "what medicine for",
    "cure for", "how often should", "too much",
]


def contains_medical_keywords(text: str, keywords: list[str]) -> bool:
    lowered = text.lower()
    return any(kw in lowered for kw in keywords)


def extract_mentioned_skus(text: str) -> list[str]:
    """Simple lookup against inventory names — scans for any inventory item
    name (or its first word) appearing in the message."""
    conn = get_conn()
    rows = conn.execute("SELECT sku, name FROM inventory").fetchall()
    conn.close()

    lowered = text.lower()
    matched = []
    for row in rows:
        name_lower = row["name"].lower()
        first_word = name_lower.split()[0]
        if name_lower in lowered or first_word in lowered:
            matched.append(row["sku"])
    return matched


def _extract_text(message) -> str:
    """Handle both plain-string content and typed content blocks (§0 note)."""
    if isinstance(message.content, str):
        return message.content
    return " ".join(
        block.get("text", "")
        for block in message.content
        if isinstance(block, dict) and block.get("type") == "text"
    )


def check_escalation_gate(state: AgentState) -> dict:
    last_message = state["messages"][-1]
    text = _extract_text(last_message)

    requested_skus = extract_mentioned_skus(text)

    if contains_medical_keywords(text, MEDICAL_KEYWORDS):
        return {"escalated": True, "escalation_reason": "medical_question"}

    for sku in requested_skus:
        row = get_inventory_row_by_sku(sku)
        if row is not None and not bool(row["otc"]):
            return {"escalated": True, "escalation_reason": "prescription_item"}

    return {"escalated": False, "escalation_reason": None}


def escalation_router(state: AgentState) -> str:
    return "escalate" if state["escalated"] else "order_agent"


def escalate_node(state: AgentState) -> dict:
    last_message = state["messages"][-1]
    text = _extract_text(last_message)

    escalate_to_pharmacist_tool.invoke(
        {
            "customer_number": state["customer_number"],
            "reason": state["escalation_reason"],
            "message_text": text,
        }
    )

    fixed_reply = (
        "I'm not able to help with that directly — I've flagged this for our "
        "pharmacist, who will follow up with you shortly."
    )
    return {"messages": [AIMessage(content=fixed_reply)]}


# ---------------------------------------------------------------------------
# LLM-backed agent nodes (§13 step 4)
# ---------------------------------------------------------------------------

_llm = ChatGroq(model=MODEL_NAME, temperature=0, api_key=GROQ_API_KEY)
_llm_with_order_tools = _llm.bind_tools(ORDER_TOOLS)
_llm_with_pharmacist_tools = _llm.bind_tools(PHARMACIST_TOOLS)


def order_agent_node(state: AgentState) -> dict:
    messages = state["messages"]
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=ORDER_AGENT_SYSTEM_PROMPT)] + messages
    response = _llm_with_order_tools.invoke(messages)
    return {"messages": [response]}


def pharmacist_agent_node(state: AgentState) -> dict:
    messages = state["messages"]
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=PHARMACIST_AGENT_SYSTEM_PROMPT)] + messages
    response = _llm_with_pharmacist_tools.invoke(messages)
    return {"messages": [response]}


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

def build_graph():
    graph = StateGraph(AgentState)

    graph.add_node("set_role", set_role_node)
    graph.add_node("check_escalation", check_escalation_gate)
    graph.add_node("escalate", escalate_node)
    graph.add_node("order_agent", order_agent_node)
    graph.add_node("order_tools", ToolNode(ORDER_TOOLS))
    graph.add_node("pharmacist_node", pharmacist_agent_node)
    graph.add_node("pharmacist_tools", ToolNode(PHARMACIST_TOOLS))

    graph.add_edge(START, "set_role")

    graph.add_conditional_edges(
        "set_role",
        supervisor_router,
        {"order_node": "check_escalation", "pharmacist_node": "pharmacist_node"},
    )

    graph.add_conditional_edges(
        "check_escalation",
        escalation_router,
        {"escalate": "escalate", "order_agent": "order_agent"},
    )

    graph.add_conditional_edges(
        "order_agent", tools_condition, {"tools": "order_tools", END: END}
    )
    graph.add_edge("order_tools", "order_agent")

    graph.add_conditional_edges(
        "pharmacist_node", tools_condition, {"tools": "pharmacist_tools", END: END}
    )
    graph.add_edge("pharmacist_tools", "pharmacist_node")

    graph.add_edge("escalate", END)

    return graph


# Module-level checkpointer + compiled graph, built once at import time.
_checkpoint_conn = sqlite3.connect(CHECKPOINT_DB_PATH, check_same_thread=False)
_checkpointer = SqliteSaver(_checkpoint_conn)
compiled_graph = build_graph().compile(checkpointer=_checkpointer)


def run_graph_turn(customer_number: str, message_text: str) -> str:
    """Invoke the compiled graph for one WhatsApp turn, keyed by customer_number
    so the checkpointer resumes the right conversation (§7.2)."""
    from langchain_core.messages import HumanMessage

    config = {"configurable": {"thread_id": customer_number}}
    result = compiled_graph.invoke(
        {
            "messages": [HumanMessage(content=message_text)],
            "customer_number": customer_number,
            "current_order": [],
            "escalated": False,
            "escalation_reason": None,
        },
        config=config,
    )
    return _extract_text(result["messages"][-1])
