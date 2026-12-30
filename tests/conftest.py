import os
import tempfile
from pathlib import Path

# Never hit the network from tests.
os.environ["WHATSUP_NO_POLL"] = "1"
os.environ["WHATSUP_DB"] = ":memory:"
# Downloaded files (airline logos) go to a throwaway folder.
os.environ["WHATSUP_DATA"] = tempfile.mkdtemp(prefix="whatsup-test-")
# Tests run on the committed example config, not on anyone's private config.toml.
os.environ["WHATSUP_CONFIG"] = str(Path(__file__).resolve().parent.parent / "config.example.toml")
