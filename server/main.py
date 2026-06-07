import os
import sys
import asyncio

# Reconfigure stdout/stderr to utf-8 to support Devanagari (Nepali/Hindi) characters on Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import socketio
import uvicorn

# Load environment variables
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

PORT = int(os.getenv("PORT", "3001"))

app = FastAPI()

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize Socket.io AsyncServer
sio = socketio.AsyncServer(async_mode='asgi', cors_allowed_origins='*')
socket_app = socketio.ASGIApp(sio, other_asgi_app=app)

@app.get("/health")
def health_check():
    return {"status": "ok"}

# Placeholder supervisor and handlers - to be imported once implemented
supervisor_graph = None
knowledge_base = None
execution_context = None

@app.post("/api/chat")
async def chat_endpoint(request: Request):
    try:
        body = await request.json()
        message = body.get("message")
        if not message or not isinstance(message, str):
            return JSONResponse(status_code=400, content={"error": "message is required"})
        


        # Call Python supervisor logic (similar to chatGraph in JS)
        from agents.supervisor import run_supervisor, create_supervisor
        global supervisor_graph
        if supervisor_graph is None:
            supervisor_graph = create_supervisor(None, knowledge_base)
            
        result = await run_supervisor(supervisor_graph, {
            "userInput": message,
            "conversationHistory": [],
            "userProfile": None,
            "pageSnapshot": None
        })
        return {"response": result["responseText"], "agentCategory": result["agentCategory"]}
    except Exception as e:
        print(f"[Server] /api/chat error: {e}", file=sys.stderr)
        return JSONResponse(status_code=500, content={"error": "Internal server error"})

async def init_services():
    global execution_context, knowledge_base, supervisor_graph

    # ── Initialize Stagehand / Playwright (graceful degradation) ──
    try:
        from stagehand_client import init_stagehand, create_execution_context
        await init_stagehand()
        execution_context = create_execution_context()
        print("[Server] Stagehand initialized — browser tools available")
    except Exception as e:
        print(f"[Server] Stagehand init failed — running without browser tools: {e}")

    # ── Initialize Elasticsearch (graceful degradation) ──
    try:
        from elasticsearch_client import init_elasticsearch, create_knowledge_base
        es_connected = await init_elasticsearch()
        if es_connected:
            knowledge_base = create_knowledge_base()
            print("[Server] Elasticsearch initialized — knowledge base ENABLED")
        else:
            print("[Server] Elasticsearch not available — knowledge base DISABLED")
    except Exception as e:
        print(f"[Server] Elasticsearch init failed — running without knowledge base: {e}")

# Register Socket.IO event handlers
from socket_handler import register_handlers
register_handlers(sio, lambda: execution_context, lambda: knowledge_base)

@app.on_event("startup")
async def startup_event():
    await init_services()
    print(f"[Server] Listening on port {PORT}")
    print(f"[Server] OpenAI key: {'yes' if os.getenv('OPENAI_API_KEY') else 'NOT SET'}")
    print(f"[Server] Gemini key: {'yes' if os.getenv('GEMINI_API_KEY') else 'NOT SET'}")
    print(f"[Server] Anthropic key: {'yes' if os.getenv('ANTHROPIC_API_KEY') else 'NOT SET'}")
    print(f"[Server] Cartesia key: {'yes' if os.getenv('CARTESIA_API_KEY') else 'NOT SET'}")
    print(f"[Server] Deepgram key: {'yes' if os.getenv('DEEPGRAM_API_KEY') else 'NOT SET'}")
    print(f"[Server] Test mode: DISABLED")

@app.on_event("shutdown")
async def shutdown_event():
    print("[Server] Shutting down...")
    try:
        from stagehand_client import close_stagehand
        await close_stagehand()
    except Exception:
        pass

if __name__ == "__main__":
    uvicorn.run("main:socket_app", host="0.0.0.0", port=PORT, log_level="info")
