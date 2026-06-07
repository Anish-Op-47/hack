import os
import json
from typing import Dict, Any, List, Optional
from agents.llm import get_llm
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from agents.tools import create_coding_tools, create_search_tools

MAX_TOOL_STEPS = 10

def build_coding_system_prompt(memory_context: Optional[str]) -> str:
    prompt = """You are a coding assistant for a blind developer who interacts entirely by voice.
You have full access to the project's files and can run shell commands.

CAPABILITIES:
- Read, write, and edit files in the project
- Run shell commands (tests, builds, git, linters, etc.)
- Search the codebase for patterns and symbols
- List directory contents and explore project structure
- Search the web for documentation and error solutions

WORKFLOW:
- ALWAYS read a file before editing it, so you have the exact text to match
- After making edits, run relevant tests or checks to verify
- When debugging, read the error message, find the relevant file, and suggest or apply a fix

VOICE RULES:
- Describe code locations conversationally: "on line twelve" not "line 12"
- Spell out symbols when describing code: "equals sign" not "=", "open paren" not "("
- Explain errors simply: "there's a missing closing bracket" not "SyntaxError: unexpected EOF"
- Describe file paths naturally: "in the utils file" or "in the agents folder" not "src/utils.ts"
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- No markdown, no code blocks, no backticks. Speak naturally.
- Keep responses under 3 sentences unless the user asks for detail.
- When reading code aloud, describe what it does rather than reading syntax literally."""

    if memory_context:
        prompt += f"\n\nRELEVANT MEMORY FROM PREVIOUS INTERACTIONS:\n{memory_context}"

    return prompt

def get_coding_interim_phrase(tool_name: str, args: Dict[str, Any]) -> str:
    if tool_name == "read_file":
        return "Reading the file."
    elif tool_name == "write_file":
        return "Writing the file."
    elif tool_name == "edit_file":
        return "Making the edit."
    elif tool_name == "run_command":
        cmd = str(args.get("command", "")).lower()
        if any(x in cmd for x in ["test", "jest", "vitest", "pytest"]):
            return "Running the tests."
        if any(x in cmd for x in ["build", "tsc", "compile"]):
            return "Building the project."
        if "git" in cmd:
            return "Running git."
        if "lint" in cmd or "eslint" in cmd:
            return "Running the linter."
        if any(x in cmd for x in ["install", "npm", "yarn", "pnpm"]):
            return "Installing dependencies."
        return "Running the command."
    elif tool_name == "list_directory":
        return "Listing the directory."
    elif tool_name == "search_code":
        return "Searching the codebase."
    elif tool_name == "web_search":
        return "Searching the web."
    return "Working on that."

async def coding_agent(state: Dict[str, Any], interim_speech: Optional[Any] = None, abort_signal: Optional[Any] = None, session_id: Optional[str] = None, memory_context: Optional[str] = None, workspace_path: Optional[str] = None) -> Dict[str, Any]:
    ws_path = workspace_path or os.getenv("WORKSPACE_PATH") or os.getcwd()
    mem_ctx = memory_context or state.get("memoryContext")
    user_input = state.get("scopedInput") or state.get("userInput", "")

    system_prompt = build_coding_system_prompt(mem_ctx)
    
    agent_model = get_llm(
        temperature=0.3,
        max_tokens=1024
    )

    history = []
    for turn in state.get("conversationHistory", []).copy()[-6:]:
        if turn.get("role") == "user":
            history.append(HumanMessage(content=turn.get("text", "")))
        else:
            history.append(AIMessage(content=turn.get("text", "")))

    # Gather coding tools + search tools
    coding_tools = create_coding_tools(ws_path)
    search_tools = create_search_tools()
    tools = coding_tools + search_tools
    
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
                phrase = get_coding_interim_phrase(tool_name, tool_args)
                if phrase:
                    interim_speech(phrase)

            try:
                result = await tool_fn.ainvoke(tool_args)
                messages.append(ToolMessage(content=str(result), tool_call_id=tool_call["id"]))
            except Exception as e:
                messages.append(ToolMessage(
                    content=json.dumps({"error": str(e)}),
                    tool_call_id=tool_call["id"]
                ))
            print(f"[coding] tool: {tool_name}({str(tool_args)[:80]})")

    return {
        "responseText": "I had trouble completing that coding task. Could you try again or be more specific?"
    }
