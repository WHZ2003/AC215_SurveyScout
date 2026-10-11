"""What the routers share: one library session per request, opened from the app's factory."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request

from api.library_client import LibraryClient


async def library_session(request: Request) -> AsyncIterator[LibraryClient]:
    """Open a library session for the request and close it afterwards."""
    async with request.app.state.library_factory() as client:
        yield client


# A route parameter of this type receives the request's library session (FastAPI Annotated style)
Library = Annotated[LibraryClient, Depends(library_session)]
