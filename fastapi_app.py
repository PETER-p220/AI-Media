# fastapi_app_safe.py - Lazy-load version (AI initializes on first /chat request)
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from sqlalchemy import create_engine, Column, Integer, String, DateTime, text
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()

# Database
MYSQL_HOST = os.getenv("MYSQL_HOST")
MYSQL_PORT = os.getenv("MYSQL_PORT", "3306")
MYSQL_USER = os.getenv("MYSQL_USER")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("MYSQL_DB")

def _create_engine_from_mysql():
    from urllib.parse import quote_plus
    user = quote_plus(MYSQL_USER or "")
    pwd = quote_plus(MYSQL_PASSWORD)
    db = quote_plus(MYSQL_DB or "")
    host = MYSQL_HOST or "localhost"
    port = MYSQL_PORT or "3306"
    url = f"mysql+pymysql://{user}:{pwd}@{host}:{port}/{db}"
    logger.info("Connecting to MySQL at %s:%s", host, port)
    eng = create_engine(url, pool_pre_ping=True)
    with eng.connect() as conn:
        conn.execute(text("SELECT 1"))
    return eng

engine = None
if MYSQL_HOST and MYSQL_USER and MYSQL_DB:
    try:
        engine = _create_engine_from_mysql()
        logger.info("✓ Using MySQL database")
    except Exception as e:
        logger.warning("⚠ MySQL failed (%s), falling back to SQLite", e)

if engine is None:
    sqlite_path = Path("./media.db").absolute()
    logger.info("✓ Using SQLite at %s", sqlite_path)
    engine = create_engine(
        f"sqlite:///{sqlite_path}",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True
    )

Base = declarative_base()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class MediaUpload(Base):
    __tablename__ = "media_uploads"
    id = Column(Integer, primary_key=True)
    product_id = Column(String(50), nullable=False, index=True)
    file_name = Column(String(255), nullable=False)
    file_type = Column(String(100), nullable=False)
    file_path = Column(String(500), nullable=False)
    upload_time = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(bind=engine)

# Tools
def tool(fn):
    class ToolWrapper:
        def __init__(self, f):
            self._f = f
            self.__name__ = getattr(f, "__name__", "tool")
        def invoke(self, args):
            if isinstance(args, dict):
                return self._f(**args)
            return self._f(args)
        def __call__(self, *a, **kw):
            return self._f(*a, **kw)
    return ToolWrapper(fn)

@tool
def check_inventory(product_id: str) -> str:
    data = {
        "PROD-123": {"qty": 45, "loc": "Aisle 3, Shelf B2", "status": "In Stock"},
        "PROD-456": {"qty": 0, "loc": "N/A", "status": "Out of Stock"},
        "PROD-789": {"qty": 12, "loc": "Aisle 1, Shelf C1", "status": "In Stock"},
    }
    if product_id not in data:
        return f"Product {product_id} not found."
    d = data[product_id]
    return f"{product_id}: {d['qty']} units at {d['loc']} ({d['status']})"

@tool
def upload_media(product_id: str, file_path: str, file_type: str) -> str:
    db = SessionLocal()
    try:
        rec = MediaUpload(product_id=product_id, file_name=os.path.basename(file_path), file_type=file_type, file_path=file_path)
        db.add(rec)
        db.commit()
        return f"Media saved: {os.path.basename(file_path)}"
    except Exception as e:
        db.rollback()
        logger.error("DB error: %s", e)
        return f"DB error: {e}"
    finally:
        db.close()

@tool
def get_media(product_id: str) -> str:
    db = SessionLocal()
    try:
        rows = db.query(MediaUpload).filter(MediaUpload.product_id == product_id).order_by(MediaUpload.upload_time.desc()).all()
        if not rows:
            return f"No media for {product_id}"
        lines = [f"{r.file_name} ({r.file_type}) - {r.upload_time.strftime('%Y-%m-%d %H:%M')}" for r in rows]
        return f"Media for {product_id}:\n" + "\n".join(lines)
    finally:
        db.close()

@tool
def web_search(query: str) -> str:
    return f"Web search: {query}"

@tool
def llm_answer(question: str) -> str:
    return f"LLM answer for: {question}"

# Agent (lazy-loaded)
class DummyAgentExecutor:
    def invoke(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        user_input = payload.get("input", "")
        return {"output": f"❌ Agent unavailable - LangChain not initialized. You asked: {user_input}"}

agent_executor = DummyAgentExecutor()

def _init_agent_lazy():
    global agent_executor
    if isinstance(agent_executor, DummyAgentExecutor):
        logger.info("🤖 Initializing AI Agent (first /chat request)...")
        try:
            # These imports will take 5-10 seconds due to numpy
            logger.info("⏳ Loading LangChain (this takes 5-10 seconds, numpy is slow)...")
            from langchain_openai import ChatOpenAI
            from langchain_core.messages import HumanMessage
            from langchain.agents import AgentExecutor, create_react_agent
            from langchain.prompts import PromptTemplate
            
            logger.info("✓ LangChain imports OK")
            logger.info("🔧 Initializing ChatOpenAI...")
            llm = ChatOpenAI(model="gpt-4o-mini", temperature=0.7)
            logger.info("✓ ChatOpenAI ready")
            
            tools = [check_inventory, upload_media, get_media, web_search, llm_answer]
            REACT_PROMPT = """Answer questions using tools.
{tools}
Format: Question: X | Thought: Y | Action: Z | Action Input: W | Observation: V | ... | Final Answer: F
Question: {input}
Thought: {agent_scratchpad}"""
            prompt = PromptTemplate.from_template(REACT_PROMPT)
            
            logger.info("⚙️  Creating agent...")
            agent = create_react_agent(llm, tools, prompt)
            agent_executor = AgentExecutor(agent=agent, tools=tools, verbose=True, handle_parsing_errors=True, max_iterations=10)
            logger.info("✓✓✓ AI AGENT READY ✓✓✓")
        except Exception as e:
            error_msg = str(e)[:200]
            logger.error(f"❌ Agent init failed: {error_msg}")
            if "insufficient_quota" in error_msg.lower():
                logger.error("🚫 OpenAI quota exceeded! Add payment at https://platform.openai.com/account/billing")
    return agent_executor

# FastAPI
app = FastAPI(title="Inventory Media API", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/")
async def root():
    return {"message": "Inventory Media API v2.0 - Safe Launch Mode", "docs": "/docs"}

@app.get("/health")
async def health():
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        db_status = "OK"
    except Exception as e:
        db_status = f"Error: {e}"
    return {"status": "ok", "database": db_status, "agent": type(agent_executor).__name__}

@app.post("/upload")
async def upload_file(product_id: str = Form(...), file: UploadFile = File(...)):
    allowed = {"image/jpeg", "image/png", "image/jpg", "image/gif", "video/mp4", "video/avi", "video/mov"}
    if file.content_type not in allowed:
        raise HTTPException(400, f"Invalid type: {file.content_type}")
    upload_dir = Path("uploads")
    upload_dir.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    ext = Path(file.filename).suffix.lower()
    safe_name = f"{timestamp}_{product_id}{ext}"
    save_path = upload_dir / safe_name
    try:
        with open(save_path, "wb") as f:
            shutil.copyfileobj(file.file, f)
    except Exception as e:
        raise HTTPException(500, f"Save failed: {e}")
    result = upload_media.invoke({"product_id": product_id, "file_path": str(save_path), "file_type": file.content_type})
    return {"status": "uploaded", "product_id": product_id, "filename": safe_name, "path": str(save_path), "size": save_path.stat().st_size, "detail": result}

@app.get("/media/{product_id}")
async def get_product_media(product_id: str):
    db = SessionLocal()
    try:
        rows = db.query(MediaUpload).filter(MediaUpload.product_id == product_id).order_by(MediaUpload.upload_time.desc()).all()
        media_list = [{"id": r.id, "file_name": r.file_name, "file_type": r.file_type, "file_path": r.file_path, "upload_time": r.upload_time.isoformat()} for r in rows]
        return {"product_id": product_id, "media": media_list, "count": len(media_list)}
    finally:
        db.close()

@app.get("/inventory/{product_id}")
async def get_inventory(product_id: str):
    result = check_inventory.invoke({"product_id": product_id})
    return {"product_id": product_id, "inventory": result}

@app.post("/chat")
async def chat(request: Dict):
    user_input = request.get("input", "").strip()
    if not user_input:
        raise HTTPException(400, "Empty input")
    try:
        executor = _init_agent_lazy()
        resp = executor.invoke({"input": user_input})
        return {"input": user_input, "answer": resp.get("output", "No answer"), "status": "success"}
    except Exception as e:
        logger.error("Chat error: %s", e)
        raise HTTPException(500, f"Agent error: {e}")

if __name__ == "__main__":
    print("\n" + "="*70)
    print("🚀 Starting Inventory Media API (SAFE LAZY-LOAD MODE)")
    print("="*70)
    print("📍 http://localhost:8000")
    print("📚 Docs: http://localhost:8000/docs")
    print("⚡ AI initializes on first /chat request (5-10 sec wait)")
    print("="*70 + "\n")
    uvicorn.run("fastapi_app:app", host="0.0.0.0", port=8000, reload=False)
