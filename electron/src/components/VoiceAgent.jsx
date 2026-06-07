import { useState, useCallback, useEffect, useRef } from "react";
import { useSocket } from "@/hooks/useSocket";
import { useDeepgramSTT } from "@/hooks/useDeepgramSTT";
import { useAudioPlayer } from "@/hooks/useAudioPlayer";
import { MicButton } from "./MicButton";
import { StatusIndicator } from "./StatusIndicator";
import { Transcript } from "./Transcript";

export function VoiceAgent() {
  const [entries, setEntries] = useState([]);
  const [streamingText, setStreamingText] = useState("");
  const [agentState, setAgentState] = useState("idle");
  const [error, setError] = useState(null);
  const [hasInteracted, setHasInteracted] = useState(false);
  const [language, setLanguage] = useState("en");
  const [inputValue, setInputValue] = useState("");

  const streamingTextRef = useRef("");
  const scrollRef = useRef(null);
  const messageCountRef = useRef(0);
  const languageRef = useRef(language);

  useEffect(() => {
    languageRef.current = language;
  }, [language]);

  const {
    isConnected,
    sendMessage,
    stopAudio,
    serverState,
    onAssistantText,
    onAudioChunk,
    onAudioDone,
    onError,
    onConsoleLog,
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
    messageCountRef.current++;
    console.log("[VoiceAgent] Final transcript (#" + messageCountRef.current + "):", text.trim());

    // First message is just the greeting trigger — send to server but hide from UI
    if (messageCountRef.current === 1) {
      sendMessageRef.current(text.trim());
      return;
    }

    setHasInteracted(true);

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
      console.log("[VoiceAgent] assistant_text:", { text: text.slice(0, 80), done });
      // Suppress UI for the first (greeting) exchange
      if (messageCountRef.current <= 1) {
        if (done) {
          streamingTextRef.current = "";
          setStreamingText("");
        }
        return;
      }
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
      console.log("[VoiceAgent] audio_chunk received, length:", data.length);
      if (languageRef.current !== "ne") {
        playChunk(data);
      }
    });

    onAudioDone(() => {
      console.log("[VoiceAgent] audio_done");
    });

    onError((message) => {
      console.error("[VoiceAgent] error:", message);
      setError(message);
      setTimeout(() => setError(null), 5000);
    });

    onConsoleLog((message) => {
      console.log("[VoiceAgent] console_log:", message);
      // Suppress UI for the first (greeting) exchange
      if (messageCountRef.current <= 1) return;
      setEntries((prev) => [...prev, {
        id: crypto.randomUUID(),
        role: "console",
        text: message,
        timestamp: Date.now(),
      }]);
    });
  }, [onAssistantText, onAudioChunk, onAudioDone, onError, onConsoleLog, playChunk]);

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

  // Mark as interacted as soon as user starts speaking (skip first greeting message)
  useEffect(() => {
    if (interimTranscript && !hasInteracted && messageCountRef.current >= 1) {
      setHasInteracted(true);
    }
  }, [interimTranscript, hasInteracted]);

  // Auto-scroll chat log to bottom
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [entries, streamingText]);

  // Initialize audio context when connected (STT starts closed — user clicks mic to begin)
  const prevConnectedRef = useRef(false);
  useEffect(() => {
    if (isConnected && !prevConnectedRef.current) {
      console.log("[VoiceAgent] Connected — initializing audio (STT off until mic click)");
      initAudio();
    }
    prevConnectedRef.current = isConnected;
  }, [isConnected, initAudio]);

  const handleMicClick = useCallback(() => {
    if (typeof window !== "undefined" && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }
    initAudio();
    if (isListening) {
      stopListening();
    } else {
      startListening();
    }
  }, [isListening, startListening, stopListening, initAudio]);

  const handleTextSubmit = useCallback((e) => {
    e.preventDefault();
    if (!inputValue.trim() || !isConnected) return;

    messageCountRef.current++;
    setHasInteracted(true);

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
    <div style={{ 
      width: '700px', 
      height: '350px', 
      display: 'flex', 
      flexDirection: 'column',
      position: 'relative',
      background: 'transparent',
      overflow: 'hidden',
    }}>
      {/* Title - top left */}
      <div style={{ 
        position: 'absolute',
        top: '16px',
        left: '16px',
        zIndex: 20,
        pointerEvents: 'none'
      }}>
        <span style={{ 
          color: 'rgba(255, 255, 255, 0.5)', 
          fontSize: '13px', 
          fontWeight: '500',
          letterSpacing: '-0.4px',
          fontFamily: '"SF Pro Rounded", "SF Pro Display", "SF Pro Text", -apple-system, BlinkMacSystemFont, system-ui, sans-serif',
          textShadow: '0 1px 3px rgba(0,0,0,0.5)'
        }}>
        VisionOS
        </span>
      </div>

      {/* Language Selector - top center/right */}
      <div style={{ 
        position: 'absolute',
        top: '10px',
        right: '36px',
        zIndex: 20,
        display: 'flex',
        background: 'rgba(255, 255, 255, 0.08)',
        padding: '2px',
        borderRadius: '20px',
        border: '1px solid rgba(255, 255, 255, 0.15)',
        backdropFilter: 'blur(10px)',
      }}>
        <button
          onClick={() => {
            if (typeof window !== "undefined" && window.speechSynthesis) {
              window.speechSynthesis.cancel();
            }
            setLanguage("en");
          }}
          style={{
            padding: '3px 10px',
            fontSize: '11px',
            color: language === 'en' ? '#fff' : 'rgba(255, 255, 255, 0.5)',
            background: language === 'en' ? 'rgba(255, 255, 255, 0.15)' : 'transparent',
            border: 'none',
            borderRadius: '15px',
            cursor: 'pointer',
            fontWeight: '500',
            fontFamily: '"SF Pro Rounded", -apple-system, system-ui',
            transition: 'all 0.2s ease',
          }}
        >
          🇺🇸 EN
        </button>
        <button
          onClick={() => {
            if (typeof window !== "undefined" && window.speechSynthesis) {
              window.speechSynthesis.cancel();
            }
            setLanguage("ne");
          }}
          style={{
            padding: '3px 10px',
            fontSize: '11px',
            color: language === 'ne' ? '#fff' : 'rgba(255, 255, 255, 0.5)',
            background: language === 'ne' ? 'rgba(255, 255, 255, 0.15)' : 'transparent',
            border: 'none',
            borderRadius: '15px',
            cursor: 'pointer',
            fontWeight: '500',
            fontFamily: '"SF Pro Rounded", -apple-system, system-ui',
            transition: 'all 0.2s ease',
          }}
        >
          🇳🇵 NE
        </button>
      </div>

      {/* Status dot - top right */}
      <div style={{ 
        position: 'absolute',
        top: '16px',
        right: '16px',
        zIndex: 20,
        pointerEvents: 'none'
      }}>
        <div style={{
          width: '10px',
          height: '10px',
          borderRadius: '50%',
          background: isListening ? '#10b981' : (isConnected ? '#6b7280' : '#ef4444'),
          boxShadow: isListening ? '0 0 12px rgba(16, 185, 129, 0.8)' : 'none',
        }} />
      </div>

      {/* Draggable area - top bar */}
      <div 
        className="drag-region"
        style={{ 
          position: 'absolute',
          top: 0,
          left: 0,
          right: 0,
          height: '50px',
          zIndex: 10,
          cursor: 'move',
          pointerEvents: 'auto'
        }}
      />

      {/* Content area */}
      <div 
        ref={scrollRef}
        style={{ 
          position: 'absolute',
          top: '45px',
          left: 0,
          right: 0,
          bottom: '72px',
          display: 'flex',
          flexDirection: 'column',
          justifyContent: ((interimTranscript && hasInteracted) || (entries.length === 0 && !streamingText && !hasInteracted)) ? 'center' : 'flex-end',
          alignItems: ((interimTranscript && hasInteracted) || (entries.length === 0 && !streamingText && !hasInteracted)) ? 'center' : 'stretch',
          padding: '8px 24px 8px 24px',
          overflowY: 'auto',
          overflowX: 'hidden',
          zIndex: 5,
        }} 
        className="custom-scrollbar"
      >

        {/* Live speech — centered takeover (hidden for first greeting exchange) */}
        {interimTranscript && hasInteracted ? (
          <div style={{ 
            textAlign: 'center',
            color: 'white',
            fontSize: '20px',
            fontWeight: '300',
            opacity: 0.85,
            textShadow: '0 2px 4px rgba(0,0,0,0.8)',
            maxWidth: '580px',
            lineHeight: '1.4',
            alignSelf: 'center',
            fontFamily: '"SF Pro Rounded", "SF Pro Display", -apple-system, BlinkMacSystemFont, system-ui, sans-serif',
          }}>
            {interimTranscript}
          </div>
        ) : entries.length === 0 && !streamingText && !hasInteracted ? (
          /* Greeting when no conversation yet */
          <div style={{ 
            textAlign: 'center',
            color: 'white',
            fontSize: '28px',
            fontWeight: '300',
            opacity: 0.9,
            textShadow: '0 2px 4px rgba(0,0,0,0.8)',
            alignSelf: 'center',
            fontFamily: '"SF Pro Rounded", "SF Pro Display", -apple-system, BlinkMacSystemFont, system-ui, sans-serif',
          }}>
            Hello, Jordan.
          </div>
        ) : (
          /* Chat log */
          <div style={{ 
            display: 'flex', 
            flexDirection: 'column', 
            gap: '6px',
            width: '100%',
          }}>
            {entries.map((entry) => (
              <div
                key={entry.id}
                style={{
                  display: 'flex',
                  justifyContent: entry.role === 'user' ? 'flex-end' : 'flex-start',
                }}
              >
                {entry.role === 'console' ? (
                  <div style={{
                    padding: '2px 0',
                    fontSize: '11px',
                    color: 'rgba(255,255,255,0.4)',
                    fontStyle: 'italic',
                    lineHeight: '1.4',
                    maxWidth: '90%',
                    textShadow: '0 1px 2px rgba(0,0,0,0.3)',
                    fontWeight: '400',
                  }}>
                    {entry.text}
                  </div>
                ) : (
                  <div style={{
                    padding: '6px 12px',
                    borderRadius: '12px',
                    fontSize: '13px',
                    color: entry.role === 'user' ? 'rgba(255,255,255,0.7)' : 'rgba(255,255,255,0.9)',
                    background: entry.role === 'user' 
                      ? 'rgba(255, 255, 255, 0.08)' 
                      : 'rgba(255, 255, 255, 0.12)',
                    lineHeight: '1.5',
                    maxWidth: '80%',
                    textShadow: '0 1px 2px rgba(0,0,0,0.4)',
                    fontWeight: '400',
                  }}>
                    {entry.text}
                  </div>
                )}
              </div>
            ))}

            {/* Streaming assistant response — appears as latest bubble */}
            {streamingText && (
              <div style={{ display: 'flex', justifyContent: 'flex-start' }}>
                <div style={{
                  padding: '6px 12px',
                  borderRadius: '12px',
                  fontSize: '13px',
                  color: 'rgba(255,255,255,0.9)',
                  background: 'rgba(255, 255, 255, 0.12)',
                  lineHeight: '1.5',
                  maxWidth: '80%',
                  textShadow: '0 1px 2px rgba(0,0,0,0.4)',
                  fontWeight: '400',
                }}>
                  {streamingText}
                  <span style={{ 
                    display: 'inline-block', 
                    width: '2px', 
                    height: '14px', 
                    background: 'white',
                    marginLeft: '4px',
                    verticalAlign: 'middle',
                    animation: 'blink 1s infinite'
                  }} />
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Bottom controls - chat input + mic + mute */}
      <div
        className="no-drag"
        style={{
          position: 'absolute',
          bottom: '16px',
          left: '24px',
          right: '24px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          gap: '12px',
          pointerEvents: 'auto',
          zIndex: 20
        }}
      >
        {/* Chat input form */}
        <form onSubmit={handleTextSubmit} style={{ flex: 1, maxWidth: '480px' }}>
          <div style={{
            display: 'flex',
            alignItems: 'center',
            background: 'rgba(255, 255, 255, 0.08)',
            border: '1px solid rgba(255, 255, 255, 0.15)',
            borderRadius: '20px',
            padding: '4px 10px 4px 16px',
            backdropFilter: 'blur(10px)',
          }}>
            <input
              type="text"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder={language === "en" ? "Type a message..." : "केही लेख्नुहोस्..."}
              style={{
                flex: 1,
                background: 'transparent',
                border: 'none',
                outline: 'none',
                color: 'rgba(255, 255, 255, 0.9)',
                fontSize: '13px',
                fontFamily: '"SF Pro Rounded", -apple-system, system-ui',
              }}
            />
            <button
              type="submit"
              disabled={!inputValue.trim() || !isConnected}
              style={{
                background: 'rgba(255, 255, 255, 0.15)',
                border: 'none',
                borderRadius: '50%',
                width: '24px',
                height: '24px',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                cursor: 'pointer',
                opacity: (!inputValue.trim() || !isConnected) ? 0.4 : 1,
                transition: 'all 0.2s ease',
              }}
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" style={{ transform: 'rotate(90deg)' }}>
                <line x1="22" y1="2" x2="11" y2="13"></line>
                <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
              </svg>
            </button>
          </div>
        </form>

        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          {/* Mute button - only visible when listening */}
          {isListening && (
            <div
              onClick={toggleMute}
              style={{
                width: '36px',
                height: '36px',
                borderRadius: '50%',
                background: isMuted ? 'rgba(234, 179, 8, 0.35)' : 'rgba(255, 255, 255, 0.12)',
                backdropFilter: 'blur(12px)',
                border: isMuted ? '2px solid rgba(234, 179, 8, 0.6)' : '2px solid rgba(255, 255, 255, 0.25)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                cursor: 'pointer',
                transition: 'all 0.3s ease',
                boxShadow: isMuted ? '0 0 16px rgba(234, 179, 8, 0.4)' : '0 2px 8px rgba(0,0,0,0.2)',
              }}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                {isMuted ? (
                  <>
                    <line x1="1" y1="1" x2="23" y2="23" />
                    <path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6" />
                    <path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2c0 .76-.12 1.5-.35 2.18" />
                    <line x1="12" y1="19" x2="12" y2="22" />
                    <line x1="8" y1="22" x2="16" y2="22" />
                  </>
                ) : (
                  <>
                    <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z" />
                    <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
                    <line x1="12" y1="19" x2="12" y2="22" />
                    <line x1="8" y1="22" x2="16" y2="22" />
                  </>
                )}
              </svg>
            </div>
          )}

          {/* Mic button */}
          <div
            onClick={handleMicClick}
            style={{
              cursor: isConnected ? 'pointer' : 'not-allowed',
              opacity: isConnected ? 1 : 0.5,
            }}
          >
            <div style={{
              width: '42px',
              height: '42px',
              borderRadius: '50%',
              background: isListening ? 'rgba(239, 68, 68, 0.4)' : 'rgba(255, 255, 255, 0.2)',
              backdropFilter: 'blur(12px)',
              border: '2px solid rgba(255, 255, 255, 0.4)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              transition: 'all 0.3s ease',
              boxShadow: isListening ? '0 0 24px rgba(239, 68, 68, 0.6)' : '0 4px 12px rgba(0,0,0,0.3)'
            }}>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                {isListening ? (
                  <rect x="9" y="9" width="6" height="6" />
                ) : (
                  <>
                    <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z" />
                    <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
                    <line x1="12" y1="19" x2="12" y2="22" />
                    <line x1="8" y1="22" x2="16" y2="22" />
                  </>
                )}
              </svg>
            </div>
          </div>
        </div>
      </div>

      {error && (
        <div style={{
          position: 'absolute',
          bottom: '80px',
          left: '50%',
          transform: 'translateX(-50%)',
          padding: '10px 16px',
          background: 'rgba(239, 68, 68, 0.9)',
          backdropFilter: 'blur(12px)',
          border: '1px solid rgba(239, 68, 68, 0.6)',
          borderRadius: '10px',
          color: 'white',
          fontSize: '12px',
          fontWeight: '500',
          boxShadow: '0 4px 16px rgba(0,0,0,0.4)',
          whiteSpace: 'nowrap',
          zIndex: 20
        }}>
          {error}
        </div>
      )}
    </div>
  );
}
