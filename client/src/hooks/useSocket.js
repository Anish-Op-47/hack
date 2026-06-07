"use client";

import { useEffect, useRef, useCallback, useState } from "react";
import { io } from "socket.io-client";

const SERVER_URL = process.env.NEXT_PUBLIC_SERVER_URL || "http://localhost:3001";

export function useSocket() {
  const socketRef = useRef(null);
  const [isConnected, setIsConnected] = useState(false);
  const [serverState, setServerState] = useState("idle");
  const [serverGenerating, setServerGenerating] = useState(true);

  const assistantTextCb = useRef(null);
  const audioChunkCb = useRef(null);
  const audioDoneCb = useRef(null);
  const errorCb = useRef(null);

  useEffect(() => {
    const socket = io(SERVER_URL, { transports: ["websocket"] });
    socketRef.current = socket;

    socket.on("connect", () => setIsConnected(true));
    socket.on("disconnect", () => setIsConnected(false));

    socket.on("status", (payload) => {
      setServerState(payload.state);
      if (payload.generating === false) {
        setServerGenerating(false);
      } else if (payload.state === "thinking" || payload.state === "speaking") {
        setServerGenerating(true);
      }
    });

    socket.on("assistant_text", (payload) => {
      assistantTextCb.current?.(payload.text, payload.done);
    });

    socket.on("audio_chunk", (payload) => {
      audioChunkCb.current?.(payload.data);
    });

    socket.on("audio_done", () => {
      audioDoneCb.current?.();
    });

    socket.on("error", (payload) => {
      errorCb.current?.(payload.message);
    });

    return () => {
      socket.disconnect();
    };
  }, []);

  const sendMessage = useCallback((text) => {
    socketRef.current?.emit("user_message", { text });
  }, []);

  const stopAudio = useCallback(() => {
    socketRef.current?.emit("stop_audio", {});
  }, []);

  const onAssistantText = useCallback(
    (cb) => {
      assistantTextCb.current = cb;
    },
    []
  );

  const onAudioChunk = useCallback((cb) => {
    audioChunkCb.current = cb;
  }, []);

  const onAudioDone = useCallback((cb) => {
    audioDoneCb.current = cb;
  }, []);

  const onError = useCallback((cb) => {
    errorCb.current = cb;
  }, []);

  return {
    isConnected,
    sendMessage,
    stopAudio,
    serverState,
    serverGenerating,
    onAssistantText,
    onAudioChunk,
    onAudioDone,
    onError,
    socketRef,
  };
}
