import os
import json
import psycopg
from psycopg import errors
from dotenv import load_dotenv
import httpx

load_dotenv()
DB_URL = os.getenv("DATABASE_URL")


	
def search_existing_entities(name: str, entity_type: str) -> str:
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, name, type FROM entities WHERE name ILIKE %s AND type = %s",
                (f"%{name}%", entity_type)
            )
            result = cur.fetchone()
            if result:
                return json.dumps({"status": "found", "id": str(result[0]), "name": result[1], "type": result[2]})
            return json.dumps({"status": "not_found"})

def create_entity(name: str, entity_type: str, document_id: str, sensitivity_level: str = "public", attributes: dict = None) -> str:
    if attributes is None:
        attributes = {}
    
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO entities (name, type, sensitivity_level, first_seen_doc_id, attributes) 
                    VALUES (%s, %s, %s, %s, %s) RETURNING id
                    """,
                    (name, entity_type, sensitivity_level, document_id, json.dumps(attributes))
                )
                entity_id = cur.fetchone()[0]	
                return json.dumps({"status": "success", "id": str(entity_id), "message": f"Created {name}"})
            except errors.UniqueViolation:
                return json.dumps({"status": "error", "message": f"Entity {name} of type {entity_type} already exists."})

def create_relationship(source_id: str, target_id: str, relation_type: str, document_id: str) -> str:
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO relationships (source_id, target_id, relation_type, source_doc_id) VALUES (%s, %s, %s, %s) RETURNING id",
                    (source_id, target_id, relation_type, document_id)
                )
                rel_id = cur.fetchone()[0]
                return json.dumps({"status": "success", "id": str(rel_id), "message": f"Linked {source_id} -> {target_id}"})
            except errors.UniqueViolation:
                 return json.dumps({"status": "error", "message": "Relationship already exists."})

def finish_extraction() -> str:
    return json.dumps({"status": "complete", "message": "Extraction finished."})




TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_existing_entities",
            "description": "Check if an entity already exists in the graph to prevent duplicates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Name of the entity"},
                    "entity_type": {"type": "string", "description": "Person, Project, Technology, or Decision"}
                },
                "required": ["name", "entity_type"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_entity",
            "description": "Create a new entity in the knowledge graph.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "entity_type": {"type": "string"},
                    "sensitivity_level": {"type": "string", "description": "e.g., 'public', 'restricted'"},
                    "attributes": {"type": "object"}
                },
                "required": ["name", "entity_type", "sensitivity_level"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_relationship",
            "description": "Create a directional relationship between two existing entities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source_id": {"type": "string"},
                    "target_id": {"type": "string"},
                    "relation_type": {"type": "string", "description": "e.g., WORKED_ON, USES_TECHNOLOGY"}
                },
                "required": ["source_id", "target_id", "relation_type"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "finish_extraction",
            "description": "Signal that all entities and relationships for the current document have been extracted.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    }
]


AVAILABLE_FUNCTIONS = {
    "search_existing_entities": search_existing_entities,
    "create_entity": create_entity,
    "create_relationship": create_relationship,
    "finish_extraction": finish_extraction,
}

def process_document_with_agent(document_text: str, document_id: str):
    print("Starting agentic extraction...")
    
    messages = [
        {
            "role": "system",
            "content": (
                "You are a Knowledge Graph Ingestion Agent. Your job is to extract entities (Person, Project, Technology, Decision) "
                "and relationships from the provided document. "
                "Always search for an entity first using search_existing_entities. If it does not exist, use create_entity. "
                "Then, link them using create_relationship. "
                "When you are completely finished extracting all valuable knowledge, call the finish_extraction tool."
            )
        },
        {"role": "user", "content": f"Extract knowledge from this document:\n\n{document_text}"}
    ]

    iteration_count = 0
    max_iterations = 15

    while iteration_count < max_iterations:
        iteration_count += 1
        

        response = httpx.post(
            "http://localhost:11434/api/chat",
            json={
                "model": "llama3.2:3b",
                "messages": messages,
                "tools": TOOLS,
                "stream": False
            },
            timeout=300.0  
        )
        
        message = response.json().get("message", {})
        messages.append(message) 

        tool_calls = message.get("tool_calls")
        if not tool_calls:
            print("Agent stopped calling tools without calling finish_extraction. Forcing exit.")
            break

        is_finished = False
        for tool_call in tool_calls:
            func_name = tool_call["function"]["name"]
            args = tool_call["function"]["arguments"]
            
           
            if func_name in ["create_entity", "create_relationship"]:
                args["document_id"] = document_id
                
            print(f"Agent called: {func_name}({args})")
            
            if func_name == "finish_extraction":
                is_finished = True
                result = finish_extraction()
            elif func_name in AVAILABLE_FUNCTIONS:
                try:
                    result = AVAILABLE_FUNCTIONS[func_name](**args)
                except Exception as e:
                    result = json.dumps({"error": str(e)})
            else:
                result = json.dumps({"error": "Unknown function"})
            
            
            messages.append({
                "role": "tool",
                "name": func_name,
                "content": result
            })
            
        if is_finished:
            print("Extraction complete!")
            break

    if iteration_count >= max_iterations:
        print("Max iterations reached. Stopping to prevent infinite loop.")
