import os
import psycopg
from pgvector.psycopg import register_vector
from dotenv import load_dotenv
from app.embed import embed_text

load_dotenv()


def retrieve_chunks(question: str, top_k: int = 3) -> list[dict]:
    question_vector = embed_text(question)

    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise ValueError("DATABASE_URL environment variable is not set.")

    results = []
    with psycopg.connect(db_url, autocommit=True) as conn:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT dc.content, d.filename
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                ORDER BY dc.embedding <=> %s::vector
                LIMIT %s
                """,
                (question_vector, top_k),
            )
            for content, filename in cur.fetchall():
                results.append({"content": content, "filename": filename})

    return results


def retrieve_with_permission(
    question: str, allowed_projects: list[str], top_k: int = 3
) -> list[dict]:
    question_vector = embed_text(question)

    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise ValueError("DATABASE_URL environment variable is not set.")

    results = []
    with psycopg.connect(db_url, autocommit=True) as conn:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT dc.content, d.filename
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                WHERE d.project = ANY(%s)
                ORDER BY dc.embedding <=> %s::vector
                LIMIT %s
                """,
                (allowed_projects, question_vector, top_k),
            )
            for content, filename in cur.fetchall():
                results.append({"content": content, "filename": filename})

    return results


if __name__ == "__main__":
    test_question = "What database are we using for Project Alpha?"
    print(f"Question: {test_question}\n")

    closest_chunks = retrieve_chunks(test_question, top_k=1)

    print("--- Top Match Found ---")
    for chunk in closest_chunks:
        print(f"[{chunk['filename']}] {chunk['content'][:150]}...")