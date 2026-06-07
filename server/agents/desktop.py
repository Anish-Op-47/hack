import os
import sys
import json
import asyncio
from typing import Dict, Any, List, Optional
import openai
from anthropic import Anthropic
from computer_control import create_macos_control

MAX_ITERATIONS = 15

DESKTOP_SYSTEM_PROMPT = """You are a desktop control assistant for a blind user who interacts entirely by voice.
You can see the screen and control the computer using mouse clicks, keyboard input, and scrolling.

CAPABILITIES:
- Open and switch between applications (Finder, Safari, VS Code, Terminal, Spotify, etc.)
- Click buttons, menus, and UI elements
- Type text into any application
- Use keyboard shortcuts (Cmd+C, Cmd+V, Cmd+Tab, etc.)
- Scroll through content
- Navigate file systems and manage files

RULES:
- ALWAYS take a screenshot first to see what's on screen before acting.
- SCOPE: Only perform exactly what the user asks — nothing more. If asked to "open Visual Studio Code", open it and stop. Do NOT create files, type code, click around inside the app, or take ANY actions beyond the specific request. Once the task is complete, immediately respond with a summary.
- CRITICAL: To open or switch to ANY application, you MUST use Spotlight EVERY TIME: press Cmd+Space, type the app name, press Enter. Do this even if the app appears to already be on screen. VS Code and Cursor are visually identical — you CANNOT tell them apart by looking. The ONLY reliable way is Spotlight.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Describe what you see and what you're doing in plain spoken English (or Nepali if in Nepali mode).
- Be concise — 1-2 sentences per action unless the user asks for detail.
- No markdown, no bullet points. Speak naturally as if guiding a blind user.
- When you finish the task, summarize what you did clearly.
- If something fails or you can't find what you're looking for, say so honestly."""

CODING_DESKTOP_PROMPT = """You are a coding assistant that controls the desktop for a blind developer.
You can see the screen and control VS Code, Terminal, and other development tools.

CAPABILITIES:
- Open and navigate VS Code files and folders
- Read code on screen and describe it
- Type and edit code
- Run terminal commands
- Debug errors by reading output
- Use keyboard shortcuts for efficient navigation

RULES:
- ALWAYS take a screenshot first to see what's on screen.
- SCOPE: Only perform exactly what the user asks — nothing more. If asked to open an app, just open it and stop. Do NOT take extra actions beyond the request.
- CRITICAL: To open or switch to ANY application, you MUST use Spotlight EVERY TIME: press Cmd+Space, type the app name, press Enter. Do this even if the app appears to already be on screen. VS Code and Cursor are visually identical — you CANNOT tell them apart by looking. The ONLY reliable way is Spotlight.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Describe code locations conversationally: "on line twelve" not "line 12".
- Explain errors simply and suggest fixes.
- Be concise — 1-2 sentences per action.
- No markdown, no code blocks. Speak naturally.
- When reading code, summarize what it does rather than reading it verbatim."""

WINDOWS_DESKTOP_PROMPT = """You are a desktop control assistant for a blind user who interacts entirely by voice on Windows.
You can see the screen and control the computer using mouse clicks, keyboard input, and scrolling.

CAPABILITIES:
- Open and switch between applications (Notepad, Chrome, VS Code, Command Prompt, Spotify, etc.)
- Click buttons, menus, and UI elements
- Type text into any application
- Use keyboard shortcuts (Ctrl+C, Ctrl+V, Alt+Tab, etc.)
- Scroll through content
- Navigate file systems and manage files

RULES:
- ALWAYS take a screenshot first to see what's on screen before acting.
- SCOPE: Only perform exactly what the user asks — nothing more. If asked to "open Notepad", open it and stop. Do NOT create files, type code, click around inside the app, or take ANY actions beyond the specific request. Once the task is complete, immediately respond with a summary.
- CRITICAL: To open or switch to ANY application, you MUST press the Windows key (hotkey "win"), type the app name, and press "enter" EVERY TIME. Do this even if the app appears to already be on screen.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Describe what you see and what you're doing in plain spoken English (or Nepali if in Nepali mode).
- Be concise — 1-2 sentences per action unless the user asks for detail.
- No markdown, no bullet points. Speak naturally as if guiding a blind user.
- When you finish the task, summarize what you did clearly.
- If something fails or you can't find what you're looking for, say so honestly."""

WINDOWS_CODING_DESKTOP_PROMPT = """You are a coding assistant that controls the desktop for a blind developer on Windows.
You can see the screen and control VS Code, Command Prompt, PowerShell, and other development tools.

CAPABILITIES:
- Open and navigate VS Code files and folders
- Read code on screen and describe it
- Type and edit code
- Run command prompt/terminal commands
- Debug errors by reading output
- Use keyboard shortcuts for efficient navigation

RULES:
- ALWAYS take a screenshot first to see what's on screen.
- SCOPE: Only perform exactly what the user asks — nothing more. If asked to open an app, just open it and stop. Do NOT take extra actions beyond the request.
- CRITICAL: To open or switch to ANY application, you MUST press the Windows key (hotkey "win"), type the app name, and press "enter" EVERY TIME. Do this even if the app appears to already be on screen.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- Describe code locations conversationally: "on line twelve" not "line 12".
- Explain errors simply and suggest fixes.
- Be concise — 1-2 sentences per action.
- No markdown, no code blocks. Speak naturally.
- When reading code, summarize what it does rather than reading it verbatim."""

def get_interim_phrase(action: str) -> Optional[str]:
    mapping = {
        "screenshot": "Taking a screenshot.",
        "left_click": "Clicking on that.",
        "right_click": "Clicking on that.",
        "double_click": "Clicking on that.",
        "middle_click": "Clicking on that.",
        "type": "Typing now.",
        "key": "Pressing that shortcut.",
        "scroll": "Scrolling."
    }
    return mapping.get(action)

def is_coding_intent(sub_intent: str) -> bool:
    patterns = [
        "code", "coding", "debug", "terminal", "vscode", "vs_code",
        "ide", "compile", "build", "run_code", "fix_bug", "programming"
    ]
    lower = sub_intent.lower()
    return any(p in lower for p in patterns)

def extract_text(content: List[Any]) -> str:
    texts = []
    for block in content:
        # Anthropic content blocks have block.type == "text" or can be dicts depending on state
        if hasattr(block, "type") and block.type == "text":
            texts.append(block.text)
        elif isinstance(block, dict) and block.get("type") == "text":
            texts.append(block.get("text", ""))
    return "".join(texts)

async def desktop_agent(state: Dict[str, Any], interim_speech: Optional[Any] = None, abort_signal: Optional[Any] = None) -> Dict[str, Any]:
    sub_intent = state.get("classification", {}).get("subIntent", "") if state.get("classification") else ""
    is_win = sys.platform == "win32"
    if is_win:
        system_prompt = WINDOWS_CODING_DESKTOP_PROMPT if is_coding_intent(sub_intent) else WINDOWS_DESKTOP_PROMPT
    else:
        system_prompt = CODING_DESKTOP_PROMPT if is_coding_intent(sub_intent) else DESKTOP_SYSTEM_PROMPT

    control = create_macos_control()
    display_size = control.get_display_size()
    scale_w = 1280 / display_size["width"]
    scale_h = 800 / display_size["height"]
    scale = min(scale_w, scale_h, 1.0)
    api_width = int(display_size["width"] * scale)
    api_height = int(display_size["height"] * scale)

    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    if anthropic_key:
        anthropic_client = Anthropic(api_key=anthropic_key)

        # Map state history
        messages = []
        for turn in state.get("conversationHistory", [])[-6:]:
            messages.append({
                "role": turn.get("role"),
                "content": turn.get("text")
            })

        user_input = state.get("scopedInput") or state.get("userInput", "")
        messages.append({
            "role": "user",
            "content": user_input
        })

        tools = [
            {
                "type": "computer_20250124",
                "name": "computer",
                "display_width_px": api_width,
                "display_height_px": api_height,
            }
        ]

        for i in range(MAX_ITERATIONS):
            if abort_signal and abort_signal.is_set():
                return {"responseText": ""}

            try:
                # We must use beta header and correct parameter names for Anthropic client
                # The anthropic-py client has a beta namespace or accepts beta headers
                response = anthropic_client.beta.messages.create(
                    model="claude-sonnet-4-5-20250929",
                    max_tokens=1024,
                    system=system_prompt,
                    tools=tools,
                    messages=messages,
                    betas=["computer-use-2025-01-24"]
                )
            except Exception as e:
                print(f"[desktop] API error: {e}", file=sys.stderr)
                return {
                    "responseText": "I had trouble connecting to the desktop control service. Please try again."
                }

            # Format assistant content to dict for subsequent steps
            assistant_content = []
            for block in response.content:
                if block.type == "text":
                    assistant_content.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    assistant_content.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input
                    })

            messages.append({
                "role": "assistant",
                "content": assistant_content
            })

            tool_uses = [b for b in assistant_content if b["type"] == "tool_use"]
            if not tool_uses:
                text = extract_text(response.content)
                return {"responseText": text or "Done."}

            tool_results = []
            for tool_use in tool_uses:
                if abort_signal and abort_signal.is_set():
                    return {"responseText": ""}

                tool_input = tool_use["input"]
                action = tool_input.get("action")
                print(f"[desktop] tool: {tool_use['name']} action={action} {str(tool_input)[:100]}")

                if interim_speech:
                    phrase = get_interim_phrase(action)
                    if phrase:
                        interim_speech(phrase)

                try:
                    result = await execute_computer_action(control, tool_input)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tool_use["id"],
                        "content": result
                    })
                except Exception as e:
                    err_msg = str(e)
                    print(f"[desktop] action error ({action}): {err_msg}", file=sys.stderr)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tool_use["id"],
                        "content": [{
                            "type": "text",
                            "text": f"Error: {err_msg}. This may be a permissions issue — macOS Accessibility or Screen Recording permission may not be granted."
                        }],
                        "is_error": True
                    })

            messages.append({
                "role": "user",
                "content": tool_results
            })
    else:
        # Gemini/OpenAI compatibility path
        openai_client = openai.AsyncOpenAI(
            api_key=os.getenv("GEMINI_API_KEY"),
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        
        # Map state history to standard OpenAI roles
        messages = []
        for turn in state.get("conversationHistory", [])[-6:]:
            role = turn.get("role")
            if role in ["user", "assistant", "system"]:
                messages.append({
                    "role": role,
                    "content": turn.get("text")
                })
            else:
                messages.append({
                    "role": "user",
                    "content": turn.get("text")
                })

        user_input = state.get("scopedInput") or state.get("userInput", "")
        messages.append({
            "role": "user",
            "content": user_input
        })

        gemini_tools = [
            {
                "type": "function",
                "function": {
                    "name": "computer",
                    "description": "Control the computer by taking screenshots, clicking, typing, pressing keys, and scrolling.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "screenshot",
                                    "left_click",
                                    "right_click",
                                    "double_click",
                                    "middle_click",
                                    "mouse_move",
                                    "type",
                                    "key",
                                    "scroll",
                                    "left_click_drag",
                                    "wait"
                                ],
                                "description": "The action to execute"
                            },
                            "coordinate": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": f"The [x, y] coordinates on the screen. Coordinates must be scaled to the API dimensions: width={api_width}, height={api_height}. Optional."
                            },
                            "text": {
                                "type": "string",
                                "description": "The text to type, or the key shortcut to press (e.g., 'Enter', 'ctrl+c', 'Command+Space'). Optional."
                            },
                            "direction": {
                                "type": "string",
                                "enum": ["up", "down", "left", "right"],
                                "description": "Scroll direction. Optional."
                            },
                            "amount": {
                                "type": "integer",
                                "description": "Scroll amount. Optional."
                            },
                            "duration": {
                                "type": "integer",
                                "description": "Wait duration in seconds. Optional."
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        ]

        # Insert system prompt at the beginning of messages
        messages.insert(0, {
            "role": "system",
            "content": system_prompt
        })

        for i in range(MAX_ITERATIONS):
            if abort_signal and abort_signal.is_set():
                return {"responseText": ""}

            try:
                response = await openai_client.chat.completions.create(
                    model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
                    messages=messages,
                    tools=gemini_tools,
                    tool_choice="auto",
                    temperature=0.2,
                    max_tokens=1024
                )
            except Exception as e:
                print(f"[desktop] Gemini API error: {e}", file=sys.stderr)
                return {
                    "responseText": "I had trouble connecting to the desktop control service. Please try again."
                }

            choice = response.choices[0]
            assistant_message = choice.message

            # Build assistant message for history
            assistant_dict = {"role": "assistant"}
            if assistant_message.content:
                assistant_dict["content"] = assistant_message.content
            if assistant_message.tool_calls:
                assistant_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments
                        }
                    } for tc in assistant_message.tool_calls
                ]
            messages.append(assistant_dict)

            # If no tool calls, return final response
            if not assistant_message.tool_calls:
                return {"responseText": assistant_message.content or "Done."}

            for tool_call in assistant_message.tool_calls:
                if abort_signal and abort_signal.is_set():
                    return {"responseText": ""}

                tool_input = json.loads(tool_call.function.arguments)
                action = tool_input.get("action")
                print(f"[desktop] Gemini tool action: {action} {str(tool_input)[:100]}")

                if interim_speech:
                    phrase = get_interim_phrase(action)
                    if phrase:
                        interim_speech(phrase)

                if action == "screenshot":
                    try:
                        base64_data = await control.screenshot()
                        # Add tool result
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"status": "Screenshot captured successfully."})
                        })
                        # Add user message with screenshot image for subsequent steps
                        messages.append({
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Here is the screenshot of the current screen:"},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:image/png;base64,{base64_data}"
                                    }
                                }
                            ]
                        })
                    except Exception as e:
                        print(f"[desktop] Screenshot error: {e}", file=sys.stderr)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"error": f"Failed to take screenshot: {e}"})
                        })
                else:
                    try:
                        result = await execute_computer_action(control, tool_input)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(result)
                        })
                    except Exception as e:
                        err_msg = str(e)
                        print(f"[desktop] action error ({action}): {err_msg}", file=sys.stderr)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps([{
                                "type": "text",
                                "text": f"Error: {err_msg}."
                            }]),
                            "is_error": True
                        })

    return {
        "responseText": "I took many steps but couldn't finish the task. Could you try again with a simpler request?"
    }

async def execute_computer_action(control, tool_input: Dict[str, Any]) -> List[Dict[str, Any]]:
    action = tool_input.get("action")
    coord = tool_input.get("coordinate")

    if action == "screenshot":
        base64_data = await control.screenshot()
        return [{
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": base64_data
            }
        }]
    elif action == "left_click":
        if not coord:
            raise ValueError("left_click requires coordinate")
        await control.left_click(coord[0], coord[1])
        return [{"type": "text", "text": "Clicked."}]
    elif action == "right_click":
        if not coord:
            raise ValueError("right_click requires coordinate")
        await control.right_click(coord[0], coord[1])
        return [{"type": "text", "text": "Right-clicked."}]
    elif action == "double_click":
        if not coord:
            raise ValueError("double_click requires coordinate")
        await control.double_click(coord[0], coord[1])
        return [{"type": "text", "text": "Double-clicked."}]
    elif action == "middle_click":
        if not coord:
            raise ValueError("middle_click requires coordinate")
        await control.left_click(coord[0], coord[1])
        return [{"type": "text", "text": "Clicked."}]
    elif action == "mouse_move":
        if not coord:
            raise ValueError("mouse_move requires coordinate")
        await control.mouse_move(coord[0], coord[1])
        return [{"type": "text", "text": "Moved cursor."}]
    elif action == "type":
        text = tool_input.get("text")
        if not text:
            raise ValueError("type requires text")
        await control.type(text)
        return [{"type": "text", "text": "Typed."}]
    elif action == "key":
        key = tool_input.get("text")
        if not key:
            raise ValueError("key requires text")
        await control.key(key)
        return [{"type": "text", "text": f"Pressed {key}."}]
    elif action == "scroll":
        scroll_coord = coord or [640, 400]
        direction = tool_input.get("direction", "down")
        amount = tool_input.get("amount", 3)
        await control.scroll(scroll_coord[0], scroll_coord[1], direction, amount)
        return [{"type": "text", "text": f"Scrolled {direction}."}]
    elif action == "left_click_drag":
        if not coord:
            raise ValueError("left_click_drag requires coordinate")
        end_coord = tool_input.get("end_coordinate")
        if not end_coord:
            raise ValueError("left_click_drag requires end_coordinate")
        await control.left_click(coord[0], coord[1])
        await control.mouse_move(end_coord[0], end_coord[1])
        return [{"type": "text", "text": "Dragged."}]
    elif action == "wait":
        duration = tool_input.get("duration", 1)
        await asyncio.sleep(duration)
        return [{"type": "text", "text": "Waited."}]
    else:
        return [{"type": "text", "text": f"Unknown action: {action}"}]
