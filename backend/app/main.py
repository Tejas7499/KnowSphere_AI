import os
import shutil
import tempfile
from pathlib import Path

import jwt
import psycopg
from psycopg import errors
from fastapi import FastAPI, File, Form, UploadFile, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel
from dotenv import load_dotenv

from app.extract import extract_text
from app.chunk import chunk_text
from app.embed import embed_text
from app.store import store_document
from app.retrieve import retrieve_with_permission
from app.generate import generate_answer, answer_question  # Verify both exist in app/generate.py
from app.graph_data import GRAPH
from app.ingest_agent import process_document_with_agent
from app.auth import (
    get_password_hash,
    verify_password,
    create_access_token,
    SECRET_KEY,
    ALGORITHM,
)

load_dotenv()
DB_URL = os.getenv("DATABASE_URL")

app = FastAPI(title="KnowSphere AI")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")


class UserCreate(BaseModel):
    email: str
    password: str
    name: str


class Token(BaseModel):
    access_token: str
    token_type: str


@app.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(user: UserCreate):
    hashed_pw = get_password_hash(user.password)

    try:
        with psycopg.connect(DB_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (email, hashed_password, name)
                    VALUES (%s, %s, %s)
                    RETURNING id, email, name, role
                    """,
                    (user.email, hashed_pw, user.name),
                )
                row = cur.fetchone()
    except errors.UniqueViolation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    return {
        "id": str(row[0]),
        "email": row[1],
        "name": row[2],
        "role": row[3],
    }


@app.post("/auth/login", response_model=Token)
def login(form_data: OAuth2PasswordRequestForm = Depends()):
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, email, hashed_password, role FROM users WHERE email = %s",
                (form_data.username,),
            )
            row = cur.fetchone()

    if not row or not verify_password(form_data.password, row[2]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token(
        data={
            "sub": row[1],
            "user_id": str(row[0]),
            "role": row[3],
        }
    )
    return {"access_token": access_token, "token_type": "bearer"}


def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str | None = payload.get("user_id")
        email: str | None = payload.get("sub")
        role: str | None = payload.get("role")
        if not user_id or not email:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception

    if role == "admin":
        allowed_projects = None
    else:
        with psycopg.connect(DB_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT project_name FROM project_access WHERE user_id = %s",
                    (user_id,),
                )
                allowed_projects = [row[0] for row in cur.fetchall()]

    return {
        "id": user_id,
        "email": email,
        "role": role,
        "projects": allowed_projects,
    }


@app.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    project: str = Form(...),
    author: str = Form(...),
    current_user: dict = Depends(get_current_user),
):
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / file.filename
        with open(tmp_path, "wb") as f:
            shutil.copyfileobj(file.file, f)

        text = extract_text(str(tmp_path))
        chunks = chunk_text(text)
        chunks_with_embeddings = [(c, embed_text(c)) for c in chunks]
        document_id = store_document(file.filename, project, author, chunks_with_embeddings)
        process_document_with_agent(text, document_id)

    return {"document_id": str(document_id), "chunks_created": len(chunks)}


class ChatRequest(BaseModel):
    question: str


@app.post("/chat")
def chat(
    req: ChatRequest,
    current_user: dict = Depends(get_current_user),
):
    allowed_projects = current_user["projects"]

    if allowed_projects is None:
        return {"answer": answer_question(req.question)}

    if not allowed_projects:
        return {"answer": "I don't have any accessible knowledge that addresses this question."}

    evidence = retrieve_with_permission(req.question, allowed_projects)
    if not evidence:
        return {"answer": "I don't have any accessible knowledge that addresses this question."}

    return {"answer": generate_answer(req.question, evidence)}


@app.get("/graph")
def get_graph():
    return GRAPH


@app.get("/health")
def health():
    return {"status": "ok"}