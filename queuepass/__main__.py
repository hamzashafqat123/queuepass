"""`python -m queuepass` starts the demo: http://localhost:8105"""

import os

import uvicorn

if __name__ == "__main__":
    os.environ.setdefault("QUEUEPASS_DEMO", "1")
    uvicorn.run(
        "queuepass.api:create_app",
        factory=True,
        host=os.environ.get("QUEUEPASS_HOST", "127.0.0.1"),
        port=int(os.environ.get("QUEUEPASS_PORT", "8105")),
        access_log=False,
    )
