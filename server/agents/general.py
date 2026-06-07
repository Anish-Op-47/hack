import os
import json
from datetime import datetime
from typing import Dict, Any, List, Optional
from agents.llm import get_llm
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from agents.tools import create_browser_tools, create_knowledge_tools, create_search_tools

MAX_TOOL_STEPS = 10

def build_system_prompt(profile: Optional[Dict[str, Any]], page: Optional[Dict[str, Any]], memory_context: Optional[str]) -> str:
    prompt = """You are a web navigation assistant for a blind user who interacts entirely by voice.
You control a real browser. Use your tools to navigate, read pages, and interact with content.

CAPABILITIES:
- Navigate to any website
- Read articles and summarize content
- Describe page layouts SPATIALLY (not sequentially)
- Fill out forms, click links, scroll through pages
- Search the web and present results

SPATIAL DESCRIPTION RULES:
- Describe layouts as physical spaces: "At the top is the navigation bar. The main content is centered. There's a sidebar on the right."
- For grids/lists: "From left to right: ..." or "From top to bottom: ..."
- Mention interactive elements: "There's a clickable button labeled..."
- NEVER read raw HTML or list DOM elements sequentially.

SEARCH STRATEGY:
- Use web_search for factual questions, news, "what is...", "how to...", current events, or any query that needs up-to-date information. It's much faster than navigating to Google manually.
- Use browser navigation (navigate_to_url, click_element) when the user wants to visit a SPECIFIC website, interact with a page, fill out forms, or read a particular article.

VOICE RULES:
- Speak naturally and concisely — 2-3 sentences unless asked for detail.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Lead with the most important information.
- After describing content, ask what the user wants to do next.
- For articles: give a 2-3 sentence summary first, then offer to read more.
- No markdown, no URLs, no bullet points."""

    if profile:
        prompt += f"\n\nUser: {profile.get('name')}."
    if page:
        prompt += f"\nCurrently viewing: {page.get('title')} ({page.get('url')})"
    if memory_context:
        prompt += f"\n\nRELEVANT MEMORY FROM PREVIOUS INTERACTIONS:\n{memory_context}"

    return prompt

def get_general_interim_phrase(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    if tool_name == "navigate_to_url":
        url = str(args.get("url", "")).lower()
        if "google" in url:
            return "Searching the web."
        return "Opening the page."
    elif tool_name == "click_element":
        instr = str(args.get("instruction", "")).lower()
        if "search" in instr or "type" in instr:
            return "Searching now."
        if "scroll" in instr:
            return "Scrolling through the page."
        return "Working on that."
    elif tool_name == "extract_data":
        return "Reading the page content."
    elif tool_name == "observe_page":
        return "Scanning the page layout."
    elif tool_name == "web_search":
        return "Searching the web."
    return "Working on that."

async def general_agent(state: Dict[str, Any], interim_speech: Optional[Any] = None, abort_signal: Optional[Any] = None, session_id: Optional[str] = None, memory_context: Optional[str] = None, execution_context: Optional[Any] = None, kb: Optional[Any] = None) -> Dict[str, Any]:
    ctx = execution_context or state.get("executionContext")
    kb_inst = kb or state.get("knowledgeBase")
    sess_id = session_id or state.get("sessionId")
    mem_ctx = memory_context or state.get("memoryContext")
    
    profile = state.get("userProfile")
    page = state.get("pageSnapshot")
    user_input = state.get("scopedInput") or state.get("userInput", "")

    system_prompt = build_system_prompt(profile, page, mem_ctx)
    
    agent_model = get_llm(
        temperature=0.3,
        max_tokens=1024
    )

    history = []
    for turn in state.get("conversationHistory", [])[-6:]:
        if turn.get("role") == "user":
            history.append(HumanMessage(content=turn.get("text", "")))
        else:
            history.append(AIMessage(content=turn.get("text", "")))

    if not ctx:
        # Fallback to text-only
        res = await agent_model.ainvoke([SystemMessage(content=system_prompt)] + history + [HumanMessage(content=user_input)])
        return {"responseText": res.content}

    # Gather tools
    browser_tools = create_browser_tools(ctx)
    knowledge_tools = create_knowledge_tools(kb_inst, sess_id)
    search_tools = create_search_tools()
    tools = browser_tools + knowledge_tools + search_tools
    
    model_with_tools = agent_model.bind_tools(tools)
    
    messages = [SystemMessage(content=system_prompt)] + history + [HumanMessage(content=user_input)]
    
    for i in range(MAX_TOOL_STEPS):
        if abort_signal and abort_signal.is_set():
            return {"responseText": ""}

        response = await model_with_tools.ainvoke(messages)
        messages.append(response)

        if not response.tool_calls:
            return {"responseText": response.content}

        for tool_call in response.tool_calls:
            if abort_signal and abort_signal.is_set():
                return {"responseText": ""}

            tool_name = tool_call["name"]
            tool_args = tool_call["args"]
            
            tool_fn = next((t for t in tools if t.name == tool_name), None)
            if not tool_fn:
                messages.append(ToolMessage(
                    content=json.dumps({"error": f"Unknown tool: {tool_name}"}),
                    tool_call_id=tool_call["id"]
                ))
                continue

            if interim_speech:
                phrase = get_general_interim_phrase(tool_name, tool_args)
                if phrase:
                    interim_speech(phrase)

            try:
                result = await tool_fn.ainvoke(tool_args)
                result_str = str(result)
                messages.append(ToolMessage(content=result_str, tool_call_id=tool_call["id"]))

                if kb_inst and sess_id:
                    ts = datetime.utcnow().isoformat()
                    if tool_name == "navigate_to_url":
                        try:
                            parsed = json.loads(result_str)
                            if parsed.get("success"):
                                await kb_inst.index_page_visit({
                                    "url": parsed.get("finalUrl") or tool_args.get("url"),
                                    "title": parsed.get("pageTitle", ""),
                                    "content": parsed.get("pageTitle", ""),
                                    "sessionId": sess_id,
                                    "userQuery": user_input,
                                    "agentCategory": "general",
                                    "timestamp": ts
                                })
                        except Exception:
                            pass
                    elif tool_name == "extract_data":
                        try:
                            parsed = json.loads(result_str)
                            if parsed.get("success") and parsed.get("data"):
                                await kb_inst.index_page_visit({
                                    "url": "",
                                    "title": "",
                                    "content": json.dumps(parsed["data"])[:5000],
                                    "sessionId": sess_id,
                                    "userQuery": user_input,
                                    "agentCategory": "general",
                                    "timestamp": ts
                                })
                        except Exception:
                            pass
            except Exception as e:
                messages.append(ToolMessage(
                    content=json.dumps({"error": str(e)}),
                    tool_call_id=tool_call["id"]
                ))
            print(f"[general] tool: {tool_name}({str(tool_args)[:80]})")

    return {
        "responseText": "I had trouble with that. Could you try again or ask something different?"
    }
