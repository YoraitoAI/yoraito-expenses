"""PyInstaller entry point for the standalone Expenses daemon.

The desktop app starts the backend through Electron. The macOS MCP download and the standalone
Windows MCP server have no Electron shell, so this build gives them a console command that can run
the same local daemon: ``yoraito-expenses serve``.
"""

from yoraito_expenses.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
