"""Pay Neo4j's one-time warm-up cost when the API starts instead of on the first user request.

Measured on this project: right after Neo4j starts, the first loop search takes about 4.6 seconds,
which is close to the 5 second limit, while the next searches take about 0.1 seconds. Raising the
limit would loosen the bound that protects large graphs, so the default search is run once in the
background at startup instead. It never raises: the API must start even if Neo4j is down.

Known limit: if Neo4j itself is restarted while the API keeps running, the first search after that
can be slow again, and the page's Try again button recovers from it.
"""

import logging
import threading

from app.api.dependencies import get_driver
from app.graph.cycles import find_cycles

# Uvicorn shows messages from this logger in its own console output.
logger = logging.getLogger("uvicorn.error")

WARM_UP_TIMEOUT_SECONDS = 30.0


def warm_up_graph_search() -> None:
    try:
        find_cycles(get_driver(), timeout_seconds=WARM_UP_TIMEOUT_SECONDS)
    except Exception as error:
        # Only the error type is logged, never its message, which could contain an address.
        logger.info("Graph search warm-up skipped (%s).", type(error).__name__)
    else:
        logger.info("Graph search warmed up.")


def start_warm_up() -> threading.Thread:
    thread = threading.Thread(target=warm_up_graph_search, name="graph-warm-up", daemon=True)
    thread.start()
    return thread
