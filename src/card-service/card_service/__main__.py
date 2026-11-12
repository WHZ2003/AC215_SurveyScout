"""Run the card API on the port Cloud Run gives the container."""

import os

import uvicorn


def main() -> None:
    """Start Uvicorn on every container interface."""
    uvicorn.run(
        "card_service.service:create_app",
        factory=True,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
    )


if __name__ == "__main__":
    main()
