"""Run the model API on Cloud Run's configured port."""

import os

import uvicorn


def main() -> None:
    """Start Uvicorn on every container interface."""
    uvicorn.run(
        "model_service.service:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
    )


if __name__ == "__main__":
    main()
