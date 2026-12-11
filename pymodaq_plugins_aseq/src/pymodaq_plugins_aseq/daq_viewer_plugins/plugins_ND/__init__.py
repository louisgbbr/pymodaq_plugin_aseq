import importlib
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

for path in Path(__file__).parent.iterdir():
    try:
        if "__init__" not in str(path) and path.suffix == ".py":
            importlib.import_module("." + path.stem, __package__)
    except Exception as e:
        logger.warning(f"{path.stem} couldn't be loaded: {e}")
