"""The api-service reaches the library only through the MCP server, like any other agent.

One MCP session is opened per request or per review run and closed afterwards. Tests replace the
client with an in-memory fake that answers the same tool names.
"""

from types import TracebackType
from typing import Any, Protocol, Self

from fastmcp import Client


class LibraryError(RuntimeError):
    """A library tool answered with an error."""


class LibraryClient(Protocol):
    """Anything that can call the library's tools by name."""

    async def __aenter__(self) -> Self:
        """Open the session."""
        ...

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close the session."""
        ...

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:  # noqa: ANN401
        """Call one tool and return its structured result."""
        ...


class MCPLibraryClient:
    """An MCP client session to the mcp-service over streamable HTTP."""

    def __init__(self, url: str) -> None:
        """Connect to a URL such as http://mcp-service:8080/mcp."""
        self._client = Client(url)

    async def __aenter__(self) -> Self:
        """Open the MCP session."""
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close the MCP session."""
        await self._client.__aexit__(kind, error, trace)

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:  # noqa: ANN401
        """Call a tool; a tool error becomes a LibraryError with the tool's message."""
        result = await self._client.call_tool(tool, arguments, raise_on_error=False)
        if result.is_error:
            message = result.content[0].text if result.content else f"{tool} failed"  # type: ignore[union-attr]
            raise LibraryError(message)
        return result.data
