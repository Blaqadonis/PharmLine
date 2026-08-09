"""
AgentState schema (§5).

Generic ordering-agent state shape — nothing pharmacy-specific here. The
`role` values ("customer"/"pharmacist") are the one domain-flavored label;
in another industry this might be "customer"/"staff".
"""
from operator import add
from typing import Annotated, Literal, Optional, TypedDict

from langchain_core.messages import AnyMessage


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add]
    customer_number: str
    role: Literal["customer", "pharmacist"]
    current_order: list[dict]
    escalated: bool
    escalation_reason: Optional[str]
    date: str
