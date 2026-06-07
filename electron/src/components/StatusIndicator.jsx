const STATUS_CONFIG = {
  idle: { label: "Ready", color: "text-gray-400" },
  listening: { label: "Listening...", color: "text-green-400" },
  thinking: { label: "Thinking...", color: "text-yellow-400" },
  speaking: { label: "Speaking...", color: "text-blue-400" },
};

export function StatusIndicator({ state, isConnected }) {
  if (!isConnected) {
    return (
      <div className="flex items-center gap-2 text-sm text-red-400">
        <div className="w-2 h-2 rounded-full bg-red-400" />
        Disconnected
      </div>
    );
  }

  const config = STATUS_CONFIG[state] || STATUS_CONFIG.idle;
  const { label, color } = config;

  return (
    <div className={`flex items-center gap-2 text-sm ${color}`}>
      <div
        className={`w-2 h-2 rounded-full ${
          state === "idle" ? "bg-gray-400" : "bg-current animate-pulse"
        }`}
      />
      {label}
    </div>
  );
}
