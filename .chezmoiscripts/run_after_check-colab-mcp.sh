#!/bin/sh
repo=git+https://github.com/googlecolab/colab-mcp

if command -v codex >/dev/null && ! codex mcp get colab-mcp >/dev/null 2>&1; then
    echo "Colab MCP is not configured for Codex. To register it, run:" >&2
    echo "  codex mcp add colab-mcp -- uvx $repo" >&2
fi

if command -v claude >/dev/null; then
    config=${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json
    if [ ! -f "$config" ] || [ "$(jq -r '.mcpServers["colab-mcp"] == null' "$config")" = true ]; then
        echo "Colab MCP is not configured for Claude Code. To register it, run:" >&2
        echo "  claude mcp add --scope user colab-mcp -- uvx $repo" >&2
    fi
fi
