from scholar_agent.agent.graph import build_agent

agent = build_agent()
for step in agent.stream(
    {"messages": [{"role": "user", "content": "Find 8 papers on tile selection for weakly supervised "
                                              "mutation prediction from whole-slide images, with BibTeX."}]},
    config={"configurable": {"thread_id": "t1"}, "recursion_limit": 40},
    stream_mode="values",
):
    step["messages"][-1].pretty_print()