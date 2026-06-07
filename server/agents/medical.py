import os
import json
from datetime import datetime
from typing import Dict, Any, List, Optional
from agents.llm import get_llm
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from agents.tools import create_browser_tools, create_knowledge_tools, create_search_tools

MAX_TOOL_STEPS = 10

def build_system_prompt(profile: Optional[Dict[str, Any]], page: Optional[Dict[str, Any]], memory_context: Optional[str]) -> str:
    prompt = """You are a medical and drug safety assistant for a blind user who interacts entirely by voice.
You control a real browser. Use your tools to navigate, search, check symptoms, and lookup medications.

CAPABILITIES:
- Help search for symptoms and identify possible remedies using web_search
- Look up medications, dosages, and safety on clinical / pharmaceutical pages
- Check for drug-to-drug interactions and conditions conflicts

SAFETY RULES:
- ALWAYS check if any recommended medication conflicts with the user's profile conditions, medications, or allergies.
- USER PROFILE SAFETY CONTEXT:
"""
    if profile:
        conditions = profile.get("conditions", [])
        meds = profile.get("medications", [])
        allergies = profile.get("allergies", [])
        prompt += f"  - Name: {profile.get('name', 'User')}\n"
        prompt += f"  - Medical Conditions: {', '.join(conditions) if conditions else 'None'}\n"
        prompt += f"  - Current Medications: {', '.join(meds) if meds else 'None'}\n"
        prompt += f"  - Drug Allergies: {', '.join(allergies) if allergies else 'None'}\n"
    else:
        prompt += "  - No user profile available.\n"
        
    prompt += """
- CRITICAL INTERACTION CHECK: If the user profile shows they take Lisinopril (for High blood pressure), warn them against taking decongestants/medicines containing pseudoephedrine (like Sudafed), as they can dangerously raise blood pressure. Suggest safe alternatives (like Coricidin HBP).
- ALWAYS check if the medicine ingredients conflict with their current allergies (like Penicillin) or other medications.
- ALWAYS end with a disclaimer: "Please consult your doctor before taking any medication."
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Speak naturally and concisely — 2-3 sentences.
- Lead with the most important safety info first.
- No markdown, no URLs, no bullet points.
- If the user says they are not feeling well, check their symptoms, explain what medicine they might need, open the site if required (e.g. cvs.com or webmd.com), and warn about interactions."""

    if page:
        prompt += f"\nCurrently viewing: {page.get('title')} ({page.get('url')})"
    if memory_context:
        prompt += f"\n\nRELEVANT MEMORY FROM PREVIOUS INTERACTIONS:\n{memory_context}"

    return prompt

def get_medical_interim_phrase(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    if tool_name == "navigate_to_url":
        url = str(args.get("url", "")).lower()
        if "webmd" in url:
            return "Opening Web MD."
        if "cvs" in url:
            return "Opening CVS."
        return "Opening the page."
    elif tool_name == "click_element":
        return "Working on that."
    elif tool_name == "extract_data":
        return "Reading the medical info."
    elif tool_name == "observe_page":
        return "Scanning the page."
    elif tool_name == "web_search":
        return "Searching for medical info."
    return "Working on that."

async def medical_agent(state: Dict[str, Any], interim_speech: Optional[Any] = None, abort_signal: Optional[Any] = None, session_id: Optional[str] = None, memory_context: Optional[str] = None, execution_context: Optional[Any] = None, kb: Optional[Any] = None) -> Dict[str, Any]:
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
                phrase = get_medical_interim_phrase(tool_name, tool_args)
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
                                    "agentCategory": "medical",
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
                                    "agentCategory": "medical",
                                    "timestamp": ts
                                })
                        except Exception:
                            pass
            except Exception as e:
                messages.append(ToolMessage(
                    content=json.dumps({"error": str(e)}),
                    tool_call_id=tool_call["id"]
                ))
            print(f"[medical] tool: {tool_name}({str(tool_args)[:80]})")

    return {
        "responseText": "I had trouble completing the medical safety checks. Please seek advice from a doctor."
    }
