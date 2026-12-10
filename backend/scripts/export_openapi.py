"""Print the OpenAPI spec, for docs/openapi.json.

    docker compose exec -T backend python -m scripts.export_openapi > docs/openapi.json
"""

import json
import sys

from app.main import app

if __name__ == "__main__":
    sys.stdout.write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n")
