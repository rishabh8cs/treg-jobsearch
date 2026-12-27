"""The roles searched for, and the widened titles grouped under them."""
ROLES = ["AI Engineer", "Applied AI Engineer", "AI Data Engineer", "Data Engineer"]  # search and priority order
GROUPS = {
    "AI Engineer": ["AI Engineer", "Applied AI Engineer", "GenAI", "LLM", "Agentic AI", "RAG", "AI Platform",
                    "AI Backend", "Machine Learning Engineer"],
    "AI Data Engineer": ["AI Data Engineer", "ML Data Engineer", "Data Engineer GenAI", "AI Data Platform"],
    "Data Engineer": ["Data Engineer", "Senior Data Engineer", "Data Engineer II", "Data Engineer III", "Big Data", "Spark",
                             "Data Platform Engineer"],
}
TITLES = [title for titles in GROUPS.values() for title in titles]
# LinkedIn terms searched with the free tool only, and the role each one counts towards
EXTRA_SEARCHES = {
    "GenAI Engineer": "AI Engineer",
    "RAG": "AI Engineer",
    "PySpark Data Engineer": "Data Engineer",
    "Lead Data Engineer": "Data Engineer",
    "Staff Data Engineer": "Data Engineer",
    "Data Platform Engineer": "Data Engineer",
    "Big Data Engineer": "Data Engineer",
    "Kafka Engineer": "Data Engineer",
}
