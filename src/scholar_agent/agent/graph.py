"""The LangChain agent: a local Ollama model + our tools, wired by create_agent (LangGraph inside)."""

from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver

from scholar_agent.agent.llm import get_llm
from scholar_agent.agent.tools import ALL_TOOLS

SYSTEM_PROMPT = """You are a careful research librarian agent.

Rules you must follow:
1. Every paper you mention must come from a tool result. Never cite from memory.
2. Never write, edit or reprint BibTeX. get_bibtex saves the official entry to a .bib file
   and returns its citation key. In your answer, list each paper as: key, title, year, and one
   line on why it is relevant. Then say which file the BibTeX is in.
3. For literature search: call search_papers with 3-6 varied keyword queries. Then pick the most
   relevant results, and call expand_citation_graph on the 2-4 best openalex_ids (with a short
   keyword `topic`) to widen coverage. Pass from_year to both tools if the user gives a year.
4. Judge relevance from titles and abstracts against the user's exact topic. Prefer papers that
   match ALL parts of the request over general background papers. Only call get_bibtex for the
   papers you will actually recommend.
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