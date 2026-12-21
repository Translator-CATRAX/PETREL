import os
import tempfile
from pathlib import Path

# Set before any test module imports petrel.cli, so the real PETREL/.env is never read
os.environ["PETREL_ENV_FILE"] = str(Path(tempfile.gettempdir()) / "petrel-tests-no-such-env-file")
