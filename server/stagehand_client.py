import os
import sys
import json
import asyncio
from typing import Dict, Any, List, Optional
from playwright.async_api import async_playwright
import openai

playwright_instance = None
browser_instance = None
page_instance = None

def find_chrome() -> Optional[str]:
    # Locate Google Chrome on macOS/Windows/Linux (best-effort)
    paths = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
        "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    ]
    for p in paths:
        if os.path.exists(p):
            return p
    return None

async def init_stagehand():
    global playwright_instance, browser_instance, page_instance
    if playwright_instance:
        return
    
    if not os.getenv("OPENAI_API_KEY") and not os.getenv("GEMINI_API_KEY"):
        print("[Stagehand] Warning: Neither OPENAI_API_KEY nor GEMINI_API_KEY set", file=sys.stderr)
        return

    chrome_path = find_chrome()
    playwright_instance = await async_playwright().start()
    
    launch_kwargs = {
        "headless": False,
    }
    if chrome_path:
        launch_kwargs["executable_path"] = chrome_path
        print(f"[Stagehand] Using Google Chrome: {chrome_path}")
    else:
        print("[Stagehand] Google Chrome not found — using default Chromium")
        
    browser_instance = await playwright_instance.chromium.launch(**launch_kwargs)
    context = await browser_instance.new_context()
    page_instance = await context.new_page()
    print("[Stagehand] Playwright browser initialized successfully.")

async def close_stagehand():
    global playwright_instance, browser_instance, page_instance
    if browser_instance:
        await browser_instance.close()
    if playwright_instance:
        await playwright_instance.stop()
    browser_instance = None
    playwright_instance = None
    page_instance = None

class ExecutionContext:
    def __init__(self, page):
        self.page = page
        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            self.client = openai.AsyncOpenAI(
                api_key=gemini_key,
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
            )
        else:
            self.client = openai.AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    async def navigate(self, url: str) -> Dict[str, Any]:
        try:
            print(f"[Stagehand] Navigating to: {url}")
            await self.page.goto(url, wait_until="domcontentloaded", timeout=15000)
            final_url = self.page.url
            title = await self.page.title()
            print(f"[Stagehand] Navigation complete: {title} ({final_url})")
            return {"success": True, "finalUrl": final_url, "pageTitle": title}
        except Exception as e:
            print(f"[Stagehand] Navigation error: {e}")
            return {"success": False, "finalUrl": "", "pageTitle": "", "error": str(e)}

    async def act(self, instruction: str) -> Dict[str, Any]:
        try:
            print(f"[Stagehand] Acting: {instruction}")
            # Ask OpenAI to analyze the page HTML and decide how to act
            html = await self.page.content()
            # Simple prompt to select selector and action
            prompt = f"""
            You are a browser automation assistant. Given the user instruction and the HTML content, select the best action.
            Instruction: {instruction}
            HTML (truncated if too long):
            {html[:50000]}
            
            Return a JSON object:
            {{
                "action": "click" | "type" | "none",
                "selector": "CSS selector to click or type",
                "text": "text to type (if action is type)",
                "description": "description of the action taken"
            }}
            Only return JSON. No other text.
            """
            model_name = "gemini-1.5-flash" if os.getenv("GEMINI_API_KEY") else "gpt-4o-mini"
            resp = await self.client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}
            )
            data = json.loads(resp.choices[0].message.content)
            action = data.get("action")
            selector = data.get("selector")
            text = data.get("text")
            desc = data.get("description", "")
            
            if action == "click":
                await self.page.click(selector, timeout=5000)
                await asyncio.sleep(1)
                return {"success": True, "description": desc or f"Clicked {selector}"}
            elif action == "type":
                await self.page.type(selector, text, timeout=5000)
                await asyncio.sleep(1)
                return {"success": True, "description": desc or f"Typed text into {selector}"}
            else:
                return {"success": False, "description": "No action resolved", "error": "Could not resolve action"}
        except Exception as e:
            return {"success": False, "description": "", "error": str(e)}

    async def extract(self, instruction: str, schema: Any = None) -> Dict[str, Any]:
        try:
            print(f"[Stagehand] Extracting: {instruction}")
            # Ask OpenAI to extract data based on instructions
            html = await self.page.content()
            prompt = f"""
            Extract structured data from this page based on the instruction.
            Instruction: {instruction}
            HTML:
            {html[:50000]}
            
            Return a JSON object representing the extracted data.
            """
            model_name = "gemini-1.5-flash" if os.getenv("GEMINI_API_KEY") else "gpt-4o-mini"
            resp = await self.client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}
            )
            data = json.loads(resp.choices[0].message.content)
            return {"success": True, "data": data}
        except Exception as e:
            return {"success": False, "data": None, "error": str(e)}

    async def observe(self, instruction: Optional[str] = None) -> Dict[str, Any]:
        try:
            print(f"[Stagehand] Observing page...")
            # Analyze page and suggest possible actions
            html = await self.page.content()
            prompt = f"""
            Identify visible, interactable elements on this page.
            HTML:
            {html[:50000]}
            
            Return a JSON object:
            {{
                "actions": [
                    {{
                        "description": "Action description (e.g. click sign in button)",
                        "selector": "CSS selector",
                        "type": "click" | "type"
                    }}
                ]
            }}
            """
            model_name = "gemini-1.5-flash" if os.getenv("GEMINI_API_KEY") else "gpt-4o-mini"
            resp = await self.client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}
            )
            data = json.loads(resp.choices[0].message.content)
            return {"success": True, "actions": data.get("actions", [])}
        except Exception as e:
            return {"success": False, "actions": [], "error": str(e)}

def create_execution_context() -> Optional[ExecutionContext]:
    global page_instance
    if page_instance is None:
        return None
    return ExecutionContext(page_instance)
