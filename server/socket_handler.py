import os
import asyncio
import traceback
from typing import Dict, Any, Callable
import socketio



def register_handlers(sio: socketio.AsyncServer, get_execution_context: Callable, get_knowledge_base: Callable):
    from pipeline import VoicePipeline
    from tts import CartesiaTTS
    from stt import DeepgramSTT


    # Map session ID to connection components
    connections: Dict[str, Dict[str, Any]] = {}

    @sio.event
    async def connect(sid, environ):
        print(f"[Socket] Client connected: {sid}")
        tts = CartesiaTTS({
            "apiKey": os.getenv("CARTESIA_API_KEY", ""),
            "voiceId": os.getenv("CARTESIA_VOICE_ID", "3f44846f-fa65-4de8-bb46-76ab78832a82")
        })
        pipeline = VoicePipeline(None, tts, sid, sio)
        
        connections[sid] = {
            "tts": tts,
            "pipeline": pipeline,
            "conversationHistory": [],
            "supervisorAbort": None,
            "stt": None
        }

        # Eager connect TTS WebSocket
        try:
            asyncio.create_task(pipeline.connect())
        except Exception as e:
            print(f"[Socket] Failed to connect TTS for {sid}: {e}")

    @sio.on("user_message")
    async def handle_user_message(sid, payload):
        if sid not in connections:
            return

        text = payload.get("text", "").strip()
        if not text:
            return
        
        print(f"[Socket] {sid} says: \"{text}\"")
        conn = connections[sid]
        
        conn["conversationHistory"].append({
            "role": "user",
            "text": text,
            "timestamp": int(asyncio.get_event_loop().time() * 1000)
        })



        # ── Normal mode: full supervisor pipeline ─────────────────────
        kb = get_knowledge_base()
        if kb:
            # Fire-and-forget conversation indexing
            asyncio.create_task(kb.index_conversation({
                "sessionId": sid,
                "role": "user",
                "text": text,
                "timestamp": int(asyncio.get_event_loop().time() * 1000)
            }))

        await conn["pipeline"].abort()
        if conn["supervisorAbort"]:
            conn["supervisorAbort"].cancel()

        async def run_supervisor_task():
            try:
                await sio.emit("status", {"state": "thinking"}, to=sid)
                
                # Fetch user profile
                user_profile = None
                if kb:
                    user_profile = await kb.get_profile(sid)

                # Interim callback for pipeline status updates
                def interim_speech(phrase):
                    asyncio.create_task(conn["pipeline"].speak_interim(phrase))

                from agents.supervisor import create_supervisor, run_supervisor
                graph = create_supervisor(get_execution_context(), kb)
                
                result = await run_supervisor(graph, {
                    "userInput": text,
                    "conversationHistory": conn["conversationHistory"],
                    "userProfile": user_profile,
                    "pageSnapshot": None
                })

                print(f"[Socket] Supervisor response ({result.get('agentCategory')}): \"{result.get('responseText')[:80]}...\"")

                conn["conversationHistory"].append({
                    "role": "assistant",
                    "text": result["responseText"],
                    "timestamp": int(asyncio.get_event_loop().time() * 1000)
                })

                if kb:
                    asyncio.create_task(kb.index_conversation({
                        "sessionId": sid,
                        "role": "assistant",
                        "text": result["responseText"],
                        "agentCategory": result["agentCategory"],
                        "timestamp": int(asyncio.get_event_loop().time() * 1000)
                    }))

                await conn["pipeline"].process_supervisor_response(result["responseText"])
            except asyncio.CancelledError:
                print(f"[Socket] Supervisor result dropped (aborted): \"{text[:40]}\"")
            except Exception as e:
                traceback.print_exc()
                await sio.emit("error", {"message": str(e) or "Supervisor error"}, to=sid)
                await sio.emit("status", {"state": "idle"}, to=sid)

        conn["supervisorAbort"] = asyncio.create_task(run_supervisor_task())

    @sio.on("stop_audio")
    async def handle_stop_audio(sid, data=None):
        if sid not in connections:
            return
        print(f"[Socket] {sid} requested stop")
        conn = connections[sid]
        

        if conn["supervisorAbort"]:
            conn["supervisorAbort"].cancel()
            conn["supervisorAbort"] = None
            
        await conn["pipeline"].abort()
        await sio.emit("status", {"state": "idle"}, to=sid)

    @sio.on("stt_start")
    async def handle_stt_start(sid, data=None):
        if sid not in connections:
            return
        
        api_key = os.getenv("DEEPGRAM_API_KEY", "")
        if not api_key:
            print("[Socket] DEEPGRAM_API_KEY not set — STT unavailable")
            await sio.emit("error", {"message": "Speech-to-text not configured"}, to=sid)
            return

        print(f"[Socket] {sid} starting STT")
        stt = DeepgramSTT(api_key)
        connections[sid]["stt"] = stt
        asyncio.create_task(stt.start(sid, sio))

    @sio.on("stt_audio")
    async def handle_stt_audio(sid, data):
        if sid not in connections:
            return
        stt = connections[sid]["stt"]
        if stt:
            await stt.send_audio(data)

    @sio.on("stt_stop")
    async def handle_stt_stop(sid, data=None):
        if sid not in connections:
            return
        print(f"[Socket] {sid} stopping STT")
        stt = connections[sid]["stt"]
        if stt:
            await stt.stop()
            connections[sid]["stt"] = None

    @sio.on("restore_session")
    async def handle_restore_session(sid, payload):
        if sid not in connections:
            return
        prev_id = payload.get("previousSessionId", "").strip()
        kb = get_knowledge_base()
        if not prev_id or not kb:
            return

        try:
            entries = await kb.restore_conversation(prev_id)
            if entries:
                conn = connections[sid]
                for entry in entries:
                    conn["conversationHistory"].append({
                        "role": entry.get("role"),
                        "text": entry.get("text"),
                        "timestamp": entry.get("timestamp")
                    })
                print(f"[Socket] Restored {len(entries)} conversation entries from session {prev_id}")
                await sio.emit("session_restored", {"count": len(entries)}, to=sid)
        except Exception as e:
            print(f"[Socket] Session restore failed: {e}")

    @sio.event
    async def disconnect(sid, reason=None):
        print(f"[Socket] Client disconnected: {sid}")
        if sid in connections:
            conn = connections[sid]
            if conn["stt"]:
                await conn["stt"].stop()
            await conn["pipeline"].disconnect()
            del connections[sid]
