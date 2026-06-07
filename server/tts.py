import asyncio
import json
import sys
import uuid
import websockets

class CartesiaTTS:
    def __init__(self, config):
        self.api_key = config.get("apiKey")
        self.voice_id = config.get("voiceId")
        self.sample_rate = config.get("sampleRate", 24000)
        self.ws = None
        self.on_chunk = None
        self.on_done = None
        self.active_contexts = set()
        self.connect_lock = asyncio.Lock()
        self.receive_task = None

    def _is_ws_open(self) -> bool:
        if not self.ws:
            return False
        if hasattr(self.ws, "open"):
            return self.ws.open
        if hasattr(self.ws, "state"):
            try:
                return self.ws.state.name == "OPEN"
            except Exception:
                return False
        return False

    async def connect(self) -> None:
        async with self.connect_lock:
            if self._is_ws_open():
                return

            url = f"wss://api.cartesia.ai/tts/websocket?api_key={self.api_key}&cartesia_version=2024-06-10"
            try:
                self.ws = await websockets.connect(url)
                print("[Cartesia] WebSocket connected")
                self.receive_task = asyncio.create_task(self._receive_loop())
            except Exception as e:
                print(f"[Cartesia] WebSocket connection error: {e}", file=sys.stderr)
                raise e

    async def _receive_loop(self) -> None:
        try:
            async for message in self.ws:
                msg = json.loads(message)
                msg_type = msg.get("type")
                ctx_id = msg.get("context_id")
                
                if msg_type == "chunk" and msg.get("data"):
                    if ctx_id in self.active_contexts:
                        if self.on_chunk:
                            # Run callback in the running event loop
                            asyncio.create_task(self.on_chunk(ctx_id, msg["data"]))
                elif msg_type == "done":
                    if ctx_id in self.active_contexts:
                        self.active_contexts.discard(ctx_id)
                        if self.on_done:
                            asyncio.create_task(self.on_done(ctx_id))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Cartesia] Receive loop error: {e}", file=sys.stderr)

    def set_callbacks(self, on_chunk, on_done) -> None:
        self.on_chunk = on_chunk
        self.on_done = on_done

    def create_context(self) -> str:
        ctx_id = str(uuid.uuid4())
        self.active_contexts.add(ctx_id)
        return ctx_id

    async def send_chunk(self, context_id: str, text: str, continue_turn: bool) -> None:
        await self.connect()

        if context_id not in self.active_contexts:
            return

        message = {
            "context_id": context_id,
            "model_id": "sonic-3",
            "transcript": text,
            "continue": continue_turn,
            "voice": {
                "mode": "id",
                "id": self.voice_id,
                "__experimental_controls": {
                    "speed": "normal",
                    "emotion": ["positivity", "curiosity:low"],
                },
            },
            "output_format": {
                "container": "raw",
                "encoding": "pcm_s16le",
                "sample_rate": self.sample_rate,
            },
            "language": "en",
        }

        if self._is_ws_open():
            await self.ws.send(json.dumps(message))

    async def finalize_context(self, context_id: str) -> None:
        await self.send_chunk(context_id, "", False)

    async def cancel_context(self, context_id: str) -> None:
        self.active_contexts.discard(context_id)
        if self._is_ws_open():
            try:
                await self.ws.send(json.dumps({
                    "context_id": context_id,
                    "cancel": True
                }))
            except Exception:
                pass

    async def cancel_all(self) -> None:
        # Create a list of contexts to cancel to avoid modifying set during iteration
        for ctx_id in list(self.active_contexts):
            await self.cancel_context(ctx_id)
        self.active_contexts.clear()

    async def disconnect(self) -> None:
        await self.cancel_all()
        if self.receive_task:
            self.receive_task.cancel()
            self.receive_task = None
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
