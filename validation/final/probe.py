"""Read the selected RAG container's serving configuration without invoking inference."""
import hashlib
import json
import os
from pathlib import Path
from urllib.request import urlopen

import httpx


model = os.environ["MODEL"]
socket = os.getenv("OLLAMA_SOCKET", "")
transport = httpx.HTTPTransport(uds=socket) if socket else None
with httpx.Client(base_url=os.environ["OLLAMA_URL"], transport=transport, timeout=12, trust_env=False) as client:
    def get(path):
        response = client.get(path)
        response.raise_for_status()
        return response.json()

    tag = next(m for m in get("/api/tags")["models"] if m["name"] == model)
    resident = next((m for m in get("/api/ps")["models"] if m["name"] == model), {})
    meta = {"model": model, "digest": tag["digest"], "quantization": tag["details"]["quantization_level"],
            "ollama_version": get("/api/version")["version"], "transport": "socket" if socket else "tcp",
            "loaded_model_bytes": resident.get("size"), "loaded_vram_bytes": resident.get("size_vram")}

for key, name in [("app_sha256", "app.py"), ("manual_sha256", "data/manual.md"), ("index_sha256", "data/examples.csv")]:
    meta[key] = hashlib.sha256((Path("/app") / name).read_bytes()).hexdigest()
with urlopen("http://127.0.0.1:8000/health", timeout=5) as response:
    meta["index_examples"] = json.load(response)["examples"]
print(json.dumps(meta))
