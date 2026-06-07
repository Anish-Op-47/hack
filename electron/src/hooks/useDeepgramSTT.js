import { useRef, useState, useCallback, useEffect } from "react";

/**
 * Deepgram STT via server relay.
 *
 * Flow: Mic → MediaRecorder (WebM/Opus) → socket.io → server → Deepgram WS
 *       Deepgram → server → socket.io → this hook (transcript + VAD events)
 */
export function useDeepgramSTT(
  onFinalTranscript,
  onBargeIn,
  socketRef,
  language = "en"
) {
  const [isListening, setIsListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState("");
  const [isMuted, setIsMuted] = useState(false);
  const isMutedRef = useRef(false);

  const mediaRecorderRef = useRef(null);
  const streamRef = useRef(null);
  const recognitionRef = useRef(null);
  const onFinalRef = useRef(onFinalTranscript);
  const onBargeInRef = useRef(onBargeIn);
  const finalSegmentsRef = useRef([]);
  const listenersAttachedRef = useRef(false);

  const isSupported =
    typeof navigator !== "undefined" &&
    (!!navigator.mediaDevices?.getUserMedia || !!window.webkitSpeechRecognition);

  useEffect(() => {
    onFinalRef.current = onFinalTranscript;
    onBargeInRef.current = onBargeIn;
  }, [onFinalTranscript, onBargeIn]);

  const toggleMute = useCallback(() => {
    const next = !isMutedRef.current;
    isMutedRef.current = next;
    setIsMuted(next);
    if (next) {
      finalSegmentsRef.current = [];
      setInterimTranscript("");
    }
    console.log("[DeepgramSTT] Mute:", next);
  }, []);

  const handleTranscript = useCallback(
    (payload) => {
      if (isMutedRef.current) return;
      const { text, is_final, speech_final } = payload;

      if (speech_final) {
        if (text) finalSegmentsRef.current.push(text);
        const fullText = finalSegmentsRef.current.join(" ").trim();
        finalSegmentsRef.current = [];
        setInterimTranscript("");
        if (fullText) {
          onFinalRef.current?.(fullText);
        }
      } else if (is_final) {
        if (text) finalSegmentsRef.current.push(text);
        const buffered = finalSegmentsRef.current.join(" ");
        setInterimTranscript(buffered);
      } else {
        if (text) {
          onBargeInRef.current?.();
          const buffered = finalSegmentsRef.current.join(" ");
          const display = buffered ? `${buffered} ${text}` : text;
          setInterimTranscript(display);
        }
      }
    },
    [],
  );

  const handleSpeechStarted = useCallback(() => {}, []);

  const handleUtteranceEnd = useCallback(() => {
    if (isMutedRef.current) return;
    if (finalSegmentsRef.current.length > 0) {
      const fullText = finalSegmentsRef.current.join(" ").trim();
      finalSegmentsRef.current = [];
      setInterimTranscript("");
      if (fullText) {
        onFinalRef.current?.(fullText);
      }
    }
  }, []);

  const startListening = useCallback(async () => {
    if (!isSupported) return;

    // Nepali speech flow uses browser native webkitSpeechRecognition
    if (language === "ne") {
      const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (SpeechRecognition) {
        try {
          const rec = new SpeechRecognition();
          rec.continuous = true;
          rec.interimResults = true;
          rec.lang = "ne-NP";

          rec.onstart = () => {
            setIsListening(true);
            console.log("[SpeechRecognition] Started listening in Nepali");
          };

          rec.onresult = (event) => {
            if (isMutedRef.current) return;
            let interimText = "";
            let final = "";
            for (let i = event.resultIndex; i < event.results.length; ++i) {
              const transcript = event.results[i][0].transcript;
              if (event.results[i].isFinal) {
                final += transcript;
              } else {
                interimText += transcript;
              }
            }
            if (final.trim()) {
              onFinalRef.current?.(final.trim());
            } else if (interimText.trim()) {
              onBargeInRef.current?.();
              setInterimTranscript(interimText.trim());
            }
          };

          rec.onerror = (err) => {
            console.error("[SpeechRecognition] Error:", err);
          };

          rec.onend = () => {
            setIsListening(false);
            setInterimTranscript("");
            console.log("[SpeechRecognition] Stopped listening");
          };

          recognitionRef.current = rec;
          rec.start();
          return;
        } catch (e) {
          console.error("[SpeechRecognition] Launch failed: ", e);
        }
      } else {
        console.error("[SpeechRecognition] Not supported in this browser");
      }
    }

    // Default English Speech Flow (Deepgram socket)
    const socket = socketRef?.current;
    if (!socket) {
      console.error("[DeepgramSTT] No socket connection");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      if (!listenersAttachedRef.current) {
        socket.on("stt_transcript", handleTranscript);
        socket.on("stt_speech_started", handleSpeechStarted);
        socket.on("stt_utterance_end", handleUtteranceEnd);
        listenersAttachedRef.current = true;
      }

      socket.emit("stt_start", {});

      const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : "audio/webm";

      const recorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0 && socketRef?.current) {
          event.data.arrayBuffer().then((buffer) => {
            socketRef.current?.emit("stt_audio", buffer);
          });
        }
      };

      recorder.start(250);
      setIsListening(true);
      finalSegmentsRef.current = [];
      console.log("[DeepgramSTT] Started listening");
    } catch (err) {
      console.error("[DeepgramSTT] Failed to start:", err);
    }
  }, [isSupported, socketRef, handleTranscript, handleSpeechStarted, handleUtteranceEnd, language]);

  const stopListening = useCallback(() => {
    if (language === "ne") {
      if (recognitionRef.current) {
        try {
          recognitionRef.current.stop();
        } catch (e) {}
          recognitionRef.current = null;
      }
      setIsListening(false);
      setInterimTranscript("");
      return;
    }

    if (
      mediaRecorderRef.current &&
      mediaRecorderRef.current.state !== "inactive"
    ) {
      mediaRecorderRef.current.stop();
    }
    mediaRecorderRef.current = null;

    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }

    socketRef?.current?.emit("stt_stop", {});

    const socket = socketRef?.current;
    if (socket && listenersAttachedRef.current) {
      socket.off("stt_transcript", handleTranscript);
      socket.off("stt_speech_started", handleSpeechStarted);
      socket.off("stt_utterance_end", handleUtteranceEnd);
      listenersAttachedRef.current = false;
    }

    setIsListening(false);
    setInterimTranscript("");
    finalSegmentsRef.current = [];
    console.log("[DeepgramSTT] Stopped listening");
  }, [socketRef, handleTranscript, handleSpeechStarted, handleUtteranceEnd, language]);

  useEffect(() => {
    return () => {
      if (recognitionRef.current) {
        try {
          recognitionRef.current.stop();
        } catch (e) {}
      }
      if (
        mediaRecorderRef.current &&
        mediaRecorderRef.current.state !== "inactive"
      ) {
        mediaRecorderRef.current.stop();
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop());
      }
      const socket = socketRef?.current;
      if (socket && listenersAttachedRef.current) {
        socket.off("stt_transcript", handleTranscript);
        socket.off("stt_speech_started", handleSpeechStarted);
        socket.off("stt_utterance_end", handleUtteranceEnd);
      }
    };
  }, [socketRef, handleTranscript, handleSpeechStarted, handleUtteranceEnd]);

  return {
    isListening,
    interimTranscript,
    startListening,
    stopListening,
    isSupported,
    isMuted,
    toggleMute,
  };
}
