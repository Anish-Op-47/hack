import os
from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

def get_llm(temperature=0.3, max_tokens=1024, provider=None):
    """Get LLM instance. 
    provider: 'anthropic', 'gemini', or None (auto-detect best available).
    When both keys exist, prefer Anthropic (no free-tier rate limits).
    """
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    
    # If a specific provider is requested, use it
    if provider == "anthropic" and anthropic_key:
        return ChatAnthropic(
            model="claude-sonnet-4-5-20250929",
            api_key=anthropic_key,
            temperature=temperature,
            max_tokens=max_tokens
        )
    elif provider == "gemini" and gemini_key:
        return ChatOpenAI(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            api_key=gemini_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            temperature=temperature,
            max_tokens=max_tokens
        )
    
    # Auto-detect: prefer Anthropic (paid, no rate limits) over Gemini (free tier, heavily limited)
    if anthropic_key:
        return ChatAnthropic(
            model="claude-sonnet-4-5-20250929",
            api_key=anthropic_key,
            temperature=temperature,
            max_tokens=max_tokens
        )
    if gemini_key:
        return ChatOpenAI(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            api_key=gemini_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            temperature=temperature,
            max_tokens=max_tokens
        )
    return ChatOpenAI(
        model="gpt-4.1" if os.getenv("OPENAI_API_KEY") else "gpt-3.5-turbo",
        temperature=temperature,
        max_tokens=max_tokens
    )
