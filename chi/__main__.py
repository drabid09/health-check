"""`python -m chi` starts the dashboard on http://127.0.0.1:8000 (override with CHI_HOST / CHI_PORT)."""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("chi.web.app:app", host=os.environ.get("CHI_HOST", "127.0.0.1"), port=int(os.environ.get("CHI_PORT", "8000")))
