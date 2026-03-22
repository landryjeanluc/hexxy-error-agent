from fastapi import FastAPI, HTTPException, Header, BackgroundTasks
from pydantic import BaseModel
import uvicorn
import logging
from config import AGENT_SECRET, REPO_MAP
from remediation import run_remediation

import os
_log_file = os.path.join(os.path.dirname(__file__), "agent.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(_log_file, encoding="utf-8"),
    ]
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Hexpi Error Agent", version="1.0.0")


class ErrorPayload(BaseModel):
    event_id:       int
    fingerprint:    str
    client_id:      str
    error_type:     str
    error_message:  str | None
    stack_trace:    str | None
    source_file:    str | None
    source_line:    int | None
    environment:    str
    email_subject:  str
    raw_email_body: str
    timestamp:      str


@app.post("/remediate")
async def remediate(
    payload: ErrorPayload,
    background_tasks: BackgroundTasks,
    x_agent_secret: str = Header(...)
):
    if x_agent_secret != AGENT_SECRET:
        logger.warning("Rejected request with invalid agent secret")
        raise HTTPException(status_code=401, detail="Unauthorized")

    if payload.client_id not in REPO_MAP:
        logger.warning("Unknown client_id: %s", payload.client_id)
        raise HTTPException(status_code=400, detail=f"Unknown client: {payload.client_id}")

    logger.info(
        "Accepted remediation task — event_id=%s client=%s error_type=%s",
        payload.event_id, payload.client_id, payload.error_type
    )
    background_tasks.add_task(run_remediation, payload)
    return {"status": "accepted", "event_id": payload.event_id}


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8765)
