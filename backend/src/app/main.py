from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.predict.router import router as predict_router


def create_app() -> FastAPI:
    app = FastAPI(title=f"{settings.app_name} ({settings.model_variant})")
    # Lets the browser call the A and B NodePorts directly from the frontend on :9000.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:9000", "http://127.0.0.1:9000"],
        allow_methods=["GET", "POST"],
        allow_headers=["content-type"],
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(predict_router, prefix="/v1", tags=["predict"])
    return app


app = create_app()
