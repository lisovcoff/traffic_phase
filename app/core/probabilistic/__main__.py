"""python -m app.core.probabilistic < packets.jsonl > results.jsonl"""

import json, sys
from .online import Session

session = Session()
for line in sys.stdin:
    if line.strip():
        print(json.dumps(session.push(json.loads(line)), allow_nan=False), flush=True)
