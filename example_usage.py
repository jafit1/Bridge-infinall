"""Run after configuring .env and starting server.py."""
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.getenv("BRIDGE_URL", "http://127.0.0.1:8000/v1"),
    api_key=os.environ["API_KEY"],
)
response = client.chat.completions.create(
    model="claude-opus-5-5",
    messages=[{"role": "user", "content": "Jelaskan API dalam satu kalimat."}],
)
print(response.choices[0].message.content)
