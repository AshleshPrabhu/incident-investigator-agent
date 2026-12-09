import json

import uvicorn
from fastapi import FastAPI, Request

from target_app.common.config import RUNTIME_DIR

app = FastAPI()


@app.post("/alerts")
async def alerts(request: Request):
    body = await request.json()
    with open(RUNTIME_DIR / "received_alerts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(body) + "\n")
    print(json.dumps(body, indent=2), flush=True)
    return {"received": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")
