import os
import sys
import json
import asyncio
import subprocess
from typing import Dict, Any, List, Optional
import urllib.request
from langchain_core.tools import tool

PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY", "")
PERPLEXITY_ENDPOINT = "https://api.perplexity.ai/chat/completions"

# ── Web Search with Fallbacks ──
@tool
async def web_search(query: str, search_recency: str = "week") -> str:
    """Search the web for real-time information. Returns a grounded answer with search results."""
    # 1. Try Perplexity first if API key is present
    if PERPLEXITY_API_KEY:
        try:
            req = urllib.request.Request(
                PERPLEXITY_ENDPOINT,
                data=json.dumps({
                    "model": "sonar",
                    "messages": [
                        {"role": "system", "content": "You are a search assistant. Provide accurate, concise answers with specific details like prices, ratings, and names."},
                        {"role": "user", "content": query}
                    ],
                    "max_tokens": 1024,
                    "temperature": 0.2,
                    "search_recency_filter": search_recency
                }).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {PERPLEXITY_API_KEY}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as res:
                data = json.loads(res.read().decode("utf-8"))
                answer = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                citations = data.get("citations", [])
                return json.dumps({"success": True, "answer": answer, "citations": citations})
        except Exception as e:
            print(f"[web_search] Perplexity search failed, attempting browser fallback: {e}")

    # 2. Browser Search Fallback (using Playwright page context)
    try:
        from stagehand_client import page_instance
        if page_instance is not None:
            import urllib.parse
            url_query = urllib.parse.quote(query)
            context = page_instance.context
            temp_page = await context.new_page()
            try:
                print(f"[web_search] Navigating browser to Google search for: {query}")
                await temp_page.goto(f"https://www.google.com/search?q={url_query}", wait_until="domcontentloaded", timeout=12000)
                
                results = []
                # Google search result elements (div.g)
                elements = await temp_page.locator("div.g").all()
                for el in elements[:5]:
                    try:
                        title_el = el.locator("h3")
                        link_el = el.locator("a")
                        snippet_el = el.locator("div.VwiC3b")
                        
                        title = await title_el.inner_text(timeout=1000)
                        link = await link_el.first.get_attribute("href", timeout=1000)
                        snippet = await snippet_el.inner_text(timeout=1000)
                        results.append(f"Title: {title}\nURL: {link}\nSnippet: {snippet}")
                    except Exception:
                        pass
                
                if not results:
                    # Fallback to body text snippet
                    body_text = await temp_page.locator("body").inner_text(timeout=2000)
                    results.append(body_text[:3000])
                
                await temp_page.close()
                combined_results = "\n\n".join(results)
                
                # Answer via LLM using extracted results
                from agents.llm import get_llm
                llm = get_llm(temperature=0.2, max_tokens=512)
                response = await llm.ainvoke([
                    {"role": "system", "content": "You are a helpful search assistant. Answer the user query based on the provided Google search results. Be accurate, concise, and helpful. Do not mention HTML elements."},
                    {"role": "user", "content": f"User query: {query}\n\nSearch Results:\n{combined_results}"}
                ])
                return json.dumps({"success": True, "answer": response.content, "citations": []})
            except Exception as e:
                try:
                    await temp_page.close()
                except Exception:
                    pass
                print(f"[web_search] Browser navigation or extraction failed: {e}")
    except Exception as e:
        print(f"[web_search] Browser fallback initialization failed: {e}")

    # 3. Direct LLM Fallback (knowledge fallback)
    try:
        from agents.llm import get_llm
        llm = get_llm(temperature=0.4, max_tokens=512)
        response = await llm.ainvoke([
            {"role": "system", "content": "You are a helpful assistant. Answer the user query using your pre-trained knowledge. If you do not know, say so."},
            {"role": "user", "content": query}
        ])
        return json.dumps({"success": True, "answer": response.content, "citations": []})
    except Exception as e:
        return json.dumps({"success": False, "error": f"Search failed: {e}"})

def create_search_tools() -> List[Any]:
    return [web_search]

# ── Browser Tools ──
def create_browser_tools(ctx) -> List[Any]:
    @tool
    async def navigate_to_url(url: str) -> str:
        """Navigate the browser to a URL. Use for going to websites."""
        res = await ctx.navigate(url)
        return json.dumps(res)

    @tool
    async def click_element(instruction: str) -> str:
        """Click, type, scroll, or interact with an element on the page. Describe the action naturally."""
        # Observe before act
        await ctx.observe(instruction)
        res = await ctx.act(instruction)
        return json.dumps(res)

    @tool
    async def extract_data(instruction: str) -> str:
        """Extract structured information from the current page."""
        res = await ctx.extract(instruction)
        return json.dumps(res)

    @tool
    async def observe_page(instruction: str = "") -> str:
        """Discover what actions are available on the current page."""
        res = await ctx.observe(instruction or None)
        return json.dumps(res)

    return [navigate_to_url, click_element, extract_data, observe_page]

# ── Knowledge Tools ──
def create_knowledge_tools(kb, session_id: Optional[str] = None) -> List[Any]:
    if not kb or not kb.is_available():
        return []

    @tool
    async def search_browsing_history(query: str) -> str:
        """Search previously visited web pages by semantic meaning."""
        results = await kb.search_browsing_history(query, session_id, 5)
        if not results:
            return json.dumps({"results": [], "message": "No matching pages found."})
        mapped = [{
            "title": r.get("title"),
            "url": r.get("url"),
            "snippet": r.get("content", "")[:200],
            "visitedAt": r.get("timestamp")
        } for r in results]
        return json.dumps({"results": mapped})

    @tool
    async def search_products_viewed(query: str) -> str:
        """Search previously viewed products by semantic meaning."""
        results = await kb.search_products_viewed(query, session_id, 5)
        if not results:
            return json.dumps({"results": [], "message": "No matching products found."})
        mapped = [{
            "name": r.get("name"),
            "price": r.get("price"),
            "rating": r.get("rating"),
            "store": r.get("store"),
            "url": r.get("url"),
            "viewedAt": r.get("timestamp")
        } for r in results]
        return json.dumps({"results": mapped})

    @tool
    async def search_conversation_history(query: str) -> str:
        """Search past conversations with the user."""
        results = await kb.search_conversation_history(query, session_id, 5)
        if not results:
            return json.dumps({"results": [], "message": "No matching conversations found."})
        mapped = [{
            "role": r.get("role"),
            "text": r.get("text", "")[:200],
            "timestamp": r.get("timestamp")
        } for r in results]
        return json.dumps({"results": mapped})

    return [search_browsing_history, search_products_viewed, search_conversation_history]

# ── Coding Tools ──
def resolve_safe(workspace_path: str, file_path: str) -> str:
    resolved = os.path.abspath(os.path.join(workspace_path, file_path))
    if not resolved.startswith(os.path.abspath(workspace_path)):
        raise PermissionError(f"Path traversal blocked: {file_path}")
    return resolved

def create_coding_tools(workspace_path: str) -> List[Any]:
    @tool
    def read_file(path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
        """Read the contents of a file with line numbers."""
        try:
            full_path = resolve_safe(workspace_path, path)
            with open(full_path, "r", encoding="utf-8") as f:
                content = f.read()
            lines = content.split("\n")
            start = max(1, start_line or 1)
            end = min(len(lines), end_line or len(lines))
            slice_lines = lines[start - 1 : end]
            numbered = "\n".join(f"{start + i}: {line}" for i, line in enumerate(slice_lines))
            if len(numbered) > 10000:
                numbered = numbered[:10000] + "\n... (truncated)"
            return json.dumps({
                "success": True,
                "path": path,
                "totalLines": len(lines),
                "startLine": start,
                "endLine": end,
                "content": numbered
            })
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    @tool
    def write_file(path: str, content: str) -> str:
        """Create or overwrite a file with the given content."""
        try:
            full_path = resolve_safe(workspace_path, path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(content)
            return json.dumps({"success": True, "path": path})
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    @tool
    def edit_file(path: str, old_text: str, new_text: str) -> str:
        """Replace the first occurrence of old_text with new_text in a file."""
        try:
            full_path = resolve_safe(workspace_path, path)
            with open(full_path, "r", encoding="utf-8") as f:
                content = f.read()
            if old_text not in content:
                return json.dumps({"success": False, "error": "old_text not found in file. Read file first."})
            updated = content.replace(old_text, new_text, 1)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(updated)
            return json.dumps({"success": True, "path": path})
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    @tool
    def run_command(command: str, cwd: Optional[str] = None) -> str:
        """Execute a shell command. Returns stdout and stderr."""
        try:
            target_cwd = resolve_safe(workspace_path, cwd) if cwd else workspace_path
            res = subprocess.run(
                command,
                shell=True,
                cwd=target_cwd,
                capture_output=True,
                text=True,
                timeout=30
            )
            output = res.stdout + res.stderr
            if len(output) > 8000:
                output = output[:8000] + "\n... (truncated)"
            return json.dumps({"success": res.returncode == 0, "exitCode": res.returncode, "output": output or "(no output)"})
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    @tool
    def list_directory(path: str = ".", recursive: bool = False) -> str:
        """List files and directories."""
        try:
            full_path = resolve_safe(workspace_path, path)
            if recursive:
                entries = []
                for root, dirs, files in os.walk(full_path):
                    # Filter directories in-place
                    dirs[:] = [d for d in dirs if d not in ["node_modules", ".git", "dist", ".next"]]
                    for name in files:
                        rel_path = os.path.relpath(os.path.join(root, name), workspace_path)
                        entries.append(rel_path)
                        if len(entries) >= 200:
                            break
                    if len(entries) >= 200:
                        break
                return json.dumps({"success": True, "entries": entries, "count": len(entries)})
            
            items = []
            for name in os.listdir(full_path):
                is_dir = os.path.isdir(os.path.join(full_path, name))
                items.append({"name": name, "type": "directory" if is_dir else "file"})
            return json.dumps({"success": True, "entries": items, "count": len(items)})
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    @tool
    def search_code(pattern: str, path: str = ".", file_glob: Optional[str] = None) -> str:
        """Search for a pattern in the codebase using grep."""
        try:
            search_path = resolve_safe(workspace_path, path)
            # Simple recursive python search
            matches = []
            for root, dirs, files in os.walk(search_path):
                dirs[:] = [d for d in dirs if d not in ["node_modules", ".git", "dist", ".next"]]
                for file_name in files:
                    if file_glob and not file_name.endswith(file_glob.replace("*", "")):
                        continue
                    full_file = os.path.join(root, file_name)
                    try:
                        with open(full_file, "r", encoding="utf-8", errors="ignore") as f:
                            for i, line in enumerate(f, 1):
                                if pattern in line:
                                    rel = os.path.relpath(full_file, workspace_path)
                                    matches.append(f"{rel}:{i}:{line.strip()}")
                                    if len(matches) >= 50:
                                        break
                    except Exception:
                        pass
                    if len(matches) >= 50:
                        break
                if len(matches) >= 50:
                    break
            return json.dumps({"success": True, "matches": matches, "count": len(matches)})
        except Exception as e:
            return json.dumps({"success": False, "error": str(e)})

    return [read_file, write_file, edit_file, run_command, list_directory, search_code]
