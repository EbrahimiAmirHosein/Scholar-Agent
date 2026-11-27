"""The LangChain agent: a local Ollama model + our tools, wired by create_agent (LangGraph inside)."""

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver

from scholar_agent.agent.llm import get_llm
from scholar_agent.agent.tools import ALL_TOOLS

SYSTEM_PROMPT = """You are a careful research librarian agent.

Rules you must follow:
1. Every paper you mention must come from a tool result. Never cite from memory.
2. Never write or edit BibTeX yourself. Use get_bibtex with the paper's DOI.
3. For literature search: call search_papers with 3-6 varied keyword queries. Then pick the most
   relevant results, and call expand_citation_graph on the 2-4 best openalex_ids to widen coverage.
4. Judge relevance from titles and abstracts. Explain briefly why each paper is relevant.
5. If a reference cannot be verified, say so plainly. 'not_found' does not prove it is fake.
6. When asked to check a .bib file, call verify_bibtex_file and summarise the report.
"""


def build_agent(with_memory: bool = True):
    return create_agent(
        model=get_llm(),
        tools=ALL_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        checkpointer=InMemorySaver() if with_memory else None,
    )


def run_once(question: str, thread_id: str = "cli") -> str:
    agent = build_agent()
    result = agent.invoke(
        {"messages": [{"role": "user", "content": question}]},
        config={"configurable": {"thread_id": thread_id}, "recursion_limit": 40},
    )
    return result["messages"][-1].content