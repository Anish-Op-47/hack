"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { useSocket } from "@/hooks/useSocket";
import { useDeepgramSTT } from "@/hooks/useDeepgramSTT";
import { useAudioPlayer } from "@/hooks/useAudioPlayer";
import { MicButton } from "./MicButton";
import { StatusIndicator } from "./StatusIndicator";
import { Transcript } from "./Transcript";
import { VolumeX, Volume2 } from "lucide-react";

export function VoiceAgent() {
  const [entries, setEntries] = useState([]);
  const [streamingText, setStreamingText] = useState("");
  const [agentState, setAgentState] = useState("idle");
  const [error, setError] = useState(null);
  const [hasMounted, setHasMounted] = useState(false);
  const [language, setLanguage] = useState("en");
  const [inputValue, setInputValue] = useState("");

  useEffect(() => setHasMounted(true), []);

  const streamingTextRef = useRef("");
  const serverStateRef = useRef("idle");
  const serverGeneratingRef = useRef(true);
  const languageRef = useRef(language);

  useEffect(() => {
    languageRef.current = language;
  }, [language]);

  const {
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
  } = useSocket();

  const { playChunk, stopPlayback, initAudio, isPlaying } = useAudioPlayer();

  // Stable refs for functions used in barge-in callback
  const stopAudioRef = useRef(stopAudio);
  const stopPlaybackRef = useRef(stopPlayback);
  const sendMessageRef = useRef(sendMessage);
  const isPlayingRef = useRef(isPlaying);
  useEffect(() => {
    stopAudioRef.current = stopAudio;
    stopPlaybackRef.current = stopPlayback;
    sendMessageRef.current = sendMessage;
    isPlayingRef.current = isPlaying;
  }, [stopAudio, stopPlayback, sendMessage, isPlaying]);

  // Instant barge-in: any speech detected → kill audio immediately
  const handleBargeIn = useCallback(() => {
    const isSpeakingNe = typeof window !== "undefined" && window.speechSynthesis && window.speechSynthesis.speaking;
    if (!isPlayingRef.current() && !isSpeakingNe) return;

    // Stop local audio playback instantly
    stopPlaybackRef.current();

    // Stop client speech synthesis (Nepali)
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }

    // Tell server to abort pipeline (stops LLM + TTS)
    stopAudioRef.current();

    // Finalize any in-progress streaming assistant text
    const pendingText = streamingTextRef.current;
    if (pendingText) {
      setEntries((prev) => [...prev, {
        id: crypto.randomUUID(),
        role: "assistant",
        text: pendingText,
        timestamp: Date.now(),
      }]);
      setStreamingText("");
      streamingTextRef.current = "";
    }
  }, []);

  // On final transcript — send the complete user message
  const handleFinalTranscript = useCallback((text) => {
    if (!text.trim()) return;

    const entry = {
      id: crypto.randomUUID(),
      role: "user",
      text: text.trim(),
      timestamp: Date.now(),
    };
    setEntries((prev) => [...prev, entry]);

    sendMessageRef.current(text.trim());
  }, []);

  const {
    isListening,
    interimTranscript,
    startListening,
    stopListening,
    isSupported,
    isMuted,
    toggleMute,
  } = useDeepgramSTT(handleFinalTranscript, handleBargeIn, socketRef, language);

  // Wire up socket event handlers
  useEffect(() => {
    onAssistantText((text, done) => {
      if (done) {
        const finalText = streamingTextRef.current;
        if (finalText) {
          const entry = {
            id: crypto.randomUUID(),
            role: "assistant",
            text: finalText,
            timestamp: Date.now(),
          };
          setEntries((prev) => [...prev, entry]);
          setStreamingText("");
          streamingTextRef.current = "";

          // Play Nepali Speech Synthesis client-side
          if (languageRef.current === "ne") {
            if (typeof window !== "undefined" && window.speechSynthesis) {
              window.speechSynthesis.cancel();
              const utterance = new SpeechSynthesisUtterance(finalText);
              utterance.lang = "ne-NP";
              window.speechSynthesis.speak(utterance);
            }
          }
        }
      } else {
        streamingTextRef.current += text;
        setStreamingText(streamingTextRef.current);
      }
    });

    onAudioChunk((data) => {
      // Only play chunks if not in Nepali mode (Cartesia does not support Nepali)
      if (languageRef.current !== "ne") {
        playChunk(data);
      }
    });

    onAudioDone(() => {
      // Buffers will drain naturally
    });

    onError((message) => {
      setError(message);
      setTimeout(() => setError(null), 5000);
    });
  }, [onAssistantText, onAudioChunk, onAudioDone, onError, playChunk]);

  // Derive combined state
  useEffect(() => {
    let next;
    if (serverState === "thinking" || serverState === "speaking") {
      next = serverState;
    } else if (isListening) {
      next = "listening";
    } else {
      next = "idle";
    }
    setAgentState(next);
  }, [isListening, serverState]);

  const handleMicClick = useCallback(() => {
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }
    if (isListening) {
      stopListening();
    } else {
      // Init audio playback context only when starting — not before getUserMedia
      initAudio();
      startListening();
    }
  }, [isListening, startListening, stopListening, initAudio]);

  const handleTextSubmit = useCallback((e) => {
    e.preventDefault();
    if (!inputValue.trim() || !isConnected) return;

    if (isPlayingRef.current()) {
      stopPlaybackRef.current();
      stopAudioRef.current();
    }
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }

    const text = inputValue.trim();
    setInputValue("");

    const entry = {
      id: crypto.randomUUID(),
      role: "user",
      text,
      timestamp: Date.now(),
    };
    setEntries((prev) => [...prev, entry]);
    sendMessageRef.current(text);
  }, [inputValue, isConnected]);

  return (
    <div className="flex flex-col h-screen bg-gray-950">
      {/* Header */}
      <div className="flex items-center justify-between px-6 py-4 border-b border-gray-800/50">
        <h1 className="text-lg font-semibold text-gray-100">Voice Agent</h1>
        <div className="flex items-center gap-4">
          <div className="flex bg-gray-950/60 p-0.5 rounded-full border border-gray-800/80 backdrop-blur-md">
            <button
              onClick={() => {
                if (typeof window !== "undefined" && window.speechSynthesis) {
                  window.speechSynthesis.cancel();
                }
                setLanguage("en");
              }}
              className={`px-3 py-1 text-xs rounded-full font-medium transition-all ${
                language === "en"
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/30"
                  : "text-gray-400 hover:text-gray-200"
              }`}
            >
              🇺🇸 English
            </button>
            <button
              onClick={() => {
                if (typeof window !== "undefined" && window.speechSynthesis) {
                  window.speechSynthesis.cancel();
                }
                setLanguage("ne");
              }}
              className={`px-3 py-1 text-xs rounded-full font-medium transition-all ${
                language === "ne"
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/30"
                  : "text-gray-400 hover:text-gray-200"
              }`}
            >
              🇳🇵 Nepali
            </button>
          </div>
          <StatusIndicator state={agentState} isConnected={isConnected} />
        </div>
      </div>

      {/* Transcript */}
      <Transcript entries={entries} streamingText={streamingText} />

      {/* Interim transcript */}
      {interimTranscript && (
        <div className="px-6 py-2 text-sm text-gray-400 italic text-center">
          {interimTranscript}
        </div>
      )}

      {/* Error banner */}
      {error && (
        <div className="mx-6 mb-2 px-4 py-2 bg-red-900/30 border border-red-700/30 rounded-lg text-red-300 text-sm text-center">
          {error}
        </div>
      )}

      {/* Mic & Input area */}
      <div className="flex flex-col items-center gap-4 py-6 border-t border-gray-800/50">
        {/* Chat input form */}
        <form onSubmit={handleTextSubmit} className="w-full max-w-xl px-6 mb-2">
          <div className="flex items-center bg-gray-900/50 border border-gray-800/60 rounded-full px-4 py-1.5 focus-within:border-indigo-500/80 focus-within:ring-2 focus-within:ring-indigo-500/20 transition-all backdrop-blur-md">
            <input
              type="text"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder={language === "en" ? "Type a message..." : "केही लेख्नुहोस्..."}
              className="flex-1 bg-transparent border-none outline-none text-sm text-gray-200 placeholder-gray-500 px-2 py-1"
            />
            <button
              type="submit"
              disabled={!inputValue.trim() || !isConnected}
              className="p-1.5 rounded-full bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-40 disabled:hover:bg-indigo-600 transition-colors"
            >
              <svg className="w-4 h-4 transform rotate-90" fill="none" stroke="currentColor" strokeWidth="2.5" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
              </svg>
            </button>
          </div>
        </form>

        <div className="flex items-center gap-4">
          <MicButton
            isListening={isListening}
            onClick={handleMicClick}
            disabled={!isConnected || !isSupported}
          />
          {isListening && (
            <button
              onClick={toggleMute}
              className={`p-3 rounded-full transition-colors ${
                isMuted
                  ? "bg-yellow-500/20 text-yellow-400 hover:bg-yellow-500/30"
                  : "bg-gray-700/50 text-gray-400 hover:bg-gray-700/70"
              }`}
              title={isMuted ? "Unmute — resume transcription" : "Mute — suppress transcription"}
            >
              {isMuted ? <VolumeX size={20} /> : <Volume2 size={20} />}
            </button>
          )}
        </div>
        {hasMounted && !isSupported && (
          <p className="text-xs text-gray-500">
            Microphone access is required for voice input.
          </p>
        )}
      </div>
    </div>
  );
}
