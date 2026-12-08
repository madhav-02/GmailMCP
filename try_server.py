"""
Quick check for the MCP server (step 4), with no AI involved.

It does what the chat client will do later: starts server.py, asks it for its
list of tools, then calls search_emails once.

Run:  python try_server.py
      python try_server.py "from:google newer_than:30d"   (your own search)
"""

import asyncio
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

SERVER_FILE = Path(__file__).resolve().parent / "server.py"


async def main(query: str):
    # How to start the server: "python server.py", using this same Python/venv.
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER_FILE)])

    async with stdio_client(params) as (read, write):        # start the server process
        async with ClientSession(read, write) as session:   # open an MCP conversation
            await session.initialize()                       # handshake

            tools = (await session.list_tools()).tools
            print("Server offers these tools:")
            for tool in tools:
                print(f"  - {tool.name}({', '.join(tool.input_schema['properties'])})")

            print(f"\nCalling search_emails with query={query!r} ...\n")
            result = await session.call_tool("search_emails", {"query": query, "max_results": 3})
            print(result.content[0].text)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "in:inbox"))
