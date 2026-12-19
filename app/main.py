"""Clinic Front Desk backend: the server the Kipps WhatsApp agent calls."""

from dotenv import load_dotenv
from fastapi import FastAPI

load_dotenv()

app = FastAPI(title="Clinic Front Desk backend")


@app.get("/health")
def health():
    return {"ok": True}
