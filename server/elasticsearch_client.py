import os
import sys
import json
import time
import sqlite3
from datetime import datetime
from typing import Dict, Any, List, Optional
from elasticsearch import Elasticsearch

client: Optional[Elasticsearch] = None
seed_profile: Optional[Dict[str, Any]] = None

LOCAL_DB_PATH = os.path.join(os.path.dirname(__file__), "data", "local_kb.db")

# Load seed profile
try:
    seed_path = os.path.join(os.path.dirname(__file__), "data", "seed-user-profile.json")
    if os.path.exists(seed_path):
        with open(seed_path, "r", encoding="utf-8") as f:
            seed_profile = json.load(f)
except Exception as e:
    print(f"[Elasticsearch] Could not load seed profile: {e}", file=sys.stderr)

def init_local_db():
    os.makedirs(os.path.dirname(LOCAL_DB_PATH), exist_ok=True)
    try:
        conn = sqlite3.connect(LOCAL_DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS browsing_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT,
                title TEXT,
                content TEXT,
                session_id TEXT,
                user_query TEXT,
                agent_category TEXT,
                timestamp TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS products_viewed (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                price TEXT,
                rating TEXT,
                store TEXT,
                url TEXT,
                session_id TEXT,
                timestamp TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversation_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT,
                text TEXT,
                session_id TEXT,
                agent_category TEXT,
                timestamp INTEGER
            )
        """)
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[KnowledgeBase] SQLite init error: {e}", file=sys.stderr)

# Ensure local db is created on module load
init_local_db()

async def init_elasticsearch() -> bool:
    global client
    cloud_id = os.getenv("ELASTIC_CLOUD_ID")
    api_key = os.getenv("ELASTIC_API_KEY")

    if not cloud_id or not api_key:
        print("[Elasticsearch] ELASTIC_CLOUD_ID or ELASTIC_API_KEY not set — using local SQLite fallback")
        return False

    try:
        client = Elasticsearch(cloud_id=cloud_id, api_key=api_key)
        info = client.info()
        print(f"[Elasticsearch] Connected to cluster: {info.get('cluster_name')} (v{info.get('version', {}).get('number')})")
        return True
    except Exception as e:
        print(f"[Elasticsearch] Connection failed — using local SQLite fallback: {e}", file=sys.stderr)
        client = None
        return False

class KnowledgeBase:
    def is_available(self) -> bool:
        # KnowledgeBase is always available because we fall back to local SQLite!
        return True

    async def get_profile(self, session_id: str) -> Optional[Dict[str, Any]]:
        global client, seed_profile
        if client:
            try:
                res = client.search(
                    index="user-profile",
                    query={"term": {"sessionId": session_id}},
                    size=1
                )
                hits = res.get("hits", {}).get("hits", [])
                if hits:
                    print(f"[Elasticsearch] get_profile session_id={session_id} HIT")
                    return hits[0]["_source"]
            except Exception:
                pass
        
        # Local JSON seed profile fallback
        return seed_profile

    async def update_preference(self, session_id: str, key: str, value: str) -> None:
        global client, seed_profile
        if client:
            print(f"[Elasticsearch] update_preference session_id={session_id} key={key} value={value}")
            try:
                client.update_by_query(
                    index="user-profile",
                    query={"term": {"sessionId": session_id}},
                    script={
                        "source": f"ctx._source.preferences.{key} = params.value",
                        "params": {"value": value}
                    }
                )
            except Exception:
                pass
        else:
            # Update local profile
            if seed_profile:
                if "preferences" not in seed_profile:
                    seed_profile["preferences"] = {}
                seed_profile["preferences"][key] = value
                try:
                    seed_path = os.path.join(os.path.dirname(__file__), "data", "seed-user-profile.json")
                    with open(seed_path, "w", encoding="utf-8") as f:
                        json.dump(seed_profile, f, indent=2)
                    print(f"[KnowledgeBase] Local profile updated: {key} = {value}")
                except Exception as e:
                    print(f"[KnowledgeBase] Failed to write local profile: {e}")

    async def index_page_visit(self, data: Dict[str, Any]) -> None:
        global client
        if client:
            print(f"[Elasticsearch] index_page_visit url={data.get('url')} title=\"{data.get('title')}\"")
            try:
                client.index(
                    index="browsing-history",
                    document=data,
                    pipeline="drug-safety-pipeline"
                )
            except Exception:
                pass
        else:
            print(f"[KnowledgeBase] SQLite index_page_visit url={data.get('url')} title=\"{data.get('title')}\"")
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO browsing_history (url, title, content, session_id, user_query, agent_category, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    data.get("url", ""),
                    data.get("title", ""),
                    data.get("content", ""),
                    data.get("sessionId", ""),
                    data.get("userQuery", ""),
                    data.get("agentCategory", ""),
                    data.get("timestamp", datetime.utcnow().isoformat())
                ))
                conn.commit()
                conn.close()
            except Exception as e:
                print(f"[KnowledgeBase] SQLite index_page_visit error: {e}")

    async def index_product_viewed(self, data: Dict[str, Any]) -> None:
        global client
        if client:
            print(f"[Elasticsearch] index_product_viewed name=\"{data.get('name')}\" store={data.get('store', 'unknown')}")
            try:
                client.index(
                    index="products-viewed",
                    document=data
                )
            except Exception:
                pass
        else:
            print(f"[KnowledgeBase] SQLite index_product_viewed name=\"{data.get('name')}\" store={data.get('store', 'unknown')}")
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO products_viewed (name, price, rating, store, url, session_id, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    data.get("name", ""),
                    data.get("price", ""),
                    data.get("rating", ""),
                    data.get("store", ""),
                    data.get("url", ""),
                    data.get("sessionId", ""),
                    data.get("timestamp", datetime.utcnow().isoformat())
                ))
                conn.commit()
                conn.close()
            except Exception as e:
                print(f"[KnowledgeBase] SQLite index_product_viewed error: {e}")

    async def search_browsing_history(self, query: str, session_id: Optional[str] = None, limit: int = 5) -> List[Dict[str, Any]]:
        global client
        if client:
            print(f"[Elasticsearch] search_browsing_history query=\"{query}\" session_id={session_id} limit={limit}")
            try:
                filter_clause = [{"term": {"sessionId": session_id}}] if session_id else []
                must = [{"semantic": {"field": "content", "query": query}}]
                if filter_clause:
                    must.append(filter_clause[0])
                res = client.search(
                    index="browsing-history",
                    query={"bool": {"must": must}},
                    size=limit
                )
                hits = [hit["_source"] for hit in res.get("hits", {}).get("hits", [])]
                return hits
            except Exception:
                return []
        else:
            print(f"[KnowledgeBase] SQLite search_browsing_history query=\"{query}\" session_id={session_id} limit={limit}")
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                if session_id:
                    cursor.execute("SELECT url, title, content, timestamp FROM browsing_history WHERE session_id = ?", (session_id,))
                else:
                    cursor.execute("SELECT url, title, content, timestamp FROM browsing_history")
                rows = cursor.fetchall()
                conn.close()
                if not rows:
                    return []
                
                # Semantic TF-IDF fallback
                from sklearn.feature_extraction.text import TfidfVectorizer
                import numpy as np
                
                documents = [f"{r[1]} {r[2]}" for r in rows]
                vectorizer = TfidfVectorizer(stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(documents)
                query_vec = vectorizer.transform([query])
                
                scores = (tfidf_matrix * query_vec.T).toarray().flatten()
                top_indices = np.argsort(scores)[::-1][:limit]
                
                results = []
                for idx in top_indices:
                    if scores[idx] > 0.02:  # Tolerant threshold for local matching
                        r = rows[idx]
                        results.append({
                            "url": r[0],
                            "title": r[1],
                            "content": r[2],
                            "timestamp": r[3]
                        })
                return results
            except Exception as e:
                print(f"[KnowledgeBase] SQLite search_browsing_history error: {e}")
                # Simple keyword search fallback
                try:
                    conn = sqlite3.connect(LOCAL_DB_PATH)
                    cursor = conn.cursor()
                    q_like = f"%{query}%"
                    if session_id:
                        cursor.execute("SELECT url, title, content, timestamp FROM browsing_history WHERE session_id = ? AND (title LIKE ? OR content LIKE ?) LIMIT ?", (session_id, q_like, q_like, limit))
                    else:
                        cursor.execute("SELECT url, title, content, timestamp FROM browsing_history WHERE title LIKE ? OR content LIKE ? LIMIT ?", (q_like, q_like, limit))
                    rows = cursor.fetchall()
                    conn.close()
                    return [{"url": r[0], "title": r[1], "content": r[2], "timestamp": r[3]} for r in rows]
                except Exception:
                    return []

    async def search_products_viewed(self, query: str, session_id: Optional[str] = None, limit: int = 5) -> List[Dict[str, Any]]:
        global client
        if client:
            try:
                filter_clause = [{"term": {"sessionId": session_id}}] if session_id else []
                must = [{"semantic": {"field": "content", "query": query}}]
                if filter_clause:
                    must.append(filter_clause[0])
                res = client.search(
                    index="products-viewed",
                    query={"bool": {"must": must}},
                    size=limit
                )
                hits = [hit["_source"] for hit in res.get("hits", {}).get("hits", [])]
                return hits
            except Exception:
                return []
        else:
            print(f"[KnowledgeBase] SQLite search_products_viewed query=\"{query}\"")
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                if session_id:
                    cursor.execute("SELECT name, price, rating, store, url, timestamp FROM products_viewed WHERE session_id = ?", (session_id,))
                else:
                    cursor.execute("SELECT name, price, rating, store, url, timestamp FROM products_viewed")
                rows = cursor.fetchall()
                conn.close()
                if not rows:
                    return []
                
                from sklearn.feature_extraction.text import TfidfVectorizer
                import numpy as np
                
                documents = [f"{r[0]} {r[3]}" for r in rows]
                vectorizer = TfidfVectorizer(stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(documents)
                query_vec = vectorizer.transform([query])
                
                scores = (tfidf_matrix * query_vec.T).toarray().flatten()
                top_indices = np.argsort(scores)[::-1][:limit]
                
                results = []
                for idx in top_indices:
                    if scores[idx] > 0.02:
                        r = rows[idx]
                        results.append({
                            "name": r[0],
                            "price": r[1],
                            "rating": r[2],
                            "store": r[3],
                            "url": r[4],
                            "timestamp": r[5]
                        })
                return results
            except Exception as e:
                print(f"[KnowledgeBase] SQLite search_products_viewed error: {e}")
                return []

    async def search_conversation_history(self, query: str, session_id: Optional[str] = None, limit: int = 5) -> List[Dict[str, Any]]:
        global client
        if client:
            try:
                filter_clause = [{"term": {"sessionId": session_id}}] if session_id else []
                must = [{"semantic": {"field": "text", "query": query}}]
                if filter_clause:
                    must.append(filter_clause[0])
                res = client.search(
                    index="conversation-history",
                    query={"bool": {"must": must}},
                    size=limit
                )
                hits = [hit["_source"] for hit in res.get("hits", {}).get("hits", [])]
                return hits
            except Exception:
                return []
        else:
            print(f"[KnowledgeBase] SQLite search_conversation_history query=\"{query}\"")
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                if session_id:
                    cursor.execute("SELECT role, text, timestamp FROM conversation_history WHERE session_id = ?", (session_id,))
                else:
                    cursor.execute("SELECT role, text, timestamp FROM conversation_history")
                rows = cursor.fetchall()
                conn.close()
                if not rows:
                    return []
                
                from sklearn.feature_extraction.text import TfidfVectorizer
                import numpy as np
                
                documents = [r[1] for r in rows]
                vectorizer = TfidfVectorizer(stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(documents)
                query_vec = vectorizer.transform([query])
                
                scores = (tfidf_matrix * query_vec.T).toarray().flatten()
                top_indices = np.argsort(scores)[::-1][:limit]
                
                results = []
                for idx in top_indices:
                    if scores[idx] > 0.02:
                        r = rows[idx]
                        results.append({
                            "role": r[0],
                            "text": r[1],
                            "timestamp": r[2]
                        })
                return results
            except Exception as e:
                print(f"[KnowledgeBase] SQLite search_conversation_history error: {e}")
                return []

    async def fetch_memory_context(self, query: str, session_id: Optional[str] = None) -> str:
        try:
            pages = await self.search_browsing_history(query, session_id, 3)
            products = await self.search_products_viewed(query, session_id, 3)
            conversations = await self.search_conversation_history(query, session_id, 3)

            parts = []
            if pages:
                summaries = ", ".join([f"\"{p.get('title')}\" ({p.get('url')})" for p in pages])
                parts.append(f"Previously visited pages: {summaries}")
            if products:
                summaries = ", ".join([f"{p.get('name')}{' ($' + p.get('price') + ')' if p.get('price') else ''}{' at ' + p.get('store') if p.get('store') else ''}" for p in products])
                parts.append(f"Previously viewed products: {summaries}")
            if conversations:
                summaries = "; ".join([f"{c.get('role')}: \"{c.get('text')[:100]}\"" for c in conversations])
                parts.append(f"Related earlier conversation: {summaries}")

            return ". ".join(parts)
        except Exception as e:
            print(f"[KnowledgeBase] fetch_memory_context error: {e}")
            return ""

    async def index_conversation(self, entry: Dict[str, Any]) -> None:
        global client
        if client:
            try:
                client.index(
                    index="conversation-history",
                    document=entry
                )
            except Exception:
                pass
        else:
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO conversation_history (role, text, session_id, agent_category, timestamp)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    entry.get("role", ""),
                    entry.get("text", ""),
                    entry.get("sessionId", ""),
                    entry.get("agentCategory", ""),
                    entry.get("timestamp", int(time.time() * 1000))
                ))
                conn.commit()
                conn.close()
            except Exception as e:
                print(f"[KnowledgeBase] SQLite index_conversation error: {e}")

    async def restore_conversation(self, session_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        global client
        if client:
            try:
                res = client.search(
                    index="conversation-history",
                    query={"term": {"sessionId": session_id}},
                    sort=[{"timestamp": {"order": "asc"}}],
                    size=limit
                )
                hits = [hit["_source"] for hit in res.get("hits", {}).get("hits", [])]
                return hits
            except Exception:
                return []
        else:
            try:
                conn = sqlite3.connect(LOCAL_DB_PATH)
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT role, text, timestamp FROM conversation_history
                    WHERE session_id = ?
                    ORDER BY timestamp ASC
                    LIMIT ?
                """, (session_id, limit))
                rows = cursor.fetchall()
                conn.close()
                return [{"role": r[0], "text": r[1], "timestamp": r[2]} for r in rows]
            except Exception as e:
                print(f"[KnowledgeBase] SQLite restore_conversation error: {e}")
                return []

def create_knowledge_base() -> KnowledgeBase:
    return KnowledgeBase()
