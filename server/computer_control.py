import os
import sys
import json
import subprocess
import time
from typing import Dict, Any, Tuple

SCREENSHOT_PATH = "/tmp/cua-screenshot.png"
if sys.platform == "win32":
    SCREENSHOT_PATH = os.path.join(os.environ.get("TEMP", "C:\\Temp"), "cua-screenshot.png")

API_MAX_WIDTH = 1280
API_MAX_HEIGHT = 800

def run_jxa(script: str) -> str:
    if sys.platform != "darwin":
        return ""
    try:
        cmd = ["osascript", "-l", "JavaScript", "-e", script]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return res.stdout.strip()
    except Exception:
        return ""

def run_applescript(script: str) -> str:
    if sys.platform != "darwin":
        return ""
    try:
        cmd = ["osascript", "-e", script]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return res.stdout.strip()
    except Exception:
        return ""

class ComputerControl:
    def __init__(self):
        self.cached_size = None

    def get_display_size(self) -> Dict[str, int]:
        if self.cached_size:
            return self.cached_size

        if sys.platform == "darwin":
            try:
                w = int(run_jxa("ObjC.import('CoreGraphics'); $.CGDisplayPixelsWide($.CGMainDisplayID())") or 1440)
                h = int(run_jxa("ObjC.import('CoreGraphics'); $.CGDisplayPixelsHigh($.CGMainDisplayID())") or 900)
                self.cached_size = {"width": w, "height": h}
            except Exception:
                self.cached_size = {"width": 1440, "height": 900}
        elif sys.platform == "win32":
            try:
                import pyautogui
                w, h = pyautogui.size()
                self.cached_size = {"width": w, "height": h}
            except Exception:
                self.cached_size = {"width": 1920, "height": 1080}
        else:
            self.cached_size = {"width": 1920, "height": 1080}

        return self.cached_size

    def get_api_dimensions(self) -> Dict[str, int]:
        screen = self.get_display_size()
        scale_w = API_MAX_WIDTH / screen["width"]
        scale_h = API_MAX_HEIGHT / screen["height"]
        scale = min(scale_w, scale_h, 1.0)
        return {
            "width": int(screen["width"] * scale),
            "height": int(screen["height"] * scale)
        }

    def to_screen(self, api_x: float, api_y: float) -> Tuple[int, int]:
        screen = self.get_display_size()
        api = self.get_api_dimensions()
        return (
            int(api_x * (screen["width"] / api["width"])),
            int(api_y * (screen["height"] / api["height"]))
        )

    async def screenshot(self) -> str:
        api = self.get_api_dimensions()
        os.makedirs(os.path.dirname(SCREENSHOT_PATH), exist_ok=True)

        if sys.platform == "darwin":
            subprocess.run(["screencapture", "-x", SCREENSHOT_PATH], timeout=5)
            subprocess.run([
                "sips", "-z", str(api["height"]), str(api["width"]), SCREENSHOT_PATH, "--out", SCREENSHOT_PATH
            ], timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif sys.platform == "win32":
            try:
                from PIL import ImageGrab
                img = ImageGrab.grab()
                img = img.resize((api["width"], api["height"]))
                img.save(SCREENSHOT_PATH)
            except Exception as e:
                print(f"[ComputerControl] Windows screenshot error: {e}", file=sys.stderr)
        else:
            # Mock or basic Linux screenshot
            pass

        import base64
        if os.path.exists(SCREENSHOT_PATH):
            with open(SCREENSHOT_PATH, "rb") as f:
                data = base64.b64encode(f.read()).decode("utf-8")
            try:
                os.remove(SCREENSHOT_PATH)
            except Exception:
                pass
            return data
        return ""

    async def mouse_move(self, x: float, y: float) -> None:
        sx, sy = self.to_screen(x, y)
        if sys.platform == "darwin":
            run_jxa(
                f"ObjC.import('CoreGraphics'); "
                f"var e = $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, $.CGPointMake({sx},{sy}), $.kCGMouseButtonLeft); "
                f"$.CGEventPost($.kCGHIDEventTap, e);"
            )
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.moveTo(sx, sy)
            except Exception:
                pass

    async def left_click(self, x: float, y: float) -> None:
        sx, sy = self.to_screen(x, y)
        if sys.platform == "darwin":
            run_jxa(
                f"ObjC.import('CoreGraphics'); "
                f"var e1 = $.CGEventCreateMouseEvent(null, $.kCGEventLeftMouseDown, $.CGPointMake({sx},{sy}), $.kCGMouseButtonLeft); "
                f"$.CGEventPost($.kCGHIDEventTap, e1); "
                f"var e2 = $.CGEventCreateMouseEvent(null, $.kCGEventLeftMouseUp, $.CGPointMake({sx},{sy}), $.kCGMouseButtonLeft); "
                f"$.CGEventPost($.kCGHIDEventTap, e2);"
            )
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.click(sx, sy)
            except Exception:
                pass

    async def right_click(self, x: float, y: float) -> None:
        sx, sy = self.to_screen(x, y)
        if sys.platform == "darwin":
            run_jxa(
                f"ObjC.import('CoreGraphics'); "
                f"var e1 = $.CGEventCreateMouseEvent(null, $.kCGEventRightMouseDown, $.CGPointMake({sx},{sy}), $.kCGMouseButtonRight); "
                f"$.CGEventPost($.kCGHIDEventTap, e1); "
                f"var e2 = $.CGEventCreateMouseEvent(null, $.kCGEventRightMouseUp, $.CGPointMake({sx},{sy}), $.kCGMouseButtonRight); "
                f"$.CGEventPost($.kCGHIDEventTap, e2);"
            )
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.rightClick(sx, sy)
            except Exception:
                pass

    async def double_click(self, x: float, y: float) -> None:
        sx, sy = self.to_screen(x, y)
        if sys.platform == "darwin":
            run_jxa(
                f"ObjC.import('CoreGraphics'); "
                f"var p = $.CGPointMake({sx},{sy}); "
                f"var d = $.CGEventCreateMouseEvent(null, $.kCGEventLeftMouseDown, p, $.kCGMouseButtonLeft); "
                f"$.CGEventSetIntegerValueField(d, $.kCGMouseEventClickState, 2); "
                f"$.CGEventPost($.kCGHIDEventTap, d); "
                f"var u = $.CGEventCreateMouseEvent(null, $.kCGEventLeftMouseUp, p, $.kCGMouseButtonLeft); "
                f"$.CGEventSetIntegerValueField(u, $.kCGMouseEventClickState, 2); "
                f"$.CGEventPost($.kCGHIDEventTap, u);"
            )
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.doubleClick(sx, sy)
            except Exception:
                pass

    async def type(self, text: str) -> None:
        if sys.platform == "darwin":
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            run_applescript(f'tell application "System Events" to keystroke "{escaped}"')
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.write(text)
            except Exception:
                pass

    async def key(self, keys: str) -> None:
        if sys.platform == "darwin":
            parts = [s.strip().lower() for s in keys.split("+")]
            key_name = parts.pop()
            modifiers = []
            for mod in parts:
                if mod in ["command", "cmd", "super"]:
                    modifiers.append("command down")
                elif mod in ["control", "ctrl"]:
                    modifiers.append("control down")
                elif mod in ["alt", "option"]:
                    modifiers.append("option down")
                elif mod in ["shift"]:
                    modifiers.append("shift down")

            KEY_CODES = {
                "return": 36, "enter": 36, "tab": 48, "space": 49,
                "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
                "up": 126, "down": 125, "left": 123, "right": 124
            }
            using = f" using {{{', '.join(modifiers)}}}" if modifiers else ""
            if key_name in KEY_CODES:
                run_applescript(f'tell application "System Events" to key code {KEY_CODES[key_name]}{using}')
            else:
                run_applescript(f'tell application "System Events" to keystroke "{key_name}"{using}')
        elif sys.platform == "win32":
            try:
                import pyautogui
                parts = [s.strip().lower() for s in keys.split("+")]
                pyautogui.hotkey(*parts)
            except Exception:
                pass

    async def scroll(self, x: float, y: float, direction: str, amount: int) -> None:
        sx, sy = self.to_screen(x, y)
        if sys.platform == "darwin":
            dy = amount if direction == "up" else -amount if direction == "down" else 0
            dx = amount if direction == "left" else -amount if direction == "right" else 0
            run_jxa(
                f"ObjC.import('CoreGraphics'); "
                f"var e = $.CGEventCreateScrollWheelEvent(null, $.kCGScrollEventUnitLine, 2, {dy}, {dx}); "
                f"$.CGEventPost($.kCGHIDEventTap, e);"
            )
        elif sys.platform == "win32":
            try:
                import pyautogui
                pyautogui.moveTo(sx, sy)
                clicks = amount * 100 if direction == "up" else -amount * 100
                pyautogui.scroll(clicks)
            except Exception:
                pass

    async def cursor_position(self) -> Dict[str, float]:
        if sys.platform == "darwin":
            raw = run_jxa(
                "ObjC.import('CoreGraphics'); "
                "var e = $.CGEventCreate(null); "
                "var p = $.CGEventGetLocation(e); "
                "JSON.stringify({x: p.x, y: p.y})"
            )
            return json.loads(raw)
        elif sys.platform == "win32":
            try:
                import pyautogui
                x, y = pyautogui.position()
                return {"x": x, "y": y}
            except Exception:
                return {"x": 0, "y": 0}
        return {"x": 0, "y": 0}

    async def clipboard_type(self, text: str) -> None:
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text, text=True, timeout=5)
            time.sleep(0.05)
            run_applescript('tell application "System Events" to keystroke "v" using {command down}')
        elif sys.platform == "win32":
            try:
                import pyperclip
                pyperclip.copy(text)
                import pyautogui
                pyautogui.hotkey('ctrl', 'v')
            except Exception:
                pass

def create_macos_control() -> ComputerControl:
    return ComputerControl()
