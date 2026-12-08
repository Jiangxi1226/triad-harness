"""本地验证服务端口。

端口可用环境变量覆盖，避免与 Windows 动态端口保留区间或 CI 并行任务冲突。
"""

from __future__ import annotations

import os

MOCK = int(os.environ.get("MOCK_PORT", "8799"))
APP = int(os.environ.get("APP_PORT", "8787"))
OFFICE_MCP = int(os.environ.get("OFFICE_MCP_PORT", "8801"))
CORP_HTTP = int(os.environ.get("CORP_HTTP_PORT", "8802"))
CORP_MCP = int(os.environ.get("CORP_MCP_PORT", "8803"))
