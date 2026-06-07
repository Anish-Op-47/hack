import re
import time
import asyncio
from typing import Dict, Any, List, Optional, Set

SYSTEM_PROMPT = (
    "You are a friendly, helpful voice assistant. Keep your responses conversational, concise, and natural "
    "— as if you're chatting with a friend. Aim for 1-3 sentences unless the user asks for detail. "
    "Avoid markdown formatting, bullet points, or numbered lists since your responses will be spoken aloud. "
    "Use natural pauses and conversational language."
)

SENTENCE_END = re.compile(r'[.?!]\s')
CLAUSE_END = re.compile(r'[,;:]\s')

FIRST_FLUSH_MIN = 40
NORMAL_FLUSH_MIN = 60
MAX_BUFFER = 150

class VoicePipeline:
    def __init__(self, llm, tts, socket_id: str, sio):
        self.llm = llm
        self.tts = tts
        self.socket_id = socket_id
        self.sio = sio
        self.conversation_history = []
        self.abort_event = asyncio.Event()
        self.current_context_id = None
        self.interim_context_ids = set()
        self.last_interim_phrase = ""
        self.last_interim_time = 0.0
        self.state = "idle"
        self.generating = False

        # Set callbacks on TTS
        self.tts.set_callbacks(self._on_chunk, self._on_done)

    async def _on_chunk(self, context_id: str, audio_base64: str) -> None:
        if context_id == self.current_context_id or context_id in self.interim_context_ids:
            await self.sio.emit("audio_chunk", {"data": audio_base64}, to=self.socket_id)

    async def _on_done(self, context_id: str) -> None:
        if context_id in self.interim_context_ids:
            self.interim_context_ids.discard(context_id)
            return
        if context_id == self.current_context_id:
            self.current_context_id = None
            await self.sio.emit("audio_done", {}, to=self.socket_id)
            self.state = "idle"
            await self.sio.emit("status", {"state": "idle"}, to=self.socket_id)

    async def speak_interim(self, text: str) -> None:
        now = time.time()
        GLOBAL_COOLDOWN = 2.0
        DEDUP_COOLDOWN = 4.0

        if now - self.last_interim_time < GLOBAL_COOLDOWN:
            return
        if text == self.last_interim_phrase and now - self.last_interim_time < DEDUP_COOLDOWN:
            return

        self.last_interim_phrase = text
        self.last_interim_time = now

        try:
            print(f"[Pipeline] Interim speech: \"{text}\"")
            context_id = self.tts.create_context()
            self.interim_context_ids.add(context_id)
            await self.sio.emit("interim_text", {"text": text}, to=self.socket_id)
            await self.tts.send_chunk(context_id, text, True)
            await self.tts.finalize_context(context_id)
        except Exception as e:
            print(f"[Pipeline] Interim speech error (non-fatal): {e}")

    async def process_supervisor_response(self, response_text: str) -> None:
        await self.abort()
        self.abort_event.clear()

        self.state = "thinking"
        await self.sio.emit("status", {"state": "thinking"}, to=self.socket_id)

        # Check if the response contains Devanagari (Nepali/Hindi) characters
        is_nepali = bool(re.search(r'[\u0900-\u097F]', response_text))

        await self.sio.emit("assistant_text", {"text": response_text, "done": False}, to=self.socket_id)

        if is_nepali:
            # For Nepali, skip Cartesia TTS and signal done immediately
            await self.sio.emit("assistant_text", {"text": "", "done": True}, to=self.socket_id)
            await self.sio.emit("audio_done", {}, to=self.socket_id)
            self.state = "idle"
            await self.sio.emit("status", {"state": "idle"}, to=self.socket_id)
            return

        context_id = self.tts.create_context()
        self.current_context_id = context_id

        # Split into sentences for TTS chunking
        sentences = re.split(r'(?<=[.!?])\s+', response_text)
        if not sentences:
            sentences = [response_text]

        self.state = "speaking"
        self.generating = False
        await self.sio.emit("status", {"state": "speaking", "generating": False}, to=self.socket_id)

        chunks_sent = 0
        try:
            for sentence in sentences:
                if self.abort_event.is_set():
                    break
                trimmed = sentence.strip()
                if not trimmed:
                    continue
                await self.tts.send_chunk(context_id, trimmed, True)
                chunks_sent += 1

            if not self.abort_event.is_set() and chunks_sent > 0:
                await self.tts.finalize_context(context_id)

            if not self.abort_event.is_set():
                await self.sio.emit("assistant_text", {"text": "", "done": True}, to=self.socket_id)

            # If no audio was sent, go idle immediately
            if chunks_sent == 0 and not self.abort_event.is_set():
                self.current_context_id = None
                await self.sio.emit("audio_done", {}, to=self.socket_id)
                self.state = "idle"
                await self.sio.emit("status", {"state": "idle"}, to=self.socket_id)
        except Exception as e:
            if not self.abort_event.is_set():
                print(f"[Pipeline] Supervisor TTS error: {e}")
                await self.sio.emit("error", {"message": str(e) or "Pipeline error"}, to=self.socket_id)
                await self.sio.emit("assistant_text", {"text": "", "done": True}, to=self.socket_id)
                self.current_context_id = None
                await self.sio.emit("audio_done", {}, to=self.socket_id)
                self.state = "idle"
                await self.sio.emit("status", {"state": "idle"}, to=self.socket_id)

    async def abort(self) -> None:
        self.abort_event.set()
        self.state = "idle"
        self.generating = False
        if self.current_context_id:
            await self.tts.cancel_context(self.current_context_id)
            self.current_context_id = None
        for id in list(self.interim_context_ids):
            await self.tts.cancel_context(id)
        self.interim_context_ids.clear()

    async def connect(self) -> None:
        await self.tts.connect()

    async def disconnect(self) -> None:
        await self.abort()
        await self.tts.disconnect()
