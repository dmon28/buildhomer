import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "buildhomer"))

from backend.main import app  # noqa: F401 — re-exported for uvicorn

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=["buildhomer"],
    )
