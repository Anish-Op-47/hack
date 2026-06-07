import asyncio
import json
import sys
import websockets

class DeepgramSTT:
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.ws = None
        self.is_open = False
        self.pending_audio = []
        self.keep_alive_task = None
        self.receive_task = None

    async def start(self, socket_id, sio) -> None:
        await self.stop()
        
        url = (
            "wss://api.deepgram.com/v1/listen"
            "?model=nova-3"
            "&language=en-US"
            "&smart_format=true"
            "&interim_results=true"
            "&utterance_end_ms=1500"
            "&vad_events=true"
            "&endpointing=600"
        )
        headers = {
            "Authorization": f"Token {self.api_key}"
        }

        try:
            self.ws = await websockets.connect(url, additional_headers=headers)
            self.is_open = True
            print("[Deepgram] Connection opened")

            # Flush pending audio
            for chunk in self.pending_audio:
                await self.ws.send(chunk)
            self.pending_audio = []

            # Start background tasks
            self.receive_task = asyncio.create_task(self._receive_loop(socket_id, sio))
            self.keep_alive_task = asyncio.create_task(self._keep_alive_loop())
        except Exception as e:
            print(f"[Deepgram] Connection error: {e}", file=sys.stderr)
            self.is_open = False

    async def _receive_loop(self, socket_id, sio) -> None:
        reconnect_attempts = 0
        max_reconnects = 3
        while True:
            try:
                async for message in self.ws:
                    reconnect_attempts = 0  # Reset on successful message
                    data = json.loads(message)
                    
                    # Robust check if data is a list
                    if isinstance(data, list):
                        print(f"[Deepgram] Received unexpected list message: {data}", file=sys.stderr)
                        continue

                    # Check for transcript
                    channel = data.get("channel", {})
                    
                    # Robust check if channel is a list
                    if isinstance(channel, list):
                        if len(channel) > 0:
                            channel = channel[0]
                        else:
                            channel = {}

                    alternatives = channel.get("alternatives", []) if isinstance(channel, dict) else []
                    if alternatives and isinstance(alternatives, list):
                        alt = alternatives[0]
                        if isinstance(alt, dict):
                            transcript = alt.get("transcript", "")
                            if transcript:
                                await sio.emit("stt_transcript", {
                                    "text": transcript,
                                    "is_final": bool(data.get("is_final")),
                                    "speech_final": bool(data.get("speech_final")),
                                }, to=socket_id)

                    # Check speech started
                    if data.get("type") == "SpeechStarted":
                        await sio.emit("stt_speech_started", {}, to=socket_id)

                    # Check utterance end
                    if data.get("type") == "UtteranceEnd":
                        await sio.emit("stt_utterance_end", {}, to=socket_id)
                        
            except Exception as e:
                print(f"[Deepgram] Receive loop error: {e}", file=sys.stderr)

            # Connection dropped — try to reconnect
            if not self.is_open:
                break
                
            reconnect_attempts += 1
            if reconnect_attempts > max_reconnects:
                print(f"[Deepgram] Max reconnect attempts reached, giving up", file=sys.stderr)
                self.is_open = False
                break
            
            wait_time = min(2 ** reconnect_attempts, 10)
            print(f"[Deepgram] Reconnecting in {wait_time}s (attempt {reconnect_attempts}/{max_reconnects})")
            await asyncio.sleep(wait_time)
            
            try:
                url = (
                    "wss://api.deepgram.com/v1/listen"
                    "?model=nova-3"
                    "&language=en-US"
                    "&smart_format=true"
                    "&interim_results=true"
                    "&utterance_end_ms=1500"
                    "&vad_events=true"
                    "&endpointing=600"
                )
                headers = {"Authorization": f"Token {self.api_key}"}
                self.ws = await websockets.connect(url, additional_headers=headers)
                print(f"[Deepgram] Reconnected successfully")
                # Flush any pending audio
                for chunk in self.pending_audio:
                    await self.ws.send(chunk)
                self.pending_audio = []
            except Exception as re_err:
                print(f"[Deepgram] Reconnect failed: {re_err}", file=sys.stderr)

    async def _keep_alive_loop(self) -> None:
        try:
            while self.is_open:
                await asyncio.sleep(8)
                if self.ws and self.is_open:
                    await self.ws.send(json.dumps({"type": "KeepAlive"}))
        except Exception:
            pass

    async def send_audio(self, data: bytes) -> None:
        if self.is_open and self.ws:
            await self.ws.send(data)
        else:
            self.pending_audio.append(data)

    async def stop(self) -> None:
        self.is_open = False
        if self.keep_alive_task:
            self.keep_alive_task.cancel()
            self.keep_alive_task = None
        if self.receive_task:
            self.receive_task.cancel()
            self.receive_task = None
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
        self.pending_audio = []
