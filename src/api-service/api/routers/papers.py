"""One paper's library entry."""

from fastapi import APIRouter, HTTPException

from api.library_client import LibraryError
from api.routers.dependencies import Library

router = APIRouter(prefix="/api/v1", tags=["papers"])


@router.get("/papers/{arxiv_id:path}")
async def read_paper(arxiv_id: str, library: Library) -> dict[str, str]:
    """The paper's Markdown entry: metadata, abstract, card and citations in the library."""
    try:
        markdown = await library.call("read_paper", {"arxiv_id": arxiv_id})
    except LibraryError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return {"arxiv_id": arxiv_id, "markdown": markdown}
