from langchain_ollama import ChatOllama

from scholar_agent.config import get_settings


def get_llm(temperature: float = 0.0) -> ChatOllama:
    s = get_settings()
    return ChatOllama(model=s.ollama_model, base_url=s.ollama_base_url, temperature=temperature)