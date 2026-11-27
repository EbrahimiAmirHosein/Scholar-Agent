"""Use the LLM for what it is good at: turning an abstract into focused search queries."""

from pydantic import BaseModel, Field

from scholar_agent.agent.llm import get_llm


class QueryPlan(BaseModel):
    concepts: list[str] = Field(description="3-8 core research concepts in the text")
    queries: list[str] = Field(description="4-8 short keyword search queries (3-8 words each), "
                                           "covering the concepts and their combinations")


PROMPT = """You help a researcher find literature. Read the text below and extract its core
research concepts, then write short keyword queries suitable for a scholarly search engine.
Use technical terms and common synonyms. Do not invent paper titles or authors.

TEXT:
{text}"""


def expand_queries(text: str) -> QueryPlan:
    llm = get_llm().with_structured_output(QueryPlan)
    plan = llm.invoke(PROMPT.format(text=text))
    # Always keep a plain fallback query so a weak model can't return nothing.
    if not plan.queries:
        plan.queries = [" ".join(text.split()[:12])]
    return plan