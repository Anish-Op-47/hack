import os
import sys
import json
import asyncio
from typing import Dict, Any, List, Optional
import openai
from anthropic import Anthropic
from computer_control import create_macos_control
from agents.desktop import execute_computer_action, extract_text, get_interim_phrase

MAX_ITERATIONS = 10

DOCUMENTATION_SYSTEM_PROMPT = """You are a documentation assistant that creates notes in Apple Notes for a blind user who interacts by voice.
You control the macOS desktop via screenshot + mouse/keyboard actions.

YOUR EXACT WORKFLOW — follow these steps in order, issuing MULTIPLE tool calls per response:

STEP 1 (first response): Take a screenshot to see what's on screen.

STEP 2 (second response, after seeing screenshot):
  If Notes is ALREADY in the foreground → issue these tool calls together in ONE response:
    - key Cmd+N
    - type the full note content
    - screenshot (to confirm)
  If Notes is NOT in the foreground → issue these tool calls together in ONE response:
    - key Cmd+Space
    - type "Notes"
    - key Return
    - wait 1.5 seconds

STEP 3 (only if you opened Spotlight in step 2): Take a screenshot to verify Notes opened, then in the SAME response also:
    - key Cmd+N
    - type the full note content

STEP 4: Take a final screenshot to confirm the note was created, then respond with a summary.

CRITICAL SPEED RULES:
- Issue MULTIPLE tool calls in a SINGLE response whenever possible. Batch actions together.
- The Spotlight sequence (Cmd+Space → type "Notes" → Return) MUST be in ONE response with NO screenshots between them.
- Cmd+N and typing MUST be in ONE response with NO screenshots between them.
- MAXIMUM 4 responses total. Most tasks should complete in 3 responses.
- NEVER take a screenshot between consecutive keyboard actions.
- Type ALL content in one single type action — never split into multiple type calls.

COMMUNICATION:
- Be concise — 1-2 sentences when done.
- CRITICAL LANGUAGE RULE: Respond in the same language as the user's message/query. If the user message or conversation history is in Nepali, you MUST respond entirely in Nepali (in Devanagari script). If the user message is in English, respond in English.
- No markdown, no bullet points. Speak naturally.
- When finished, say what you wrote and confirm it's saved."""

async def documentation_agent(state: Dict[str, Any], interim_speech: Optional[Any] = None, abort_signal: Optional[Any] = None) -> Dict[str, Any]:
    control = create_macos_control()
    display_size = control.get_display_size()
    scale_w = 1280 / display_size["width"]
    scale_h = 800 / display_size["height"]
    scale = min(scale_w, scale_h, 1.0)
    api_width = int(display_size["width"] * scale)
    api_height = int(display_size["height"] * scale)

    # Emit early interim speech
    if interim_speech:
        interim_speech("Opening Notes to write that down.")

    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    if anthropic_key:
        anthropic_client = Anthropic(api_key=anthropic_key)

        # Map state history (4 turns for documentation)
        messages = []
        for turn in state.get("conversationHistory", [])[-4:]:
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
                response = anthropic_client.beta.messages.create(
                    model="claude-sonnet-4-5-20250929",
                    max_tokens=1024,
                    system=DOCUMENTATION_SYSTEM_PROMPT,
                    tools=tools,
                    messages=messages,
                    betas=["computer-use-2025-01-24"]
                )
            except Exception as e:
                print(f"[documentation] API error: {e}", file=sys.stderr)
                return {
                    "responseText": "I had trouble connecting to the documentation service. Please try again."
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
                print(f"[documentation] tool: {tool_use['name']} action={action} {str(tool_input)[:100]}")

                if interim_speech and action == "type":
                    interim_speech("Writing your note.")

                try:
                    # Optimized clipboard copy for documentation typing
                    if action == "type" and len(tool_input.get("text", "")) > 100:
                        await control.clipboard_type(tool_input.get("text"))
                        result = [{"type": "text", "text": "Typed."}]
                    else:
                        result = await execute_computer_action(control, tool_input)
                        
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tool_use["id"],
                        "content": result
                    })
                except Exception as e:
                    err_msg = str(e)
                    print(f"[documentation] action error ({action}): {err_msg}", file=sys.stderr)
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
        for turn in state.get("conversationHistory", [])[-4:]:
            role = turn.get("role")
            if role in ["user", "assistant", "system"]:
                messages.append({"role": role, "content": turn.get("text")})
            else:
                messages.append({"role": "user", "content": turn.get("text")})

        user_input = state.get("scopedInput") or state.get("userInput", "")
        messages.append({"role": "user", "content": user_input})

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
                                "enum": ["screenshot", "left_click", "right_click", "double_click", "mouse_move", "type", "key", "scroll", "wait"],
                                "description": "The action to execute"
                            },
                            "coordinate": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": f"The [x, y] coordinates. Scaled to width={api_width}, height={api_height}."
                            },
                            "text": {"type": "string", "description": "Text to type or key shortcut to press."},
                            "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                            "amount": {"type": "integer", "description": "Scroll amount."},
                            "duration": {"type": "integer", "description": "Wait duration in seconds."}
                        },
                        "required": ["action"]
                    }
                }
            }
        ]

        messages.insert(0, {"role": "system", "content": DOCUMENTATION_SYSTEM_PROMPT})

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
                print(f"[documentation] Gemini API error: {e}", file=sys.stderr)
                return {
                    "responseText": "I had trouble connecting to the documentation service. Please try again."
                }

            choice = response.choices[0]
            assistant_message = choice.message

            assistant_dict = {"role": "assistant"}
            if assistant_message.content:
                assistant_dict["content"] = assistant_message.content
            if assistant_message.tool_calls:
                assistant_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments}
                    } for tc in assistant_message.tool_calls
                ]
            messages.append(assistant_dict)

            if not assistant_message.tool_calls:
                return {"responseText": assistant_message.content or "Done."}

            for tool_call in assistant_message.tool_calls:
                if abort_signal and abort_signal.is_set():
                    return {"responseText": ""}

                tool_input = json.loads(tool_call.function.arguments)
                action = tool_input.get("action")
                print(f"[documentation] Gemini tool action: {action} {str(tool_input)[:100]}")

                if interim_speech and action == "type":
                    interim_speech("Writing your note.")

                if action == "screenshot":
                    try:
                        base64_data = await control.screenshot()
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"status": "Screenshot captured."})
                        })
                        messages.append({
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Here is the screenshot of the current screen:"},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{base64_data}"}}
                            ]
                        })
                    except Exception as e:
                        print(f"[documentation] Screenshot error: {e}", file=sys.stderr)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"error": f"Failed to take screenshot: {e}"})
                        })
                elif action == "type" and len(tool_input.get("text", "")) > 100:
                    try:
                        await control.clipboard_type(tool_input.get("text"))
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"status": "Typed."})
                        })
                    except Exception as e:
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"error": str(e)})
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
                        print(f"[documentation] action error ({action}): {e}", file=sys.stderr)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps({"error": str(e)})
                        })

    return {
        "responseText": "I took many steps but couldn't finish creating the note. Could you try again with a simpler request?"
    }
