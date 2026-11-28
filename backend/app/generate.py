import httpx
from app.retrieve import retrieve_chunks

import os
from dotenv import load_dotenv

load_dotenv()

LLM_MODEL = os.getenv("LLM_MODEL")


def generate_answer(question: str, evidence: list[dict]) -> str:
    if not evidence:
        return "I don't have any accessible knowledge that addresses this question."

    evidence_text = ""
    for chunk in evidence:
        evidence_text += f"[{chunk['filename']}]: {chunk['content']}\n\n"

    prompt = f"""Answer the question using ONLY the evidence below.

Evidence:
{evidence_text}

Question:
{question}

Answer concisely and mention which document the answer comes from.
"""

    response = httpx.post(
        "http://localhost:11434/api/generate",
        json={
            "model": LLM_MODEL,
            "prompt": prompt,
            "stream": False,
        },
        timeout=120.0,
    )
    response.raise_for_status()
    return response.json()["response"]


def answer_question(question: str) -> str:
    retrieved_chunks = retrieve_chunks(question)
    return generate_answer(question, retrieved_chunks)


if __name__ == "__main__":
    question = "Why was PostgreSQL selected for Project Alpha?"
    print(answer_question(question))