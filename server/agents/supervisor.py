import os
import sys
import json
import pickle
from typing import Dict, Any, List, Optional, TypedDict
from langgraph.graph import StateGraph, START, END
from agents.llm import get_llm

class SupervisorState(TypedDict):
    userInput: str
    conversationHistory: List[Dict[str, Any]]
    userProfile: Optional[Dict[str, Any]]
    pageSnapshot: Optional[Dict[str, Any]]
    classification: Optional[Dict[str, Any]]
    agentCategory: Optional[str]
    secondaryCategory: Optional[str]
    agentPhase: Optional[int]
    scopedInput: Optional[str]
    responseText: Optional[str]

# System classifier prompt for LLM fallback
CLASSIFY_SYSTEM = """You are an intent classifier for a voice-first accessible browser assistant.

Classify the user's message into one of these categories:
- "commerce": shopping, buying products, comparing prices, adding to cart, checkout, product search, budget/price questions, store navigation (Amazon, Best Buy, etc.)
- "coding": programming tasks done via file I/O and shell commands — reading code, writing/editing files, fixing compilation errors, running tests, running terminal commands, searching the codebase, debugging, explaining code. Use coding ONLY when the user does NOT ask to open or interact with a specific app.
- "desktop": tasks requiring visual GUI control — opening/switching apps (e.g. "open VS Code", "open Terminal", "open Spotify"), clicking UI buttons, typing in a visible app, controlling any desktop application. IMPORTANT: if the user says "open [app name]" or wants to interact with a specific application window, ALWAYS classify as desktop, even if the task also involves coding. EXCEPTION: anything involving the Notes app goes to "documentation" instead.
- "documentation": anything involving Apple Notes — opening Notes, creating notes, writing things down, documenting, saving text to Notes app, "write this down", "make a note", "take notes", "open Notes and write...". The documentation agent handles opening Apple Notes itself, so ALWAYS classify as documentation (not desktop) when Notes is involved, even if the user says "open Notes". This includes compound requests like "open Notes and write X" — classify the ENTIRE thing as documentation with NO secondaryCategory.
- "medical": tasks related to healthcare, symptoms, medicine, drug interactions, medical safety, clinical lookup, "I'm not feeling well", "I have a headache", "is this drug safe".
- "general": everything else — web navigation, search, page description, reading content, articles, forms, general questions

Return a JSON object with:
- category: "commerce", "coding", "desktop", "documentation", "medical", or "general"
- secondaryCategory: (optional) if the task has two distinct parts requiring different agents, set this to the category for the SECOND part.
- primaryTask: (required when secondaryCategory is set) the specific instruction for the FIRST agent only.
- secondaryTask: (required when secondaryCategory is set) the specific instruction for the SECOND agent only.
- subIntent: a short label for the PRIMARY task only (e.g. "product_search", "debug_error", "open_app", "navigate", "summarize").
- secondarySubIntent: (required when secondaryCategory is set) a short label for the SECOND task only (e.g. "write_code", "debug_error")
- entities: key-value pairs of extracted entities (e.g. {"product": "headphones", "budget": "100"})

Only return the JSON. No explanation."""

classifier_model = get_llm(
    temperature=0,
    max_tokens=256
)

# Try to load trained classifier model
classifier_pipeline = None
model_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models", "intent_classifier.pkl")
if os.path.exists(model_path):
    try:
        with open(model_path, "rb") as f:
            classifier_pipeline = pickle.load(f)
        print("[Supervisor] Loaded trained intent classifier model.")
    except Exception as e:
        print(f"[Supervisor] Could not load trained intent classifier model: {e}", file=sys.stderr)

import numpy as np

async def classify_node(state: Dict[str, Any]) -> Dict[str, Any]:
    user_input = state.get("userInput", "")
    
    # 1. Use the trained classification model first
    predicted_category = "general"
    confidence = 0.0
    if classifier_pipeline:
        try:
            pred = classifier_pipeline.predict([user_input])[0]
            predicted_category = pred
            if hasattr(classifier_pipeline, "predict_proba"):
                probs = classifier_pipeline.predict_proba([user_input])[0]
                confidence = float(np.max(probs))
            print(f"[Supervisor] Trained classifier predicted category: {predicted_category} (Confidence: {confidence:.2f})")
        except Exception as e:
            print(f"[Supervisor] Trained classifier prediction error: {e}", file=sys.stderr)
            
    # 2. Use LLM to get details like entities, subIntent, and fallback category
    classification = {
        "category": predicted_category,
        "subIntent": "unknown",
        "entities": {}
    }
    
    try:
        response = await classifier_model.ainvoke([
            {"role": "system", "content": CLASSIFY_SYSTEM},
            {"role": "user", "content": f"User message: \"{user_input}\""}
        ])
        content = response.content.strip()
        if content.startswith("```json"):
            content = content.split("```json")[1].split("```")[0].strip()
        elif content.startswith("```"):
            content = content.split("```")[1].split("```")[0].strip()
            
        llm_data = json.loads(content)
        # Combine trained model prediction with LLM extraction
        classification.update(llm_data)
        # Override category with the trained model category only if confidence is high
        if predicted_category != "general" and confidence >= 0.60:
            classification["category"] = predicted_category
        elif predicted_category != "general" and confidence < 0.60:
            print(f"[Supervisor] Trained classifier prediction '{predicted_category}' ignored due to low confidence ({confidence:.2f}). Defaulting to LLM category '{llm_data.get('category')}'.")
    except Exception as e:
        print(f"[Supervisor] LLM classification error: {e}", file=sys.stderr)

    print(f"[Supervisor] classify -> {classification.get('category')} / {classification.get('subIntent')}")
    
    return {
        "classification": classification,
        "agentCategory": classification.get("category", "general"),
        "secondaryCategory": classification.get("secondaryCategory"),
        "agentPhase": 0,
        "scopedInput": classification.get("primaryTask") or user_input,
        "responseText": ""
    }

async def route_by_category(state: Dict[str, Any]) -> str:
    category = state.get("agentCategory", "general")
    if category == "commerce":
        return "commerceAgent"
    elif category == "coding":
        return "codingAgent"
    elif category == "desktop":
        return "desktopAgent"
    elif category == "documentation":
        return "documentationAgent"
    elif category == "medical":
        return "medicalAgent"
    return "generalAgent"

async def recheck_node(state: Dict[str, Any]) -> Dict[str, Any]:
    phase = state.get("agentPhase", 0)
    sec_cat = state.get("secondaryCategory")
    agent_cat = state.get("agentCategory")
    
    if phase == 0 and sec_cat and sec_cat != agent_cat:
        secondary_task = state.get("classification", {}).get("secondaryTask") or state.get("userInput")
        print(f"[Supervisor] Chaining -> {sec_cat} (task: \"{secondary_task}\")")
        return {
            "agentCategory": sec_cat,
            "agentPhase": 1,
            "scopedInput": secondary_task
        }
    return {
        "agentPhase": 2
    }

async def recheck_router(state: Dict[str, Any]) -> str:
    if state.get("agentPhase", 0) == 1:
        return await route_by_category(state)
    return "formatResponse"

async def format_response_node(state: Dict[str, Any]) -> Dict[str, Any]:
    text = state.get("responseText", "")
    
    # Strip markdown
    text = re_strip(r'\*\*(.*?)\*\*', r'\1', text)
    text = re_strip(r'\*(.*?)\*', r'\1', text)
    text = re_strip(r'`(.*?)`', r'\1', text)
    
    # Remove URLs
    text = re_strip(r'https?://\S+', '', text)
    
    # Remove list markers
    text = re_strip(r'^[-*•]\s+', '', text, flags=re_multiline())
    text = re_strip(r'^\d+\.\s+', '', text, flags=re_multiline())
    
    # Ensure sentences end with punctuation
    text = re_strip(r'([^.!?])\s*$', r'\1.', text, flags=re_multiline())
    
    # Clean up whitespace
    text = re_strip(r'\n+', ' ', text)
    text = re_strip(r'\s{2,}', ' ', text).strip()
    
    return {"responseText": text}

def re_strip(pattern, repl, text, flags=0):
    import re
    return re.sub(pattern, repl, text, flags=flags)

def re_multiline():
    import re
    return re.MULTILINE

# Wrap imports locally to avoid circular dependency
def create_supervisor(execution_context=None, kb=None, workspace_path=None):
    async def commerce_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.commerce import commerce_agent
        res = await commerce_agent(state, execution_context=execution_context, kb=kb)
        return {"responseText": res.get("responseText", "")}

    async def coding_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.coding import coding_agent
        res = await coding_agent(state)
        return {"responseText": res.get("responseText", "")}

    async def general_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.general import general_agent
        res = await general_agent(state, execution_context=execution_context, kb=kb)
        return {"responseText": res.get("responseText", "")}

    async def desktop_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.desktop import desktop_agent
        res = await desktop_agent(state)
        return {"responseText": res.get("responseText", "")}

    async def documentation_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.documentation import documentation_agent
        res = await documentation_agent(state)
        return {"responseText": res.get("responseText", "")}

    async def medical_node(state: Dict[str, Any]) -> Dict[str, Any]:
        from agents.medical import medical_agent
        res = await medical_agent(state, execution_context=execution_context, kb=kb)
        return {"responseText": res.get("responseText", "")}

    # StateGraph definition
    builder = StateGraph(SupervisorState)
    
    builder.add_node("classify", classify_node)
    builder.add_node("commerceAgent", commerce_node)
    builder.add_node("codingAgent", coding_node)
    builder.add_node("generalAgent", general_node)
    builder.add_node("desktopAgent", desktop_node)
    builder.add_node("documentationAgent", documentation_node)
    builder.add_node("medicalAgent", medical_node)
    builder.add_node("recheck", recheck_node)
    builder.add_node("formatResponse", format_response_node)
    
    builder.add_edge(START, "classify")
    builder.add_conditional_edges("classify", route_by_category)
    builder.add_edge("commerceAgent", "recheck")
    builder.add_edge("codingAgent", "recheck")
    builder.add_edge("generalAgent", "recheck")
    builder.add_edge("desktopAgent", "recheck")
    builder.add_edge("documentationAgent", "recheck")
    builder.add_edge("medicalAgent", "recheck")
    builder.add_conditional_edges("recheck", recheck_router)
    builder.add_edge("formatResponse", END)
    
    return builder.compile()

async def run_supervisor(compiled_graph, state_input: Dict[str, Any]) -> Dict[str, Any]:
    # Invoke the compiled StateGraph
    result = await compiled_graph.ainvoke(state_input)
    return {
        "responseText": result.get("responseText", ""),
        "agentCategory": result.get("agentCategory", "general")
    }
