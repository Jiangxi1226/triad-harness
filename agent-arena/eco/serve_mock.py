"""Mock LLM 独立服务，供 Node 探针拉起。"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn

from mock_llm import app

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["ECO_MOCK_PORT"]), log_level="error")
