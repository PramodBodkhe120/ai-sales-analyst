import configparser
from pathlib import Path

SERVICE_PATH = (
    Path(__file__).resolve().parent.parent / "deploy" / "ai-sales-analyst.service"
)


def test_systemd_service_file_directives() -> None:
    assert SERVICE_PATH.is_file()
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # preserve directive casing
    parser.read(SERVICE_PATH, encoding="utf-8")

    assert {"Unit", "Service", "Install"}.issubset(parser.sections())
    assert "ollama.service" in parser["Unit"]["After"]

    service = parser["Service"]
    assert ".venv/bin/uvicorn" in service["ExecStart"]
    assert "app.main:app" in service["ExecStart"]
    assert "--host 127.0.0.1" in service["ExecStart"]
    assert "--port 8000" in service["ExecStart"]
    assert service["Restart"] == "always"
    assert service["RestartSec"] == "3"
    assert service["StandardOutput"] == "journal"
    assert service["StandardError"] == "journal"

    assert parser["Install"]["WantedBy"] == "multi-user.target"
